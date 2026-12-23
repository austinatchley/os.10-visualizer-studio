#!/usr/bin/env node
// Drive every studio interaction once in a real browser (#29): select a track,
// edit metadata, style and post fields, add/reorder/remove media, add a clip,
// export (and cancel one job), create and delete a project. Each step prints
// PASS or FAIL; the run fails on any page error. It renders real exports, so it
// takes a few minutes. Run it before merging frontend changes:
//
//   source .venv/bin/activate && node scripts/e2e_studio.mjs
//
// Works on copies of fixtures/a_landscape and fixtures/d_short in a temp folder
// (run scripts/make_fixtures.py first); needs ffmpeg and Playwright's Chromium.

import { execFileSync, spawn } from "node:child_process";
import { cpSync, mkdirSync, mkdtempSync, readdirSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { chromium } from "playwright";

const here = mkdtempSync(join(tmpdir(), "vp-e2e-"));
for (const id of ["a_landscape", "d_short"]) cpSync(join("fixtures", id), join(here, "tracks", id), { recursive: true });
mkdirSync(join(here, "out"));
const firstImage = readdirSync(join("fixtures", "d_short", "images")).sort()[0];
cpSync(join("fixtures", "d_short", "images", firstImage), join(here, "extra.jpg"));
execFileSync("ffmpeg", ["-loglevel", "error", "-f", "lavfi", "-i", "testsrc=s=320x240:r=30:d=2", "-pix_fmt", "yuv420p", join(here, "clip.mp4")]);

const port = 8700 + Math.floor(Math.random() * 200);
const url = `http://127.0.0.1:${port}`;
const server = spawn("vp", ["ui", "--tracks", `${here}/tracks`, "--out", `${here}/out`, "--port", String(port), "--no-browser"], { stdio: ["ignore", "ignore", "inherit"] });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const j = async (path) => (await fetch(url + path)).json();
let failures = 0;
const check = (ok, what) => { console.log(`${ok ? "PASS" : "FAIL"} ${what}`); if (!ok) failures++; };

try {
  for (let i = 0; i < 120; i++) { try { if ((await fetch(url + "/api/boot")).ok) break; } catch {} await sleep(250); }
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  // A preview whose media was removed mid-render answers 409 and is dropped (#133).
  const stalePreview = (m) => m.text().includes("409") && m.location().url.endsWith("/preview");
  page.on("console", (m) => m.type() === "error" && !stalePreview(m) && errors.push(m.text()));
  await page.addInitScript(() => {
    const seen = (window.__errorToasts = []);
    new MutationObserver(() => {
      const t = document.getElementById("toast");
      if (t?.classList.contains("error") && seen.at(-1) !== t.textContent) seen.push(t.textContent);
    }).observe(document, { subtree: true, childList: true, attributes: true, characterData: true });
  });
  page.on("dialog", (d) => d.accept());
  page.on("response", (r) => r.status() >= 400 && console.log(`HTTP ${r.status()} ${r.request().method()} ${r.url()}`));
  const idle = async () => { await sleep(500); await page.waitForFunction(() => !document.querySelector("#status")?.classList.contains("busy"), null, { timeout: 120000 }); };
  await page.goto(url);
  await idle();

  // Load
  check((await page.locator("#track-list li").count()) === 2, "track list has 2 tracks");
  check((await page.locator("#track-list li.active").count()) === 1, "first track selected");
  const srcs = await page.$$eval("#preview-grid video", (vs) => vs.map((v) => v.currentSrc));
  check(srcs.length === 3 && srcs.every((s) => s.includes("/preview/")), "3 previews playing");

  // Select the other track
  await page.locator("#track-list li", { hasText: "Interlude" }).first().click();
  await idle();
  const id = (await j("/api/tracks")).find((t) => t.id === "d_short").id;
  check(await page.locator("#track-list li.active", { hasText: "Interlude" }).count() === 1, "selected d_short");
  check((await page.inputValue("#track-title")).length > 0, "title field filled");

  // Metadata autosave, without clobbering a trailing space
  await page.fill("#track-title", "");
  await page.locator("#track-title").pressSequentially("Renamed Song ");
  await sleep(1800);
  check((await page.inputValue("#track-title")) === "Renamed Song ", "typed trailing space survives save");
  check((await j(`/api/tracks/${id}`)).title === "Renamed Song", "metadata saved");
  check((await page.locator("#track-list li", { hasText: "Renamed Song" }).count()) === 1, "list shows new title");
  await idle();

  // Style: slider, Advanced stays open, autosave
  const slider = page.locator('.control[data-key="beats_per_cut"] input[type=range]');
  await slider.evaluate((el) => { el.value = "6"; el.dispatchEvent(new Event("input", { bubbles: true })); });
  check((await page.textContent('.control[data-key="beats_per_cut"] output')) === "6", "slider output updates");
  await page.click("details.advanced summary");
  const advKey = await page.$eval("details.advanced .control input[type=range]", (el) => el.closest(".control").dataset.key);
  await page.locator(`.control[data-key="${advKey}"] input[type=range]`).evaluate((el) => { el.value = el.min; el.dispatchEvent(new Event("input", { bubbles: true })); });
  await sleep(1600);
  check(await page.$eval("details.advanced", (d) => d.open), "Advanced stays open");
  check((await j(`/api/tracks/${id}`)).style.beats_per_cut === 6, "style autosaved");
  // Preset switch (#138): the new preset's values apply, the track's own edits stay.
  const presetSelect = page.locator('.control[data-key="preset"] select');
  await presetSelect.selectOption("sampler");
  await sleep(1600);
  await idle();
  check((await page.locator('.control[data-key="look"] select').inputValue()) === "sampler", "preset switch applies its look");
  check((await j(`/api/tracks/${id}`)).style.beats_per_cut === 6, "preset switch keeps own edits");
  check((await j(`/api/tracks/${id}`)).style.look === "sampler", "preset switch saved");
  // The sampler hides the controls it doesn't read (#143); their values stay.
  check((await page.locator('.control[data-key="beats_per_cut"]').count()) === 0, "sampler hides photo-only controls");
  check((await page.locator('.control[data-key="accent_color"]').count()) === 1, "sampler keeps its own controls");
  // The sampler matches the art (#148): the picker shows the art's color, locked.
  const picker = page.locator('.control[data-key="accent_color"] input');
  const artAccent = (await j(`/api/tracks/${id}`)).media.art_accent;
  check(/^#[0-9a-f]{6}$/.test(artAccent || ""), "media state carries the art's accent");
  check((await picker.isDisabled()) && (await picker.inputValue()) === artAccent, "picker shows the art color, locked");
  const matchArt = page.locator('.control[data-key="accent_from_art"] input');
  await matchArt.uncheck();
  await idle();
  check(!(await picker.isDisabled()) && (await picker.inputValue()) === "#ff5c1c", "unticking unlocks the preset accent");
  await matchArt.check();
  await idle();
  check(await picker.isDisabled(), "ticking locks it again");
  await presetSelect.selectOption("datahud");
  await sleep(1600);
  await idle();
  check((await page.locator('.control[data-key="look"] select').inputValue()) === "photo", "switching back restores the look");
  check((await page.textContent('.control[data-key="beats_per_cut"] output')) === "6", "hidden values come back with the photo look");
  await idle();
  const pathInput = page.locator('.control input[type=text]').first();
  if (await pathInput.count()) {
    await pathInput.fill("");
    await pathInput.pressSequentially("abc ");
    await sleep(1500);
    check((await pathInput.inputValue()) === "abc ", "text control keeps typed value");
    await pathInput.fill("");
    await sleep(1500);
    await idle();
  }
  await page.click("#reset-style");
  await sleep(300);
  check(((await page.textContent("#toast")) || "").startsWith("reset to"), "reset toast");
  await sleep(1500);
  await idle();
  check((await page.textContent('.control[data-key="beats_per_cut"] output')) === "8", "reset restores slider");

  // 9:16 / 1:1 length: full by default, the hook window is opt-in (#151)
  check((await page.inputValue("#hook-mode")) === "full", "length defaults to the full track");
  await page.selectOption("#hook-mode", "auto");
  await sleep(1000);
  await idle();
  check((await j(`/api/tracks/${id}`)).hook.mode === "auto" && (await page.inputValue("#hook-mode")) === "auto", "hook window saved");
  await page.selectOption("#hook-mode", "full");
  await sleep(1000);
  await idle();
  check((await j(`/api/tracks/${id}`)).hook.mode === "full", "full track restored");

  // Post
  await page.fill("#post-title", "{title} out now");
  await sleep(1200);
  check((await page.textContent("#post-out-title")) === "Renamed Song out now", "post title resolves");
  check((await j(`/api/tracks/${id}/post`)).templates.title === "{title} out now", "post saved");

  // Media: add, reorder, remove images; add a clip
  const cards = () => page.locator("#image-grid .image-card").count();
  const n0 = await cards();
  await page.setInputFiles("#add-images-input", `${here}/extra.jpg`);
  await idle();
  check((await cards()) === n0 + 1, "image added");
  const names = async () => page.$$eval("#image-grid .image-card", (cs) => cs.map((c) => c.dataset.name));
  const before = await names();
  const rendering = page.waitForRequest((r) => r.url().endsWith("/preview"));
  await page.locator("#image-grid .image-card").last().dragTo(page.locator("#image-grid .image-card").first());
  await rendering;
  const after = await names();
  check(after[0] === before[before.length - 1], `reorder by drag (${before.join(",")} -> ${after.join(",")})`);
  // Remove the image while the reorder's preview renders it (#133): no error.
  await page.locator(`#image-grid .image-card[data-name="${after[0]}"] .image-remove`).click();
  await idle();
  check((await cards()) === n0, "image removed");
  await page.setInputFiles("#add-clips-input", `${here}/clip.mp4`);
  await idle();
  check((await page.locator("#image-grid .image-card.clip").count()) === 1, "clip added");
  check(((await page.textContent("#media-mode")) || "").includes("auto mix"), "media mode line shown");
  check((await j("/api/tracks")).find((t) => t.id === id).clip_count === 1 && (await page.locator("#track-list li.active .sub").textContent()).includes("1 clip"), "list counts follow media");

  // Export, cancel one, see a finished video
  await page.click("#export");
  await page.waitForFunction(() => document.querySelectorAll("#jobs .job").length >= 3, null, { timeout: 30000 });
  check(true, "3 export jobs listed");
  const last = page.locator("#jobs .job").last();
  await last.locator(".job-cancel").click();
  await page.waitForFunction(() => [...document.querySelectorAll("#jobs .job .job-status")].some((s) => s.classList.contains("cancelled")), null, { timeout: 60000 });
  check(true, "a job cancelled");
  await page.waitForFunction(() => [...document.querySelectorAll("#jobs .job")].some((r) => r.querySelector(".job-status.done") && r.querySelector("video").currentSrc), null, { timeout: 300000 });
  check(true, "finished export shows its video");
  await sleep(1500);
  check((await page.locator("#post-thumbs img").count()) >= 1, "export thumbnails appear in Post");

  // New project
  await page.click("#new-project");
  check(await page.$eval("#modal", (m) => !m.classList.contains("hidden")), "modal opens");
  check(await page.evaluate(() => document.activeElement?.id === "new-title"), "title focused");
  check(await page.$eval("#create-track", (b) => b.disabled), "create disabled when empty");
  await page.fill("#new-title", "Fresh One");
  await page.setInputFiles("#drop-input", [`${here}/tracks/a_landscape/audio.wav`, `${here}/extra.jpg`]);
  check((await page.locator("#drop-preview .chip").count()) === 2, "dropped files listed");
  check(!(await page.$eval("#create-track", (b) => b.disabled)), "create enabled");
  await page.click("#create-track");
  await idle();
  check(await page.$eval("#modal", (m) => m.classList.contains("hidden")), "modal closes");
  check((await page.inputValue("#track-title")) === "Fresh One", "new track opened");
  await page.click("#new-project");
  check((await page.locator("#drop-preview .chip").count()) === 0 && (await page.inputValue("#new-title")) === "", "modal reopens empty");
  await page.click("#modal-close");

  // Delete it
  await page.click("#delete-track");
  await idle();
  check((await page.locator("#track-list li", { hasText: "Fresh One" }).count()) === 0, "track deleted");
  check((await page.locator("#track-list li.active").count()) === 1, "another track opened");

  check(errors.length === 0, `no page errors ${errors.join(" | ")}`);
  const toasts = await page.evaluate(() => window.__errorToasts);
  check(toasts.length === 0, `no error toasts ${toasts.join(" | ")}`);
  await browser.close();
} catch (e) {
  console.log("FAIL exception", e.message.split("\n")[0]);
  failures++;
} finally {
  server.kill("SIGTERM");
  rmSync(here, { recursive: true, force: true });
  console.log(failures ? `${failures} FAILED` : "ALL PASSED");
  process.exitCode = failures ? 1 : 0;
}

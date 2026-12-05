#!/usr/bin/env node
// Screenshot the web studio for a PR (see CONTRIBUTING.md, "Screenshots").
//
// Starts `vp ui` on a tracks folder, selects a track, waits for the three-aspect
// preview to render, pauses every preview at the same time, and saves 2x PNGs:
//
//   01-studio.png    the whole studio with the track selected
//   02-preview.png   the preview grid (all three aspects)
//   03-controls.png  the style controls
//   04-post.png      the Post panel (posting kit text and thumbnails)
//   05-desktop.png   with --desktop: the top bar's folder pickers
//
// Usage:
//   node scripts/screenshot_ui.mjs [--tracks fixtures] [--track d_short]
//                                  [--out out/screenshots/<branch>] [--at 2.0]
//                                  [--desktop]
//
// --desktop stubs `window.pywebview` the way `vp desktop` (#121) injects it, so
// the shots show the desktop-only controls (folder pickers, Show files).
//
// Needs `vp` on PATH (activate the venv), ffmpeg, and Playwright's Chromium
// (`npm ci && npx playwright install chromium`).

import { spawn, execFileSync } from "node:child_process";
import { mkdirSync, mkdtempSync, rmSync } from "node:fs";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { chromium } from "playwright";

function parseArgs(argv) {
  const args = { tracks: "fixtures", track: "d_short", out: null, at: 2.0, timeout: 300 };
  for (let i = 0; i < argv.length; i++) {
    const key = argv[i].replace(/^--/, "");
    if (key === "desktop") {
      args.desktop = true;
      continue;
    }
    if (!(key in args) || i + 1 >= argv.length) {
      console.error(`unknown or incomplete option: ${argv[i]}`);
      process.exit(2);
    }
    args[key] = argv[++i];
  }
  args.at = Number(args.at);
  args.timeout = Number(args.timeout);
  if (!args.out) {
    let branch = "local";
    try {
      branch = execFileSync("git", ["rev-parse", "--abbrev-ref", "HEAD"]).toString().trim();
    } catch {}
    args.out = join("out", "screenshots", branch.replace(/[^\w.-]+/g, "-"));
  }
  return args;
}

function freePort() {
  return new Promise((ok, fail) => {
    const srv = createServer();
    srv.unref();
    srv.on("error", fail);
    srv.listen(0, "127.0.0.1", () => {
      const { port } = srv.address();
      srv.close(() => ok(port));
    });
  });
}

async function waitForServer(url, proc, seconds) {
  const deadline = Date.now() + seconds * 1000;
  while (Date.now() < deadline) {
    if (proc.spawnError) throw proc.spawnError;
    if (proc.exitCode !== null) throw new Error(`vp ui exited (${proc.exitCode})`);
    try {
      if ((await fetch(`${url}/api/boot`)).ok) return;
    } catch {}
    await new Promise((r) => setTimeout(r, 250));
  }
  throw new Error(`vp ui did not start within ${seconds}s`);
}

// Screenshot an element cropped to its children. The studio's main pane scrolls
// inside a viewport-tall page, so first grow the viewport until nothing scrolls;
// then crop to the last child (#style-controls stretches past its last row).
async function shootContents(page, selector, path) {
  const tallest = await page.evaluate(() =>
    Math.max(...[...document.querySelectorAll("*")].map((el) => el.scrollHeight)),
  );
  const viewport = page.viewportSize();
  if (viewport && tallest > viewport.height) {
    await page.setViewportSize({ width: viewport.width, height: Math.min(tallest + 100, 8000) });
    await page.waitForTimeout(300); // let layout settle
  }
  const clip = await page.locator(selector).evaluate((el) => {
    const box = el.getBoundingClientRect();
    const bottom = Math.max(...[...el.children].map((c) => c.getBoundingClientRect().bottom));
    const pad = parseFloat(getComputedStyle(el).paddingBottom) || 0;
    return {
      x: box.left + window.scrollX,
      y: box.top + window.scrollY,
      width: box.width,
      height: Math.min(box.height, bottom - box.top + pad),
    };
  });
  await page.screenshot({ path, fullPage: true, clip });
}

// The studio marks #status `.busy` while it loads a track or renders a preview.
async function waitIdle(page, seconds) {
  await page.waitForTimeout(500); // let a just-triggered request start
  await page.waitForFunction(
    () => !document.querySelector("#status")?.classList.contains("busy"),
    null,
    { timeout: seconds * 1000 },
  );
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  const port = await freePort();
  const url = `http://127.0.0.1:${port}`;
  // Previews go to a throwaway output root, never the user's out/.
  const scratch = mkdtempSync(join(tmpdir(), "vp-shots-"));
  const server = spawn(
    "vp",
    ["ui", "--tracks", args.tracks, "--out", scratch, "--port", String(port), "--no-browser"],
    { stdio: ["ignore", "inherit", "inherit"] },
  );
  // A missing `vp` is an 'error' event, not an exit; without a handler Node dies
  // with a bare stack trace.
  server.on("error", (err) => {
    server.spawnError =
      err.code === "ENOENT"
        ? new Error("`vp` not found on PATH; activate the venv first (source .venv/bin/activate)")
        : err;
  });
  let browser;
  try {
    await waitForServer(url, server, 60);
    const tracks = await (await fetch(`${url}/api/tracks`)).json();
    const target = tracks.find((t) => t.id === args.track);
    if (!target || target.error) {
      const ids = tracks.map((t) => t.id).join(", ");
      throw new Error(`track "${args.track}" not found or broken in ${args.tracks} (have: ${ids})`);
    }

    browser = await chromium.launch();
    const page = await browser.newPage({
      viewport: { width: 1440, height: 1000 },
      deviceScaleFactor: 2,
      reducedMotion: "reduce",
    });
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    if (args.desktop) {
      await page.addInitScript((tracks) => {
        window.pywebview = {
          api: {
            folders: async () => ({ ok: true, tracks, out: "~/os.10.vs/out" }),
            choose_folder: async () => ({ ok: false, cancelled: true }),
            reveal: async () => ({ ok: true }),
          },
        };
        addEventListener("DOMContentLoaded", () => dispatchEvent(new Event("pywebviewready")));
      }, resolve(args.tracks));
    }
    await page.goto(url);
    // The studio may auto-select a track and start its preview on load; let
    // that settle so it cannot be mistaken for ours.
    await waitIdle(page, args.timeout);
    await page.locator("#track-list li", { hasText: target.title }).first().click();

    // Wait until every aspect shows *this* track's preview with a decodable
    // frame and the studio is idle, then freeze all of them on the same moment.
    const videos = page.locator("#preview-grid video");
    await page.waitForFunction(
      (id) => {
        const vs = [...document.querySelectorAll("#preview-grid video")];
        const ours = (v) => v.currentSrc.includes(`/preview/${id}_`);
        return vs.length > 0 && vs.every((v) => ours(v) && v.readyState >= 2);
      },
      target.id,
      { timeout: args.timeout * 1000 },
    );
    await waitIdle(page, args.timeout);
    await page.evaluate(async (at) => {
      const vs = [...document.querySelectorAll("#preview-grid video")];
      await Promise.all(
        vs.map(
          (v) =>
            new Promise((done) => {
              // The studio's playVideo() restarts playback on canplay/loadeddata,
              // and seeking fires canplay: detach those before pausing.
              v.oncanplay = null;
              v.onloadeddata = null;
              v.autoplay = false;
              v.loop = false;
              v.pause();
              v.onseeked = () => done();
              v.currentTime = Math.min(at, Math.max(0, v.duration - 0.05));
            }),
        ),
      );
    }, args.at);
    // Every preview must be paused on the requested frame.
    const frozen = await page.evaluate(() =>
      [...document.querySelectorAll("#preview-grid video")].map((v) => [v.paused, v.currentTime]),
    );
    await page.waitForTimeout(500);
    const still = await page.evaluate(() =>
      [...document.querySelectorAll("#preview-grid video")].map((v) => [v.paused, v.currentTime]),
    );
    if (JSON.stringify(frozen) !== JSON.stringify(still) || still.some(([paused]) => !paused)) {
      throw new Error(`previews did not stay paused: ${JSON.stringify(still)}`);
    }
    if (errors.length) throw new Error(`studio page errors:\n${errors.join("\n")}`);

    const out = resolve(args.out);
    mkdirSync(out, { recursive: true });
    const shots = [
      ["01-studio.png", () => page.screenshot({ path: join(out, "01-studio.png"), fullPage: true })],
      ["02-preview.png", () => page.locator("#preview-grid").screenshot({ path: join(out, "02-preview.png") })],
      ["03-controls.png", () => shootContents(page, "#style-controls", join(out, "03-controls.png"))],
      ["04-post.png", () => page.locator(".post-bar").screenshot({ path: join(out, "04-post.png") })],
    ];
    if (args.desktop) {
      shots.push(["05-desktop.png", () => page.locator(".topbar").screenshot({ path: join(out, "05-desktop.png") })]);
    }
    for (const [name, take] of shots) {
      await take();
      console.log(join(args.out, name));
    }
    if ((await videos.count()) === 0) throw new Error("no preview videos rendered");
  } finally {
    await browser?.close();
    server.kill("SIGTERM");
    rmSync(scratch, { recursive: true, force: true });
  }
}

main().catch((err) => {
  console.error(`screenshot_ui: ${err.message}`);
  process.exit(1);
});

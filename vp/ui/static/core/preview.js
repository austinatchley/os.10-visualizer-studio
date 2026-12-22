// @ts-check
// Style editing and the three-aspect preview: autosave, reset, debounced renders.
import { ApiError, api, trackUrl } from "./api.js";
import { loadPost } from "./post.js";
import { store } from "./store.js";
import { fail, setBusy, setStatus, toast } from "./ui.js";

/** The built-in default preset name, from the server's default style. */
export function defaultPreset() {
  return String(store.boot?.defaults?.preset ?? "datahud");
}

/** @type {ReturnType<typeof setTimeout> | undefined} */
let previewId;
export function schedulePreview() {
  if (!store.current) return;
  clearTimeout(previewId);
  previewId = setTimeout(preview, 400);
}

let previewSeq = 0;
// This page's id: the server cancels our older previews when a newer one arrives,
// never another tab's (#138).
const previewClient = Math.random().toString(36).slice(2);
/** Render a short preview of every aspect; <vs-preview-panel> plays them. */
export async function preview() {
  const track = store.current;
  if (!track) return;
  const seq = ++previewSeq;
  // A newer preview, or another track, supersedes this one's answer (#133).
  const stale = () => seq !== previewSeq || store.current !== track;
  setBusy(true, "rendering…");
  try {
    /** @type {PreviewResult} */
    const res = await api(trackUrl(track.id, "preview"), {
      method: "POST",
      body: JSON.stringify({
        aspects: Object.keys(store.boot.aspects),
        style: store.model,
        client: previewClient,
      }),
    });
    if (stale()) return;
    const stamp = Date.now();
    /** @type {Record<string, string>} */
    const previews = {};
    for (const [key, url] of Object.entries(res.urls || {})) previews[key] = `${url}?t=${stamp}`;
    store.set({ previews });
  } catch (err) {
    // 409: media was removed mid-render; the preview that change scheduled replaces it.
    if (stale() || (err instanceof ApiError && err.status === 409)) return;
    fail(err);
  } finally {
    if (seq === previewSeq) setBusy(false); // a newer preview is still rendering
  }
}

/**
 * Set what 9:16 and 1:1 cover: the whole track or the auto-picked hook (#151).
 * @param {"full" | "auto"} mode
 */
export async function setHookMode(mode) {
  const track = store.current;
  if (!track) return;
  try {
    /** @type {Hook} */
    const hook = await api(trackUrl(track.id, "hook"), {
      method: "PUT",
      body: JSON.stringify({ mode }),
    });
    track.hook = hook;
    if (store.current !== track) return;
    store.changed();
    schedulePreview();
    loadPost(false); // the kit lists the exports this window names
    setStatus("autosaved");
  } catch (err) {
    store.changed(); // put the control back
    fail(err);
  }
}

/**
 * One control changed a style key.
 * @param {string} key
 * @param {StyleValue} value
 */
export function setStyleValue(key, value) {
  if (key === "preset") {
    applyPreset(String(value));
    return;
  }
  store.model[key] = value;
  store.changed();
  schedulePreview();
  scheduleStyleSave();
}

/** @type {ReturnType<typeof setTimeout> | undefined} */
let styleSaveId;
// Autosave ~1 s after the last change (#25). The server validates through
// resolve_style before writing, so invalid values never reach disk.
function scheduleStyleSave() {
  if (!store.current) return;
  clearTimeout(styleSaveId);
  styleSaveId = setTimeout(saveStyle, 1000);
}

async function saveStyle() {
  const track = store.current;
  if (!track) return;
  try {
    /** @type {StyleSaveResult} */
    const res = await api(trackUrl(track.id, "style"), {
      method: "POST",
      body: JSON.stringify({ style: store.model }),
    });
    // In place: the controls keep their slider ranges (a new object means a new model).
    if (store.current === track) Object.assign(store.model, res.resolved);
    setStatus("autosaved");
  } catch (err) {
    fail(err);
  }
}

/**
 * Switch presets, keeping the track's own edits (#138): start from the new
 * preset and reapply every key where the model differed from the old preset.
 * Setting only `preset` would let the old preset's values override the new one.
 * @param {string} name
 */
async function applyPreset(name) {
  const track = store.current;
  if (!track) return;
  const before = store.model;
  const old = String(before.preset || defaultPreset());
  try {
    /** @type {[Style, Style]} */
    const [oldBase, newBase] = await Promise.all([
      api(`/api/style?preset=${encodeURIComponent(old)}`).catch(() => store.boot.defaults),
      api(`/api/style?preset=${encodeURIComponent(name)}`),
    ]);
    if (store.current !== track || store.model !== before) return; // superseded
    /** @type {Style} */
    const model = { ...newBase };
    for (const [key, value] of Object.entries(before)) {
      if (key !== "preset" && JSON.stringify(value) !== JSON.stringify(oldBase[key])) {
        model[key] = value;
      }
    }
    model.preset = name;
    store.set({ model });
    schedulePreview();
    scheduleStyleSave();
  } catch (err) {
    fail(err);
  }
}

export async function resetStyle() {
  if (!store.current) return;
  const preset = String(store.model.preset || defaultPreset());
  try {
    /** @type {Style} */
    const model = await api(`/api/style?preset=${encodeURIComponent(preset)}`);
    store.set({ model });
    schedulePreview();
    scheduleStyleSave();
    toast(`reset to ${preset}`);
  } catch (err) {
    fail(err);
  }
}

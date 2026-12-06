// @ts-check
// Style editing and the three-aspect preview: autosave, reset, debounced renders.
import { api, trackUrl } from "./api.js";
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

/** Render a short preview of every aspect; <vs-preview-panel> plays them. */
export async function preview() {
  const track = store.current;
  if (!track) return;
  setBusy(true, "rendering…");
  try {
    /** @type {PreviewResult} */
    const res = await api(trackUrl(track.id, "preview"), {
      method: "POST",
      body: JSON.stringify({ aspects: Object.keys(store.boot.aspects), style: store.model }),
    });
    const stamp = Date.now();
    /** @type {Record<string, string>} */
    const previews = {};
    for (const [key, url] of Object.entries(res.urls || {})) previews[key] = `${url}?t=${stamp}`;
    store.set({ previews });
  } catch (err) {
    fail(err);
  } finally {
    setBusy(false);
  }
}

/**
 * One control changed a style key.
 * @param {string} key
 * @param {StyleValue} value
 */
export function setStyleValue(key, value) {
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

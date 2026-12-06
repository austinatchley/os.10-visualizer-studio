// @ts-check
// Small shared UI helpers: toasts, the status line, video playback, text.
import { store } from "./store.js";

/**
 * Show a toast (rendered by <vs-toast>).
 * @param {string} msg
 * @param {"ok" | "error"} [kind]
 */
export function toast(msg, kind = "ok") {
  store.dispatchEvent(new CustomEvent("toast", { detail: { msg, kind } }));
}

/**
 * The top bar's status line; `busy` marks it while the studio works.
 * @param {boolean} busy
 * @param {string} [text]
 */
export function setBusy(busy, text = "") {
  store.set({ status: { text, busy } });
}

/**
 * A quiet note in the status line ("autosaved"); a busy marker stays on.
 * @param {string} text
 */
export function setStatus(text) {
  store.set({ status: { text, busy: store.status.busy } });
}

/**
 * Report a failed action as an error toast.
 * @param {unknown} err
 */
export function fail(err) {
  toast(err instanceof Error ? err.message : String(err), "error");
}

/**
 * Load a video and start playback once the media is ready. play() right after
 * load() rejects before metadata arrives, so this retries on canplay/loadeddata.
 * (scripts/screenshot_ui.mjs clears these two handlers to freeze a frame.)
 * @param {HTMLVideoElement} video
 * @param {string} src
 */
export function playVideo(video, src) {
  const go = () => video.play().catch(() => {});
  video.onloadeddata = go;
  video.oncanplay = go;
  video.src = src;
  video.load();
  go();
}

/**
 * @param {number} n
 * @param {string} word
 */
export const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

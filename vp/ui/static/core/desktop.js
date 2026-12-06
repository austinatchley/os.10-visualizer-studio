// @ts-check
// Desktop app (#121). Inside `vp desktop`, pywebview injects window.pywebview.api
// (vp/desktop.py DesktopApi) and fires `pywebviewready`. A browser never does,
// so desktop-only controls stay hidden and the studio behaves as under `vp ui`.
import { pollJobs } from "./jobs.js";
import { flushPostSave } from "./post.js";
import { store } from "./store.js";
import { toast } from "./ui.js";

/** @param {"tracks" | "out"} kind */
export async function chooseFolder(kind) {
  if (!store.desktop) return;
  await flushPostSave();
  const res = await store.desktop.choose_folder(kind);
  if (res.error) toast(res.error, "error");
  if (res.changed) location.reload(); // the server now serves the new folder
}

/** @param {string} target an /api/files URL or a path under the output folder */
export async function revealPath(target) {
  if (!store.desktop) return;
  const res = await store.desktop.reveal(target);
  if (!res.ok) toast(res.error || "couldn't show the file", "error");
}

export async function initDesktop() {
  const bridge = window.pywebview?.api;
  if (!bridge || store.desktop) return;
  store.set({ desktop: bridge });
  store.set({ folders: await bridge.folders() });
  pollJobs(); // show "Show file" on finished exports
}

// @ts-check
// Studio bootstrap (#29): register the components, load the boot data and the
// track list, open the first track, and start polling jobs. Components live in
// components/, state and actions in core/.
import { NewProject } from "./components/new-project.js";
import { EmptyState, Toast, Topbar, TrackList, TrackView } from "./components/shell.js";
import { ExportPanel } from "./components/export-panel.js";
import { MediaPanel } from "./components/media-panel.js";
import { PostPanel } from "./components/post-panel.js";
import { PreviewPanel } from "./components/preview-panel.js";
import { StylePanel } from "./components/style-panel.js";
import { TrackHead } from "./components/track-head.js";
import { api } from "./core/api.js";
import { initDesktop } from "./core/desktop.js";
import { startPolling } from "./core/jobs.js";
import { store } from "./core/store.js";
import { firstTrack, loadTrackList, selectTrack } from "./core/tracks.js";
import { fail } from "./core/ui.js";

const ELEMENTS = {
  "vs-topbar": Topbar,
  "vs-track-list": TrackList,
  "vs-track-view": TrackView,
  "vs-track-head": TrackHead,
  "vs-media-panel": MediaPanel,
  "vs-preview-panel": PreviewPanel,
  "vs-style-panel": StylePanel,
  "vs-export-panel": ExportPanel,
  "vs-post-panel": PostPanel,
  "vs-empty-state": EmptyState,
  "vs-new-project": NewProject,
  "vs-toast": Toast,
};

async function init() {
  // Boot data first: the panels render from it.
  store.set({ boot: await api("/api/boot") });
  for (const [name, element] of Object.entries(ELEMENTS)) customElements.define(name, element);
  startPolling();
  await loadTrackList();
  const first = firstTrack();
  if (first) await selectTrack(first.id);
}

// pywebview may be ready before or after init; initDesktop runs once either way.
window.addEventListener("pywebviewready", () => initDesktop().catch(fail));
init()
  .then(initDesktop)
  .catch(fail);

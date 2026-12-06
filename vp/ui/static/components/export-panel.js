// @ts-check
// Export (every aspect, one click) and the render jobs with progress, cancel,
// the finished video, and (desktop app) Show file.
import { html, nothing, repeat } from "../vendor/lit.js";
import { revealPath } from "../core/desktop.js";
import { cancelJob, cancelling, exportAll } from "../core/jobs.js";
import { StudioElement, store } from "../core/store.js";
import { playVideo } from "../core/ui.js";

const FAILED = ["skipped", "failed", "cancelled"];

export class ExportPanel extends StudioElement {
  constructor() {
    super();
    /** @type {Map<string, { url: string | null, status: string | null }>} what each row's video shows */
    this._shown = new Map();
  }

  /** @param {JobSummary} j */
  _row(j) {
    const active = j.status === "pending" || j.status === "running";
    const stopping = active && cancelling.has(j.id);
    return html`<div class="job" data-job=${j.id}>
      <div class="job-head"><span class="job-label">${j.track} · ${j.aspect}${j.preview ? " (preview)" : ""}</span><div class="job-actions"><span class="job-status ${j.status}">${j.status} ${j.progress}%</span><button type="button" class="btn small job-reveal" ?hidden=${!store.desktop || j.preview || !j.url}
        @click=${() => j.url && revealPath(j.url)}>Show file</button><button type="button" class="btn small job-cancel" ?hidden=${!active} ?disabled=${stopping}
        @click=${() => cancelJob(j.id)}>${stopping ? "cancelling…" : "Cancel"}</button></div></div>
      <div class="bar"><div class="fill ${FAILED.includes(j.status) ? j.status : ""}" style="width: ${j.progress}%"></div></div>
      <div class="error-text ${j.error ? "" : "hidden"}">${j.error ?? nothing}</div>
      <div class="job-video"><video controls loop muted playsinline></video></div>
    </div>`;
  }

  render() {
    return html`<div class="render-head">
      <h3>Export</h3>
      <button id="export" class="btn primary" @click=${exportAll}>Export 9:16 · 1:1 · 16:9</button>
    </div>
    <div id="jobs" class="jobs">${repeat(store.jobs, (j) => j.id, (j) => this._row(j))}</div>`;
  }

  // Load a row's video when its URL changes, and reload it when the job
  // finishes (the file at that URL was rewritten).
  updated() {
    const ids = new Set();
    for (const j of store.jobs) {
      ids.add(j.id);
      const shown = this._shown.get(j.id) ?? { url: null, status: null };
      const justFinished = j.status === "done" && shown.status !== "done";
      if (j.url && (j.url !== shown.url || justFinished)) {
        /** @type {HTMLVideoElement | null} */
        const video = this.querySelector(`.job[data-job="${j.id}"] video`);
        if (video) playVideo(video, `${j.url}?t=${Date.now()}`);
        shown.url = j.url;
      }
      shown.status = j.status;
      this._shown.set(j.id, shown);
    }
    for (const id of this._shown.keys()) if (!ids.has(id)) this._shown.delete(id);
  }
}

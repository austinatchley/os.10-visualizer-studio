// @ts-check
// Render jobs: exports, polling, and cancel. <vs-export-panel> draws them.
import { api, trackUrl } from "./api.js";
import { loadPost } from "./post.js";
import { store } from "./store.js";
import { fail } from "./ui.js";

// Export every aspect, short hooks first: they finish quickly while the full
// 16:9 render is the long pole. The server runs exports one at a time (#113).
const EXPORT_ORDER = ["vertical", "square", "horizontal"];

export async function exportAll() {
  const track = store.current;
  if (!track) return;
  for (const aspect of EXPORT_ORDER) {
    try {
      /** @type {JobCreated} */
      await api(trackUrl(track.id, "render"), {
        method: "POST",
        body: JSON.stringify({ aspect, style: store.model, preview: false }),
      });
    } catch (err) {
      fail(err);
      return;
    }
  }
}

/** Job ids with a cancel request in flight. */
export const cancelling = new Set();
/** @type {Map<string, JobStatus>} last seen status per job */
const lastStatus = new Map();
let lastJson = "";

export async function pollJobs() {
  /** @type {JobSummary[]} */
  let jobs;
  try {
    jobs = await api("/api/jobs");
  } catch (_) {
    return;
  }
  for (const j of jobs) {
    const before = lastStatus.get(j.id);
    const settled = j.status === "done" || j.status === "skipped";
    if (!j.preview && settled && before !== j.status && j.track === store.current?.id) {
      loadPost(false); // the export refreshed the kit: show its thumbnails
    }
    if (j.status !== "pending" && j.status !== "running") cancelling.delete(j.id);
    lastStatus.set(j.id, j.status);
  }
  const json = JSON.stringify(jobs);
  if (json !== lastJson) {
    lastJson = json;
    store.set({ jobs });
  }
}

/** @param {string} id */
export async function cancelJob(id) {
  if (cancelling.has(id)) return;
  cancelling.add(id);
  store.changed();
  try {
    await api(`/api/jobs/${id}/cancel`, { method: "POST" });
    pollJobs();
  } catch (err) {
    cancelling.delete(id);
    store.changed();
    fail(err);
  }
}

export function startPolling() {
  pollJobs();
  setInterval(pollJobs, 700);
}

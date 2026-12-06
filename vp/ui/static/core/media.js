// @ts-check
// The media panel's changes (#105): add, remove, reorder images and clips.
import { api, trackUrl } from "./api.js";
import { schedulePreview } from "./preview.js";
import { currentTrack, store } from "./store.js";
import { syncTrackListCounts } from "./tracks.js";
import { fail, setBusy, toast } from "./ui.js";

/**
 * Dragging reorders the image list while a track has no clips and no custom
 * timeline (track.json keeps `images`, as before #105); otherwise it writes the
 * media `timeline`.
 * @param {TrackDetail} track
 */
export const usesTimeline = (track) =>
  track.clip_count > 0 || track.media.timeline_mode === "manual";

/**
 * Adopt a media state from the server.
 * @param {MediaState} media
 */
function applyMedia(media) {
  const track = currentTrack();
  Object.assign(track, {
    media,
    images: media.images,
    image_count: media.images.length,
    clip_count: media.clips.length,
  });
  store.changed();
  syncTrackListCounts();
  schedulePreview();
}

// Image routes answer with the image list only; fetch the whole media state
// (the server also re-synced the timeline).
async function refreshMedia() {
  applyMedia(await api(trackUrl(currentTrack().id, "media")));
}

/**
 * Run a media change with the busy indicator and error toast.
 * @param {string} msg
 * @param {() => Promise<void>} work
 */
async function mediaOp(msg, work) {
  setBusy(true, msg);
  try {
    await work();
  } catch (err) {
    fail(err);
  } finally {
    setBusy(false);
  }
}

/**
 * Save a new order: the image list or the timeline, whichever the track uses.
 * @param {string[]} names
 */
export function reorder(names) {
  return usesTimeline(currentTrack()) ? setTimeline(names) : reorderImages(names);
}

/** @param {string[]} names */
function reorderImages(names) {
  return mediaOp("saving order…", async () => {
    await api(trackUrl(currentTrack().id, "images"), {
      method: "PUT",
      body: JSON.stringify({ order: names }),
    });
    await refreshMedia();
  });
}

/** @param {string[] | null} names the order, or null for the auto mix */
export function setTimeline(names) {
  return mediaOp("saving order…", async () => {
    /** @type {MediaState} */
    const media = await api(trackUrl(currentTrack().id, "timeline"), {
      method: "PUT",
      body: JSON.stringify({ order: names }),
    });
    applyMedia(media);
  });
}

/** @param {MediaItem} item */
export function removeMedia(item) {
  if (!confirm(`Remove ${item.name}? The file will be deleted.`)) return;
  const route = item.kind === "video" ? "clips" : "images";
  return mediaOp("removing…", async () => {
    /** @type {MediaState | ImagesRemoved} */
    const res = await api(trackUrl(currentTrack().id, route), {
      method: "DELETE",
      body: JSON.stringify({ names: [item.name] }),
    });
    if ("timeline" in res) applyMedia(res);
    else await refreshMedia();
  });
}

/** @param {FileList | null} files */
export function addImages(files) {
  if (!files || !files.length) return;
  const fd = new FormData();
  for (const f of files) fd.append("images", f);
  return mediaOp("adding images…", async () => {
    await api(trackUrl(currentTrack().id, "images"), { method: "POST", body: fd });
    await refreshMedia();
  });
}

/** @param {FileList | null} files */
export function addClips(files) {
  if (!files || !files.length) return;
  const fd = new FormData();
  for (const f of files) fd.append("clips", f);
  return mediaOp("uploading clips…", async () => {
    /** @type {MediaState} */
    const media = await api(trackUrl(currentTrack().id, "clips"), { method: "POST", body: fd });
    applyMedia(media);
    const broken = media.timeline.filter((m) => m.error).map((m) => m.name);
    if (broken.length) toast(`can't decode ${broken.join(", ")}: renders will skip it`, "error");
  });
}

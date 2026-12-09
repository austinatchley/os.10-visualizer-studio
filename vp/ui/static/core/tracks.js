// @ts-check
// Tracks: the list, selecting, metadata, deleting, and creating a project.
import { api, trackUrl } from "./api.js";
import { flushPostSave, loadPost } from "./post.js";
import { preview, schedulePreview } from "./preview.js";
import { store } from "./store.js";
import { fail, setBusy, setStatus, toast } from "./ui.js";

export async function loadTrackList() {
  /** @type {TrackListEntry[]} */
  const tracks = await api("/api/tracks");
  store.set({ tracks });
}

/** The first track that loaded without an error. */
export const firstTrack = () => (store.tracks || []).find((t) => !t.error);

/** @param {string} id */
export async function selectTrack(id) {
  await flushPostSave();
  store.post = undefined;
  setBusy(true, "loading…");
  try {
    /** @type {TrackDetail} */
    const detail = await api(trackUrl(id));
    store.set({ current: detail, model: { ...detail.style } });
    loadPost();
    await preview();
  } catch (err) {
    fail(err);
  } finally {
    setBusy(false);
  }
}

/** Keep the open track's list entry counts in step with its media. */
export function syncTrackListCounts() {
  const track = store.current;
  const entry = track && (store.tracks || []).find((t) => t.id === track.id && !t.error);
  if (!track || !entry) return;
  const ok = /** @type {TrackSummary} */ (entry);
  ok.image_count = track.image_count;
  ok.clip_count = track.clip_count;
  store.changed();
}

export async function deleteTrack() {
  const track = store.current;
  if (!track) return;
  if (!confirm(`Delete track "${track.title}"? This removes the whole folder and cannot be undone.`)) {
    return;
  }
  setBusy(true, "deleting…");
  try {
    await api(trackUrl(track.id), { method: "DELETE" });
    store.set({ current: null });
    toast("track deleted");
    await loadTrackList();
    const first = firstTrack();
    if (first) await selectTrack(first.id);
  } catch (err) {
    fail(err);
  } finally {
    setBusy(false);
  }
}

/** @type {ReturnType<typeof setTimeout> | undefined} */
let metaSaveId;

/** @param {{ title: string, artist: string, album: string, handle: string }} fields */
export function scheduleMetadataSave(fields) {
  if (!store.current) return;
  clearTimeout(metaSaveId);
  metaSaveId = setTimeout(() => saveMetadata(fields), 800);
}

/** @param {{ title: string, artist: string, album: string, handle: string }} fields */
async function saveMetadata(fields) {
  const track = store.current;
  if (!track) return;
  const title = fields.title.trim();
  if (!title) {
    toast("title cannot be empty", "error");
    return;
  }
  try {
    /** @type {MetadataResult} */
    const res = await api(trackUrl(track.id, "metadata"), {
      method: "PUT",
      body: JSON.stringify({
        title,
        artist: fields.artist.trim(),
        album: fields.album.trim(),
        handle: fields.handle.trim(),
      }),
    });
    // Title, artist and album are drawn in the video; the handle is post text only.
    const shown = res.title !== track.title || res.artist !== track.artist || res.album !== track.album;
    Object.assign(track, { title: res.title, artist: res.artist, album: res.album, handle: res.handle });
    await loadTrackList();
    if (shown) schedulePreview();
    loadPost(false);
    setStatus("metadata saved");
  } catch (err) {
    fail(err);
  }
}

/**
 * New project (#23): one audio file plus images, uploaded as a new track folder.
 * @param {string} title
 * @param {File} audio
 * @param {File[]} images
 * @returns {Promise<boolean>} whether it was created
 */
export async function createProject(title, audio, images) {
  const fd = new FormData();
  fd.append("title", title);
  fd.append("audio", audio);
  images.forEach((img) => fd.append("images", img));
  setBusy(true, "creating…");
  try {
    /** @type {CreatedTrack} */
    const track = await api("/api/tracks", { method: "POST", body: fd });
    store.set({ modalOpen: false });
    await loadTrackList();
    await selectTrack(track.id);
    toast(`created ${track.title}`);
    return true;
  } catch (err) {
    fail(err);
    return false;
  } finally {
    setBusy(false);
  }
}

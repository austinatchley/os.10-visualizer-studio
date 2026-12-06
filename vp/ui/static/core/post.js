// @ts-check
// The Post panel (#53): text and thumbnails written beside every export.
import { api, trackUrl } from "./api.js";
import { store } from "./store.js";
import { fail, setStatus } from "./ui.js";

/**
 * @typedef {{ title: string, description: string, tags: string }} PostFields
 * What the editor fields hold; `tags` is the text as typed.
 */

/** @param {string | null | undefined} text */
function parseTags(text) {
  const tags = (text || "").split(/[\s,]+/).map((t) => t.replace(/^#+/, "")).filter(Boolean);
  return tags.length ? tags : null;
}

/** @param {string[] | null | undefined} tags */
export const formatTags = (tags) => (tags || []).map((t) => `#${t}`).join(" ");

/** @param {PostKit} kit */
export const caption = (kit) => [kit.description, kit.tags.join(" ")].filter(Boolean).join("\n\n");

/**
 * Load the open track's kit. `fillInputs` replaces the editor fields; it is
 * false for refreshes so a reload never clobbers what the user is typing.
 * @param {boolean} [fillInputs]
 */
export async function loadPost(fillInputs = true) {
  const id = store.current?.id;
  if (!id) return;
  try {
    /** @type {PostKit} */
    const kit = await api(trackUrl(id, "post"));
    if (store.current?.id !== id) return;
    store.set(fillInputs ? { post: kit, postFill: (store.postFill || 0) + 1 } : { post: kit });
  } catch (err) {
    fail(err);
  }
}

/** @type {ReturnType<typeof setTimeout> | undefined} */
let postSaveId;
/** @type {{ id: string, fields: PostFields } | null} an edit not saved yet */
let pending = null;

/** @param {PostFields} fields */
export function schedulePostSave(fields) {
  if (!store.current) return;
  clearTimeout(postSaveId);
  pending = { id: store.current.id, fields };
  postSaveId = setTimeout(savePost, 600);
}

/** Save a pending edit now, before the fields switch to another track's. */
export async function flushPostSave() {
  if (!pending) return;
  clearTimeout(postSaveId);
  await savePost();
}

async function savePost() {
  const edit = pending;
  pending = null;
  if (!edit) return;
  const { id, fields } = edit;
  try {
    /** @type {PostKit} */
    const kit = await api(trackUrl(id, "post"), {
      method: "PUT",
      body: JSON.stringify({
        title: fields.title.trim() || null,
        description: fields.description.trim() || null,
        tags: parseTags(fields.tags),
      }),
    });
    if (store.current?.id === id) store.set({ post: kit });
    setStatus("post saved");
  } catch (err) {
    fail(err);
  }
}

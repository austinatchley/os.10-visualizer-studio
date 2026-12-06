// @ts-check
// The Post panel (#53): editable templates, the resolved title and caption with
// Copy, and the export thumbnails.
import { html, keyed, nothing } from "../vendor/lit.js";
import { revealPath } from "../core/desktop.js";
import { caption, formatTags, schedulePostSave } from "../core/post.js";
import { StudioElement, store } from "../core/store.js";
import { toast } from "../core/ui.js";

/** @param {string} text */
async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    toast("copied");
  } catch (_) {
    toast("copy failed: select the text instead", "error");
  }
}

export class PostPanel extends StudioElement {
  constructor() {
    super();
    /** @type {string | null} which fill the editor fields show */
    this._fillKey = null;
    /** @type {Pick<PostKit, "templates" | "defaults"> | undefined} what they were filled with */
    this._fill = undefined;
    /** @type {WeakMap<PostKit, number>} cache-busting stamp per loaded kit */
    this._stamps = new WeakMap();
  }

  _changed() {
    /** @param {string} sel */
    const value = (sel) => /** @type {HTMLInputElement} */ (this.querySelector(sel)).value;
    schedulePostSave({
      title: value("#post-title"),
      description: value("#post-description"),
      tags: value("#post-tags"),
    });
  }

  /** @param {PostKit} kit */
  _thumbs(kit) {
    if (!this._stamps.has(kit)) this._stamps.set(kit, Date.now());
    const stamp = this._stamps.get(kit);
    const withThumbs = kit.videos.filter((v) => v.thumbnail_url);
    if (!withThumbs.length) return html`<span class="dim">Export to make the thumbnails.</span>`;
    return withThumbs.map((v) => {
      const numbered = kit.videos.some((o) => o.aspect === v.aspect && (o.hook ?? 0) > 1);
      const label = !v.hook ? v.aspect : numbered ? `${v.aspect} · hook ${v.hook}` : `${v.aspect} · hook`;
      return html`<a class="post-thumb" href=${v.url} target="_blank" title="${v.file} (opens the video)"><img src="${v.thumbnail_url}?t=${stamp}" alt="${v.aspect} thumbnail"><span>${label}</span></a>`;
    });
  }

  render() {
    const track = store.current;
    if (!track) return nothing;
    const kit = store.post;
    const changed = () => this._changed();
    // The fields take the kit's templates only when postFill is bumped (track
    // open): they bind a snapshot, so a refreshed kit never overwrites typing.
    const key = `${track.id}:${store.postFill}`;
    if (key !== this._fillKey) {
      this._fillKey = key;
      this._fill = kit && { templates: kit.templates, defaults: kit.defaults };
    }
    const t = this._fill?.templates;
    const d = this._fill?.defaults;
    const fields = keyed(
      key,
      html`<label class="field">
          <span>Title</span>
          <input id="post-title" type="text" aria-label="Post title" .value=${t?.title || ""} placeholder=${d?.title || ""} @input=${changed}>
        </label>
        <label class="field">
          <span>Description</span>
          <textarea id="post-description" rows="4" aria-label="Post description" .value=${t?.description || ""} placeholder=${d?.description || ""} @input=${changed}></textarea>
        </label>
        <label class="field">
          <span>Hashtags <span class="dim">(after the title and artist tags)</span></span>
          <input id="post-tags" type="text" aria-label="Hashtags" .value=${formatTags(t?.tags)} placeholder=${formatTags(d?.tags)} @input=${changed}>
        </label>`,
    );
    return html`<div class="post-head">
      <h3>Post</h3>
      <span class="dim">Written beside every export as <code>&lt;id&gt;_post.txt</code></span>
      <button id="reveal-track" class="btn small desktop-only ${store.desktop ? "" : "hidden"}" @click=${() => revealPath(track.id)}>Show files</button>
    </div>
    <div class="post-bar">
      <div class="post-edit">
        ${fields}
        <p class="dim post-hint">Use {title}, {artist}, {handle}. Empty fields use the default.</p>
      </div>
      <div class="post-out">
        <div class="post-block">
          <div class="post-block-head"><span>Title</span><button id="copy-title" class="btn small" @click=${() => copyText(kit?.title || "")}>Copy</button></div>
          <div id="post-out-title" class="post-text">${kit?.title ?? nothing}</div>
        </div>
        <div class="post-block">
          <div class="post-block-head"><span>Caption</span><button id="copy-caption" class="btn small" @click=${() => kit && copyText(caption(kit))}>Copy</button></div>
          <div id="post-out-caption" class="post-text">${kit ? caption(kit) : nothing}</div>
        </div>
        <div id="post-thumbs" class="post-thumbs">${kit ? this._thumbs(kit) : nothing}</div>
      </div>
    </div>`;
  }
}

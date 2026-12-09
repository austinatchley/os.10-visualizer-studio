// @ts-check
// The open track's title, artist, album and handle (autosaved), and Delete.
import { html, keyed, nothing } from "../vendor/lit.js";
import { StudioElement, store } from "../core/store.js";
import { deleteTrack, scheduleMetadataSave } from "../core/tracks.js";
import { plural } from "../core/ui.js";

export class TrackHead extends StudioElement {
  constructor() {
    super();
    /** @type {{ id: string, title: string, artist: string, album: string, handle: string } | null} */
    this._fill = null;
  }

  _changed() {
    /** @param {string} sel */
    const value = (sel) => /** @type {HTMLInputElement} */ (this.querySelector(sel)).value;
    scheduleMetadataSave({
      title: value("#track-title"),
      artist: value("#track-artist"),
      album: value("#track-album"),
      handle: value("#track-handle"),
    });
  }

  render() {
    const t = store.current;
    if (!t) return nothing;
    let line = `${t.audio} · ${plural(t.image_count, "image")}`;
    if (t.clip_count) line += ` · ${plural(t.clip_count, "clip")}`;
    if (t.artist) line += ` · ${t.artist}`;
    const changed = () => this._changed();
    // The inputs bind a snapshot taken when the track opens (and are rebuilt
    // per track), so saving never rewrites what the user is typing.
    if (this._fill?.id !== t.id) {
      this._fill = { id: t.id, title: t.title || "", artist: t.artist || "", album: t.album || "", handle: t.handle || "" };
    }
    const f = this._fill;
    return html`<div class="track-head">
      <div class="track-head-text">
        ${keyed(t.id, html`<input id="track-title" class="meta-input meta-title" placeholder="Track title" aria-label="Track title" .value=${f.title} @input=${changed}>
        <div class="meta-row">
          <input id="track-artist" class="meta-input" placeholder="Artist" aria-label="Artist" .value=${f.artist} @input=${changed}>
          <input id="track-album" class="meta-input" placeholder="Album" aria-label="Album" .value=${f.album} @input=${changed}>
          <input id="track-handle" class="meta-input" placeholder="Handle (@name)" aria-label="Handle" .value=${f.handle} @input=${changed}>
        </div>`)}
        <span id="track-meta" class="dim">${line}</span>
      </div>
      <button id="delete-track" class="btn danger small" @click=${deleteTrack}>Delete track</button>
    </div>`;
  }
}

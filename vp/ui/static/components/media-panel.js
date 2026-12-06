// @ts-check
// The media panel (#105): the timeline in render order. Images and clips are
// cards; drag to reorder; a clip that can't be decoded is flagged.
import { html, nothing } from "../vendor/lit.js";
import { trackUrl } from "../core/api.js";
import { addClips, addImages, removeMedia, reorder, setTimeline, usesTimeline } from "../core/media.js";
import { StudioElement, store } from "../core/store.js";

export class MediaPanel extends StudioElement {
  constructor() {
    super();
    /** @type {number | null} by position: a hand-written timeline may repeat a file */
    this._dragIndex = null;
  }

  /** @param {number} to the card dropped on */
  _drop(to) {
    const track = store.current;
    const from = this._dragIndex;
    if (!track || from === null || from === to) return;
    const names = track.media.timeline.map((m) => m.name);
    const [moved] = names.splice(from, 1);
    // Insert before the card dropped on, allowing for the removal shifting
    // everything after `from` one slot left.
    names.splice(from < to ? to - 1 : to, 0, moved);
    reorder(names);
  }

  /** @param {string} sel */
  _pick(sel) {
    /** @type {HTMLInputElement} */ (this.querySelector(sel)).click();
  }

  /**
   * @param {(files: FileList | null) => unknown} add
   * @returns {(e: Event) => void}
   */
  _upload(add) {
    return (e) => {
      const input = /** @type {HTMLInputElement} */ (e.target);
      add(input.files);
      input.value = "";
    };
  }

  /**
   * @param {TrackDetail} track
   * @param {MediaItem} item
   * @param {number} index
   */
  _card(track, item, index) {
    const { name } = item;
    const video = item.kind === "video";
    const cls = "image-card" + (video ? " clip" : "") + (item.error ? " broken" : "");
    const title = item.error ? `${name}: can't decode (${item.error}); renders skip it` : name;
    const media = video
      ? html`<video muted preload="metadata" playsinline src=${item.error ? nothing : `${trackUrl(track.id, "clips", name)}#t=0.5`}></video><span class="media-badge">${item.error ? "broken" : "clip"}</span>`
      : html`<img src=${trackUrl(track.id, "images", name)} alt=${name}>`;
    return html`<div class=${cls} draggable="true" data-name=${name} title=${title}
      @dragstart=${(/** @type {DragEvent} */ e) => {
        this._dragIndex = index;
        if (e.dataTransfer) e.dataTransfer.effectAllowed = "move";
      }}
      @dragover=${(/** @type {DragEvent} */ e) => e.preventDefault()}
      @drop=${(/** @type {DragEvent} */ e) => {
        e.preventDefault();
        this._drop(index);
      }}>${media}<button type="button" class="btn small image-remove" title="Remove" @click=${() => removeMedia(item)}>×</button><span class="image-name">${usesTimeline(track) ? `${index + 1}. ${name}` : name}</span></div>`;
  }

  /** @param {TrackDetail} track */
  _mode(track) {
    if (!usesTimeline(track)) return nothing;
    if (track.media.timeline_mode === "manual") {
      return html`<span>Order: custom (drag to change).</span> <button type="button" class="btn small" @click=${() => setTimeline(null)}>Use auto mix</button>`;
    }
    return "Order: auto mix, clips spread between the images. Drag to set your own.";
  }

  render() {
    const track = store.current;
    if (!track) return nothing;
    const items = track.media.timeline;
    return html`<div class="images-bar">
      <div class="images-head">
        <h3>Media</h3>
        <div class="images-actions">
          <button id="add-images" class="btn small" @click=${() => this._pick("#add-images-input")}>+ Images</button>
          <input id="add-images-input" type="file" accept="image/*" multiple hidden @change=${this._upload(addImages)}>
          <button id="add-clips" class="btn small" @click=${() => this._pick("#add-clips-input")}>+ Clips</button>
          <input id="add-clips-input" type="file" accept="video/*,.mkv" multiple hidden @change=${this._upload(addClips)}>
        </div>
      </div>
      <div id="image-grid" class="image-grid">${items.length
        ? items.map((item, i) => this._card(track, item, i))
        : html`<span class="dim image-empty">No images yet — use + Images.</span>`}</div>
      <div id="media-mode" class="media-mode dim">${items.length ? this._mode(track) : nothing}</div>
    </div>`;
  }
}

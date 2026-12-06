// @ts-check
// The three-aspect preview: one looping video per aspect.
import { html } from "../vendor/lit.js";
import { preview } from "../core/preview.js";
import { StudioElement, store } from "../core/store.js";
import { playVideo } from "../core/ui.js";

export class PreviewPanel extends StudioElement {
  constructor() {
    super();
    /** @type {Record<string, string>} what each aspect's video is playing */
    this._playing = {};
  }

  render() {
    const aspects = Object.entries(store.boot?.aspects || {});
    return html`<div class="preview-bar">
      <div class="preview-head">
        <span class="preview-label">Preview · 9:16 / 1:1 / 16:9</span>
        <button id="preview" class="btn" @click=${preview}>Refresh preview</button>
      </div>
      <div id="preview-grid" class="preview-grid">${aspects.map(
        ([key, aspect]) => html`<div class="preview-cell"><div class="preview-cell-head"><span>${aspect.label}</span><span class="dim">${key}</span></div><video muted autoplay loop playsinline data-aspect=${key}></video></div>`,
      )}</div>
    </div>`;
  }

  // Videos load through playVideo (not a src binding) so playback starts as
  // soon as each new render is decodable.
  updated() {
    for (const [key, url] of Object.entries(store.previews)) {
      if (this._playing[key] === url) continue;
      /** @type {HTMLVideoElement | null} */
      const video = this.querySelector(`video[data-aspect="${key}"]`);
      if (!video) continue;
      this._playing[key] = url;
      playVideo(video, url);
    }
  }
}

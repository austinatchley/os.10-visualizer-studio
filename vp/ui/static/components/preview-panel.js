// @ts-check
// The three-aspect preview: one looping video per aspect.
import { html, live, nothing } from "../vendor/lit.js";
import { preview, setHookMode } from "../core/preview.js";
import { StudioElement, store } from "../core/store.js";
import { playVideo } from "../core/ui.js";

export class PreviewPanel extends StudioElement {
  constructor() {
    super();
    /** @type {Record<string, string>} what each aspect's video is playing */
    this._playing = {};
  }

  /** The 9:16 / 1:1 length: full track, or the auto hook window (#151). */
  _length() {
    const hook = store.current?.hook;
    if (!hook) return nothing;
    const manual = hook.mode === "manual";
    /** @param {Event} e */
    const change = (e) =>
      setHookMode(/** @type {"full" | "auto"} */ (/** @type {HTMLSelectElement} */ (e.target).value));
    return html`<label class="hook-mode"><span>9:16 / 1:1 length</span>
      <select id="hook-mode" .value=${live(hook.mode)} ?disabled=${manual} @change=${change}>
        <option value="full">Full track</option>
        <option value="auto">Hook (${Math.round(hook.target)} s)</option>
        ${manual ? html`<option value="manual" selected>${hook.start}–${hook.end} s (track.json)</option>` : nothing}
      </select></label>`;
  }

  render() {
    const aspects = Object.entries(store.boot?.aspects || {});
    return html`<div class="preview-bar">
      <div class="preview-head">
        <span class="preview-label">Preview · 9:16 / 1:1 / 16:9</span>
        ${this._length()}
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

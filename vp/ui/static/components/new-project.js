// @ts-check
// The New project modal: drop one audio file and some images, name it, create.
import { html, nothing } from "../vendor/lit.js";
import { StudioElement, store } from "../core/store.js";
import { createProject } from "../core/tracks.js";
import { toast } from "../core/ui.js";

const AUDIO_EXTS = [".mp3", ".wav", ".flac", ".m4a", ".aiff", ".aif", ".ogg", ".opus"];
const IMAGE_EXTS = [".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"];

/** @param {string} name */
function ext(name) {
  const dot = name.lastIndexOf(".");
  return dot >= 0 ? name.slice(dot).toLowerCase() : "";
}
/** @param {File} f */
const isAudio = (f) => AUDIO_EXTS.includes(ext(f.name));
/** @param {File} f */
const isImage = (f) => IMAGE_EXTS.includes(ext(f.name));

export class NewProject extends StudioElement {
  static properties = { _files: { state: true }, _over: { state: true } };

  constructor() {
    super();
    /** @type {File[]} */
    this._files = [];
    this._over = false;
    this._wasOpen = false;
  }

  /** Each opening starts empty, with the title focused. */
  willUpdate() {
    if (store.modalOpen && !this._wasOpen) {
      this._files = [];
      const title = /** @type {HTMLInputElement | null} */ (this.querySelector("#new-title"));
      if (title) title.value = "";
    }
  }

  updated() {
    if (store.modalOpen && !this._wasOpen) {
      /** @type {HTMLInputElement | null} */ (this.querySelector("#new-title"))?.focus();
    }
    this._wasOpen = store.modalOpen;
  }

  /** @param {Iterable<File>} files */
  _add(files) {
    this._files = [...this._files, ...files];
  }

  async _create() {
    const audio = this._files.find(isAudio);
    const images = this._files.filter(isImage);
    if (!audio || !images.length) {
      toast("need one audio file and at least one image", "error");
      return;
    }
    const title = /** @type {HTMLInputElement} */ (this.querySelector("#new-title")).value.trim();
    await createProject(title, audio, images);
  }

  render() {
    /** @param {DragEvent} e */
    const over = (e) => {
      e.preventDefault();
      this._over = true;
    };
    /** @param {DragEvent} e */
    const leave = (e) => {
      e.preventDefault();
      this._over = false;
    };
    /** @param {DragEvent} e */
    const drop = (e) => {
      leave(e);
      if (e.dataTransfer?.files.length) this._add(e.dataTransfer.files);
    };
    /** @param {Event} e */
    const picked = (e) => {
      const input = /** @type {HTMLInputElement} */ (e.target);
      if (input.files) this._add(input.files);
      input.value = "";
    };
    /** @param {MouseEvent} e */
    const browse = (e) => {
      const input = /** @type {HTMLInputElement} */ (this.querySelector("#drop-input"));
      if (e.target !== input) input.click();
    };
    const ready = this._files.some(isAudio) && this._files.some(isImage);
    return html`<div id="modal" class="modal ${store.modalOpen ? "" : "hidden"}">
      <div class="modal-box">
        <div class="modal-head">
          <h2>New project</h2>
          <button id="modal-close" class="btn small" @click=${() => store.set({ modalOpen: false })}>×</button>
        </div>
        <label class="field">
          <span>Title</span>
          <input id="new-title" type="text" placeholder="e.g. Midnight Drive">
        </label>
        <div id="dropzone" class="dropzone ${this._over ? "over" : ""}" @click=${browse}
          @dragenter=${over} @dragover=${over} @dragleave=${leave} @drop=${drop}>
          <p>Drag your audio (mp3/wav/flac…) and images here</p>
          <p class="dim">or <span class="link">browse</span> — need exactly one audio file + at least one image</p>
          <input id="drop-input" type="file" multiple hidden @change=${picked}>
        </div>
        <div id="drop-preview" class="drop-preview">${this._files.map(
          (f) => html`<span class="chip ${isAudio(f) ? "audio" : ""}">${f.name}<span class="x"
            @click=${(/** @type {Event} */ e) => {
              e.stopPropagation();
              this._files = this._files.filter((g) => g !== f);
            }}>×</span></span>`,
        )}</div>
        <div class="modal-foot">
          <button id="create-track" class="btn primary" ?disabled=${!ready} @click=${() => this._create()}>Create project</button>
        </div>
      </div>
    </div>${nothing}`;
  }
}

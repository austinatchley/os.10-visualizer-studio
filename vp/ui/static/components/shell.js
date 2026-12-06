// @ts-check
// The page frame: top bar, track list, the open track's view, the empty state,
// and toasts.
import { html, nothing } from "../vendor/lit.js";
import { chooseFolder } from "../core/desktop.js";
import { StudioElement, store } from "../core/store.js";
import { selectTrack } from "../core/tracks.js";
import { plural } from "../core/ui.js";

/** @param {string} path */
const baseName = (path) => path.split(/[\\/]/).filter(Boolean).pop() || path;

export class Topbar extends StudioElement {
  render() {
    const { status, desktop, folders } = store;
    /** @param {"tracks" | "out"} kind */
    const folder = (kind) => {
      const path = folders?.[kind] || "";
      return html`<button id="folder-${kind}" class="btn small"
        title=${path ? `${path}\nClick to choose another folder` : `Choose the ${kind === "out" ? "output" : "tracks"} folder`}
        @click=${() => chooseFolder(kind)}>${kind === "out" ? "Output" : "Tracks"}: <span class="folder-name">${baseName(path)}</span></button>`;
    };
    return html`<header class="topbar">
      <h1>os.10<span class="brand-dot">.vs</span> <span class="brand-sub">visualizer studio</span></h1>
      <div class="topbar-right">
        <span id="status" class="status ${status.busy ? "busy" : ""}">${status.text}</span>
        <div id="desktop-folders" class="desktop-folders ${desktop ? "" : "hidden"}">
          ${folder("tracks")} ${folder("out")}
        </div>
      </div>
    </header>`;
  }
}

export class TrackList extends StudioElement {
  render() {
    const current = store.current?.id;
    return html`<aside class="sidebar">
      <div class="sidebar-head">
        <h2>Tracks</h2>
        <button id="new-project" class="btn small" @click=${() => store.set({ modalOpen: true })}>+ New</button>
      </div>
      <ul id="track-list" class="track-list">${(store.tracks || []).map((t) => {
        if (t.error) return html`<li class="error">${t.title} — ${t.error}</li>`;
        const ok = /** @type {TrackSummary} */ (t);
        return html`<li class=${current === ok.id ? "active" : ""} @click=${() => selectTrack(ok.id)}><span>${ok.title}</span><span class="sub">${ok.preset} · ${ok.image_count} img${ok.clip_count ? ` · ${plural(ok.clip_count, "clip")}` : ""}</span></li>`;
      })}</ul>
    </aside>`;
  }
}

/** The open track: every panel, hidden until a track is selected. */
export class TrackView extends StudioElement {
  render() {
    return html`<section id="track" class=${store.current ? "" : "hidden"}>
      <vs-track-head></vs-track-head>
      <vs-media-panel></vs-media-panel>
      <vs-preview-panel></vs-preview-panel>
      <vs-style-panel></vs-style-panel>
      <vs-export-panel></vs-export-panel>
      <vs-post-panel></vs-post-panel>
    </section>`;
  }
}

export class EmptyState extends StudioElement {
  render() {
    const loaded = store.tracks !== null;
    const empty = loaded && !store.current && !store.tracks?.some((t) => !t.error);
    const desktop = !!store.desktop;
    return html`<section id="empty" class="empty ${empty ? "" : "hidden"}">
      <p>No tracks found.</p>
      <p class="dim browser-only ${desktop ? "hidden" : ""}">Point <code>vp ui</code> at a root containing track folders (audio + images each), e.g. <code>vp ui --tracks tracks</code>.</p>
      <p class="dim desktop-only ${desktop ? "" : "hidden"}">Start a <span class="link" id="empty-new" @click=${() => store.set({ modalOpen: true })}>new project</span>, or <span class="link" id="empty-choose" @click=${() => chooseFolder("tracks")}>choose a folder</span> that holds track folders (audio + images each).</p>
    </section>`;
  }
}

export class Toast extends StudioElement {
  static properties = { _msg: { state: true }, _kind: { state: true } };

  constructor() {
    super();
    /** @type {string | null} */
    this._msg = null;
    this._kind = "ok";
    /** @type {ReturnType<typeof setTimeout> | undefined} */
    this._timer = undefined;
    /** @param {Event} e */
    this._onToast = (e) => {
      const { msg, kind } = /** @type {CustomEvent<{ msg: string, kind: string }>} */ (e).detail;
      this._msg = msg;
      this._kind = kind;
      clearTimeout(this._timer);
      this._timer = setTimeout(() => (this._msg = null), 2200);
    };
  }

  connectedCallback() {
    super.connectedCallback();
    store.addEventListener("toast", this._onToast);
  }

  disconnectedCallback() {
    super.disconnectedCallback();
    store.removeEventListener("toast", this._onToast);
  }

  render() {
    const shown = this._msg !== null;
    return html`<div id="toast" class="toast ${shown ? this._kind : "hidden"}">${this._msg ?? nothing}</div>`;
  }
}

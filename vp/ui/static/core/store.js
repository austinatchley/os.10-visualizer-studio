// @ts-check
// Studio state (#29): one observable store. Components extend StudioElement and
// re-render whenever it changes; actions (core/*.js) are the only writers.
import { LitElement } from "../vendor/lit.js";

class Store extends EventTarget {
  constructor() {
    super();
    /** Loaded by init() before any component reads it. */
    this.boot = /** @type {BootData} */ (/** @type {unknown} */ (null));
    /** @type {DesktopApi | null} the desktop bridge, once pywebview is ready */
    this.desktop = null;
    /** @type {TrackListEntry[] | null} null until the list first loads */
    this.tracks = null;
    /** @type {TrackDetail | null} */
    this.current = null;
    /** @type {Style} the editor's working style */
    this.model = {};
    /** @type {PostKit | undefined} the open track's posting kit (#53) */
    this.post = undefined;
    /** Bumped when the Post fields should take the kit's templates. */
    this.postFill = 0;
    /** @type {JobSummary[]} */
    this.jobs = [];
    /** @type {Record<string, string>} aspect -> latest preview URL */
    this.previews = {};
    /** @type {DesktopResult | null} the desktop app's tracks/output folders */
    this.folders = null;
    this.status = { text: "", busy: false };
    this.modalOpen = false;
  }

  /**
   * Assign and notify.
   * @param {Partial<StudioState>} patch
   */
  set(patch) {
    Object.assign(this, patch);
    this.changed();
  }

  /** Notify after mutating a field in place. */
  changed() {
    this.dispatchEvent(new Event("change"));
  }
}

export const store = new Store();

/** The selected track; only for handlers that run while one is open. */
export function currentTrack() {
  if (!store.current) throw new Error("no track selected");
  return store.current;
}

/**
 * Base for the studio's components: light DOM (the shared layered stylesheet
 * applies, and ids stay queryable) and a re-render on every store change.
 */
export class StudioElement extends LitElement {
  constructor() {
    super();
    this._onStore = () => this.requestUpdate();
  }

  createRenderRoot() {
    return this;
  }

  connectedCallback() {
    super.connectedCallback();
    store.addEventListener("change", this._onStore);
  }

  disconnectedCallback() {
    super.disconnectedCallback();
    store.removeEventListener("change", this._onStore);
  }
}

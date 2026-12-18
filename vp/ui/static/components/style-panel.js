// @ts-check
// Style controls, generated from the server's STYLE_FIELDS spec and laid out by
// the studio layout (#113): core sections, then a collapsed Advanced block.
// Keys the layout leaves out are CLI / track.json only. Controls that don't
// change the current look (#143) are hidden; their values stay in the model.
import { html, nothing } from "../vendor/lit.js";
import { defaultPreset, resetStyle, setStyleValue } from "../core/preview.js";
import { StudioElement, store } from "../core/store.js";

/** @param {StyleValue} v */
const show = (v) => (v === null || v === undefined || v === "" ? "null" : String(v));

export class StylePanel extends StudioElement {
  constructor() {
    super();
    /** Whether the Advanced block is open; kept across re-renders. */
    this._advancedOpen = false;
    /** @type {Style | null} the model the slider ranges were sized for */
    this._sizedFor = null;
    /** @type {Record<string, number>} open-ended int slider maxima */
    this._maxima = {};
    /** @type {Set<string>} text-like keys edited since the model loaded */
    this._touched = new Set();
    /** @type {Style} the model as loaded: text inputs bind this, not the edits */
    this._loaded = {};
  }

  /**
   * @param {string} key
   * @param {StyleValue} value
   */
  _set(key, value) {
    this._touched.add(key);
    setStyleValue(key, value);
  }

  /**
   * An int slider without a spec max gets room to grow from the value it
   * opened with (fixed until the model is replaced, so it doesn't jump).
   * @param {string} key
   * @param {StyleFieldSpec} spec
   * @param {StyleValue} value
   */
  _max(key, spec, value) {
    if (spec.max != null) return spec.max;
    if (spec.type !== "int") return 1;
    this._maxima[key] ??= Math.max(16, Math.ceil((Number(value) || 0) * 2));
    return this._maxima[key];
  }

  /**
   * One control for a style key; the spec's help text is its tooltip. Sliders
   * show their value in the header; dropdowns don't (the select shows it).
   * @param {string} key
   * @param {string} label
   */
  _control(key, label) {
    const spec = store.boot.fields[key];
    const value = store.model[key];
    /** @param {unknown} body */
    const card = (body) => html`<div class="control" title=${spec.help} data-key=${key}>${body}</div>`;
    /** @param {string} out */
    const head = (out) => html`<header><label>${label}</label><output>${out}</output></header>`;
    /** @param {(el: HTMLInputElement & HTMLSelectElement) => StyleValue} read */
    const on = (read) => (/** @type {Event} */ e) =>
      this._set(key, read(/** @type {HTMLInputElement & HTMLSelectElement} */ (e.target)));

    switch (spec.type) {
      case "bool":
        return card(html`<div class="row"><label>${label}</label><input type="checkbox" .checked=${!!value} @change=${on((el) => el.checked)}></div>`);
      case "int":
      case "float": {
        const int = spec.type === "int";
        const min = spec.min ?? 0;
        const step = spec.step ?? (int ? 1 : 0.01);
        const v = value ?? min;
        return card(html`${head(String(v))}<div class="slider-group"><input type="range" min=${min} max=${this._max(key, spec, value)} step=${step} .value=${String(v)}
          @input=${on((el) => (int ? parseInt(el.value, 10) : parseFloat(el.value)))}></div>`);
      }
      case "choice": {
        const choices = spec.choices ?? [];
        const numeric = choices.length > 0 && typeof choices[0] === "number";
        return card(html`${head("")}<select @change=${on((el) => (numeric ? Number(el.value) : el.value))}>${choices.map(
          (c) => html`<option value=${c} ?selected=${String(c) === String(value)}>${c}</option>`,
        )}</select>`);
      }
      case "preset": {
        const presets = store.boot.presets || [];
        const current = value == null ? defaultPreset() : String(value);
        const options = presets.includes(current) ? presets : [...presets, current];
        return card(html`${head("")}<select @change=${on((el) => el.value || defaultPreset())}>${options.map(
          (name) => html`<option value=${name} ?selected=${name === current}>${presets.includes(name) ? name : `Custom: ${name}`}</option>`,
        )}</select>`);
      }
      case "texture": {
        const current = value == null ? "" : String(value);
        /** @type {{ label: string, path: string }[]} */
        const options = [{ label: "None", path: "" }, ...(store.boot.textures || [])];
        if (current && !options.some((o) => o.path === current)) {
          options.push({ label: `Custom: ${current}`, path: current });
        }
        return card(html`${head("")}<select @change=${on((el) => el.value || null)}>${options.map(
          (o) => html`<option value=${o.path} ?selected=${o.path === current}>${o.label}</option>`,
        )}</select>`);
      }
      case "color": {
        // Match art color (#148) overrides the accent: show the art's color,
        // locked. Neutral art has none, so the picker stays live as the fallback.
        const art = store.current?.media.art_accent;
        if (key === "accent_color" && store.model.accent_from_art) {
          if (art) {
            return card(html`${head("from art")}<div class="row"><input type="color" disabled .value=${art}
              title="Matched to the album art. Untick Match art color to pick your own."></div>`);
          }
          return card(html`${head("art is neutral")}<div class="row"><input type="color" .value=${String(value || "#ffffff")}
            title="The art has no color to match, so the render uses this one." @input=${on((el) => el.value)}></div>`);
        }
        // Bind the model (not the snapshot, as text does): the picker always
        // reports #rrggbb, and coming back from the art color must show any edit.
        const out = this._touched.has(key) ? show(value) : "";
        return card(html`${head(out)}<div class="row"><input type="color" .value=${String(value || "#ffffff")}
          @input=${on((el) => el.value)}></div>`);
      }
      case "path":
      case "text": {
        // These show their value in the header only once edited, and bind the
        // loaded value so normalizing an edit (trim) never rewrites the input.
        const out = this._touched.has(key) ? show(value) : "";
        const loaded = this._loaded[key];
        return card(html`${head(out)}<div class="row"><input type="text" placeholder=${spec.type === "path" ? "null = off / system default" : "null = off"} .value=${String(loaded || "")}
          @input=${on((el) => (spec.type === "path" ? el.value.trim() : el.value) || null)}></div>`);
      }
      default:
        return nothing;
    }
  }

  /** @param {BootData["layout"][number]} section */
  _section(section) {
    return html`<section class="control-group"><h4>${section.title}</h4><div class="controls">${section.fields.map(
      ({ key, label }) => this._control(key, label),
    )}</div></section>`;
  }

  /** The layout's sections with only the current look's fields; empty ones drop out. */
  _visibleLayout() {
    const look = String(store.model.look ?? store.boot.defaults.look ?? "photo");
    return store.boot.layout
      .map((s) => ({ ...s, fields: s.fields.filter((f) => f.looks.includes(look)) }))
      .filter((s) => s.fields.length > 0);
  }

  render() {
    if (!store.current) return nothing;
    if (this._sizedFor !== store.model) {
      // A new model (track switch, reset): size ranges afresh.
      this._maxima = {};
      this._touched = new Set();
      this._loaded = { ...store.model };
      this._sizedFor = store.model;
    }
    const layout = this._visibleLayout();
    const advanced = layout.filter((s) => s.advanced);
    return html`<div class="style-head">
      <h3>Style</h3>
      <button id="reset-style" class="btn small" @click=${resetStyle}>Reset to preset</button>
    </div>
    <div id="style-controls">${layout.filter((s) => !s.advanced).map((s) => this._section(s))}${advanced.length
      ? html`<details class="advanced" ?open=${this._advancedOpen}
      @toggle=${(/** @type {Event} */ e) => (this._advancedOpen = /** @type {HTMLDetailsElement} */ (e.target).open)}><summary>Advanced</summary>${advanced.map(
        (s) => this._section(s),
      )}</details>`
      : nothing}</div>`;
  }
}

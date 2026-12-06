// Types for lit.js beside it (tsc reads this instead of the minified bundle).
// lit.js bundles Lit plus the directives below (scripts/vendor_lit.mjs): keep
// both lists in step. Dev-only: the studio never loads this file.
export * from "lit-element/lit-element.js";
export { repeat } from "lit/directives/repeat.js";
export { keyed } from "lit/directives/keyed.js";
export { live } from "lit/directives/live.js";
export { classMap } from "lit/directives/class-map.js";
export { createRef, ref } from "lit/directives/ref.js";

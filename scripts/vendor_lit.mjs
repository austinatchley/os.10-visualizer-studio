#!/usr/bin/env node
// Bundle Lit into one vendored ES module for the studio (#29).
//
// The studio has no build step: its modules import vp/ui/static/vendor/lit.js
// by relative path (typed by vendor/lit.d.ts), and the desktop app works offline
// because nothing comes from a CDN. Rerun this only when bumping `lit` in
// package.json, and commit the result:
//
//   npm ci && node scripts/vendor_lit.mjs

import { readFileSync } from "node:fs";
import { build } from "esbuild";

const { version } = JSON.parse(readFileSync("node_modules/lit/package.json", "utf8"));
await build({
  stdin: {
    contents: [
      'export * from "lit";',
      'export { repeat } from "lit/directives/repeat.js";',
      'export { keyed } from "lit/directives/keyed.js";',
      'export { live } from "lit/directives/live.js";',
      'export { classMap } from "lit/directives/class-map.js";',
      'export { createRef, ref } from "lit/directives/ref.js";',
    ].join("\n"),
    resolveDir: ".",
  },
  bundle: true,
  format: "esm",
  minify: true,
  legalComments: "eof",
  target: "es2022",
  banner: { js: `// Lit ${version} (BSD-3-Clause), bundled by scripts/vendor_lit.mjs. Do not edit.` },
  outfile: "vp/ui/static/vendor/lit.js",
});
console.log(`vendored lit ${version}`);

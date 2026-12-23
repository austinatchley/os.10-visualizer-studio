# AGENTS.md

Runbook for AI agents and contributors. Read this first, then `DESIGN.md` for the
contract and `README.md` for user-facing usage. This file is the durable context for
resuming work in a fresh session.

## What this is

`os.10.vs` is a CLI-first visualizer studio that turns a beat plus a few stills into:

- **16:9** full-track visualizer (YouTube)
- **9:16** and **1:1** (Reels / Shorts / feed): full track, or an opt-in 30–60 s hook

Cuts follow the detected sections and are beat-aligned; renders are deterministic and idempotent.
A post-v1 FastAPI web studio (`vp ui`, or `vp desktop` in a native window) wraps the
same engine.

## Setup

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev,ui]"          # .[dev] alone runs non-UI tests; UI tests skip
python scripts/make_fixtures.py     # 4 synthetic tracks in fixtures/ (gitignored)
ruff check . && ruff format --check .   # CI lint job; ruff is pinned in [dev]
npm ci && npm run typecheck             # CI typecheck job: tsc over the studio JS
python scripts/gen_api_types.py         # after changing vp/ui/models.py: openapi.json + api.d.ts
pytest -q
```

Requirements: Python 3.12, `ffmpeg`/`ffprobe` on `PATH`. macOS, Linux, and Windows are
all supported; CI runs the suite on Ubuntu and Windows and smoke-tests the desktop app on
macOS and Windows.

Commands and flags: `README.md` §Commands and `vp <cmd> --help`. Code layout: each
`vp/` module opens with a docstring saying what it owns.

## Invariants and quirks

- **One style schema.** Add a key to `DEFAULT_STYLE` *and* `config.STYLE_FIELDS`; validation,
  the UI controls, and the CLI flags all derive from it. Presets may only contain style keys.
  Also place the key in `config.STUDIO_LAYOUT` (a section, `advanced` if it's a tuning
  knob) or `STUDIO_HIDDEN` (CLI/`track.json` only); a test enforces it. Keep the
  studio's core sections short: the default look should need no tuning.
  A key the sampler look reads goes in `config.LOOK_STYLE_KEYS["sampler"]`; every
  other control is hidden under that look (#143), and a test checks the sampler's
  output ignores those keys.
- **The default is the product.** `DEFAULT_STYLE` is the data-HUD look (`datahud`); a
  track with no options must render postable output. New layers default *on*, and every
  change to the default look gets checked on the real-beat fixtures, not only the
  synthetic ones. `presets/*.json` (`vgm`) are overrides on top of it. Removed presets go
  in `config.RETIRED_PRESETS` (they warn and fall back) and removed keys in
  `RETIRED_STYLE_KEYS`.
- **Aspects.** Every aspect is full-length by default (#151); 16:9 always is. 9:16 and 1:1
  opt into a hook with `hook.mode: "auto"`, `--hook auto`, `--hooks N`, or the studio's
  length menu. Hooks are 30–60 s (default 45) and auto-scored; full renders omit the
  `_hook` suffix. `vp publish` refuses a video over the platform's limit before uploading.
  `hook.count` > 1 (`--hooks N`) renders the top N windows (≤25% overlap) as
  `_hook1`..`_hookN`; hook 1 never depends on N, and a count of 1 keeps the plain `_hook`
  name. `render.window_for` (studio previews) is the full track, or hook 1.
- **Audio.** `loudnorm -14 LUFS`, true peak -1.5 dBTP, then `aresample=48000`. AAC 192k.
  The 48 kHz choice is the video-deliverable convention, not a quality requirement.
- **Video.** H.264 CRF 18 (preset `faster`, #108), 30 fps, `yuv420p` with TV range (`scale=out_range=tv`),
  `+faststart`.
- **Cuts.** Section-paced (#11): `vp/sections.py` labels sections at analysis time
  (`beatmap["sections"]`); every section start is a cut and `plan.SECTION_PACE` sets
  the interval inside it. Changing detection bumps `ANALYSIS_VERSION`; check it on the
  regression tracks *and* the real beats (`vp inspect` lists the sections).
  `overrides.cuts` replaces everything. Crossfade is clamped to 40% of the shortest segment.
- **HUD.** Pillow PNG because Homebrew ffmpeg lacks `drawtext`. Do not reintroduce
  `drawtext`/`subtitles`.
- **Typography.** `vp/fonts.py` is the OFL face registry; `font`/`meta_font`,
  `text_case`, `tracking`, and `line_spacing` are style keys. `title_font` is an
  advanced path override. Licenses live in `vp/assets/fonts/licenses/`. Readouts and note
  callouts always use `fonts.READOUT_FONT` (JetBrains Mono).
- **Textures.** `vp/textures.py` discovers the `textures/` library and resolves relative
  `style.texture` names; the studio validates dropdown choices. CLI `--texture PATH`
  still accepts custom image files.
- **Retired style keys.** `config.RETIRED_STYLE_KEYS` lists removed keys (`waveform`).
  A `track.json` that still sets one loads with a warning and the key is dropped; never
  reintroduce `showwaves` (it crashed ffmpeg) or the scrolling strip. The sampler look's
  scrubber (a still overview drawn by Pillow, with a moving playhead) is not that.
- **Looks (#136).** `style.look` is `photo` (the default: images under the data HUD) or
  `sampler` (preset `sampler`): `vp/sampler.py` draws a static board (panel modules,
  PCB traces, unlit LED segments, the art and now-playing modules) that replaces the footage
  stage, plus its own reactive layers (LED readouts, pitch table, event log, spectrum
  screen, pads and knobs, the waveform scrubber in the now-playing module). The top of
  the board is the player (art, title/artist/album, scrubber); the rest is hardware
  dressing (#140). No HUD overlay, cuts, or punches. Board
  and layers share one `SamplerLayout` per orientation, so lit elements land on their
  unlit twins. `look` enters the fingerprint only when it isn't `photo`, and the photo
  look's graphs must not change. Most photo-look style keys do nothing in the sampler.
- **Track identity.** `Track.id` is the folder name: output dir, output filenames, studio
  routes, and jobs all key on it. Titles are display-only; never derive paths from them.
- **Idempotency.** `vp/status.py` fingerprints every render input (style, HUD text,
  window, beatmap, file identities) into an `<output>.vp.json` sidecar; CLI and UI skip
  only on a match. `--force` overrides. **Bump `status.RENDER_VERSION`** when a code change
  alters rendered output for the same inputs.
- **Two-stage render.** `build_graph` returns a footage stage (segments, xfades,
  texture, grade, linework → raw rgb24 on stdout) and a compositing stage (reads it as
  input 0; reactive layers, HUD, fades, audio, encode); `build_commands` gives both and
  `run_ffmpeg` pipes them (#97). The split must stay lossless: new footage-side filters go
  before `[footage]`, overlays after it, and `tests/test_render_pipeline.py` pins
  pipe == single process and looped constant zoom == per-frame zoompan, frame for frame.
- **Render graph snapshots.** `tests/snapshots/render_graphs.json` pins the ffmpeg
  command per preset/aspect/feature. An intended graph change: regenerate with
  `UPDATE_SNAPSHOTS=1 pytest tests/test_render_graph.py`, review the diff, and bump
  `RENDER_VERSION` if the rendered output changes. A pure speedup that leaves the
  output byte-identical (prove it with frame hashes) keeps the version, so existing
  renders are not redone (#97).
- **Preview/jobs.** `render(..., preview=True)` is a short, quarter-res, audio-less clip;
  the UI renders all three aspects side by side, slicing around a real cut so at least
  one transition is visible. `progress=`/`cancel=` support the UI job runner.
  The studio has two render lanes (`_export_lock`, `_preview_lock`): exports run one at a
  time, previews run one at a time, and a preview never waits behind an export.
  A preview reads the track only once it holds `_preview_lock` (it renders the media
  as it is then), and one whose media is removed mid-render answers 409, which the
  studio drops quietly: the removal schedules a fresh preview (#133). A newer preview
  request supersedes every older one, queued or mid-render (`cancel=`), with the same
  409 (#138). The studio's preset dropdown rebases the model onto the new preset,
  keeping only the keys the user changed from the old one.
- **Studio frontend.** Lit components (#29), plain JS served as-is (no build step),
  type-checked with `// @ts-check` + `tsconfig.json` (`strict`). `app.js` only boots;
  `components/` are `vs-*` elements, and `core/` holds the store and the actions (the
  only writers of state). Components extend `StudioElement`: light DOM (one layered
  `styles.css`; tags are `display: contents`, so the markup matches plain HTML) and a
  re-render on every store change. Inputs the user types into bind a snapshot taken
  when they open, never live state. Lit is vendored in `static/vendor/lit.js` (typed by
  `vendor/lit.d.ts`) and imported by relative path: no CDN (the desktop app is offline)
  and no import map (older macOS WebKit lacks them). Bumping it means
  `node scripts/vendor_lit.mjs`; a test checks the version. Annotate API results with
  the response type (`/** @type {TrackDetail} */ const t = await api(...)`). API types are **generated** from
  `vp/ui/models.py`: change a model → `python scripts/gen_api_types.py` → commit both
  files. A test (stale `openapi.json`) and the CI typecheck job (stale `api.d.ts`) enforce it.
- **Reactive layers.** Anything that moves with the music per frame is drawn in
  `vp/reactive.py` (not ffmpeg filters), one clip per layer covering that layer's box
  (schematic nodes, spectrum, readout strip; a layer may draw at reduced resolution and
  set `scale_to`). Static linework (the schematic traces) is a PNG, not a reactive layer.
  Painters load fonts lazily and drop them when pickled. Drawing
  must be a pure function of the frame index: the process pool's output is tested to be
  byte-identical to the serial path. The pool uses forkserver/spawn, never fork (the
  studio renders from threads).
- **Clips.** `Track.media` is the timeline (images and clips); `Track.images` stays the
  still list and must be non-empty (it is the fallback). The planner takes
  `track.media_kinds`, and `Segment.media_index` indexes `track.media`. `render` and
  `inspect` call `clips.playable(track)` first so undecodable clips drop out. A clip
  segment is `fps` → the still chain with `zoompan d=1` → `trim`; keep both kinds on
  one chain so punch/color stay identical. Image-only tracks must keep identical graphs
  and fingerprints (`timeline` enters the fingerprint only when set). In-points and
  speeds (#109) are `Track.clip_options` (by clip path): `-ss` and `-t` in source
  seconds on the input, then a `setpts` retime before `fps`. They enter the fingerprint
  only when set, and a clip without options must keep its old graph.
- **Publishing.** Private first: never make a post public without `--public`. Every
  post goes in `<id>_published.json` right after it succeeds, keyed by the render's
  fingerprint, so reruns can't double-post. Tests use `httpx.MockTransport` and never touch
  the network. Credentials only ever go in `creds.config_dir()`.
  The studio edits clips and `timeline` through `vp/ui/server.py` (#105); any route
  that adds or removes media must call `_sync_media` so `track.json` never names a
  missing file.
- **Desktop app.** `vp desktop` must not fork the studio: no server or frontend
  behavior may depend on running in the app. Desktop-only controls carry
  `.desktop-only` and appear only once `window.pywebview.api` exists; the bridge is
  `DesktopApi` in `vp/desktop.py`. Anything that adds a module loaded by name, or a data
  file, must also go in `packaging/os10vs.spec`. The `Desktop app` workflow builds and
  smoke-tests the macOS bundle.
- **Cross-platform (#127).** Paths written to `track.json`, sidecars, or URLs use
  `.as_posix()`, never `str(path)` (Windows would write backslashes). Don't read
  POSIX-only APIs unguarded (`signal.SIGPIPE`, file modes, `fork`); tests that need
  them skip on Windows.
- **Determinism.** No random effects without a fixed seed (grain uses one).

## Current work and next steps

The data-HUD epic (**#80**, `DESIGN.md` §12 M5) is done: the reactive data-HUD is the
*default* look (no options set → ready to post for most beats), and features that don't
serve it were removed. It shipped the engine and spectrum layer (#81), overlays above
the grade (#86), the waveform removal (#87), the data-HUD default (#88), the readouts
(#82), the schematic background (#83), and video clips as timeline segments (#14).

Since then: full renders ~23% faster with byte-identical output (#97: two piped ffmpeg
stages, looped constant-zoom stills), multiple hook windows per track (#52), and the
posting kit (#53: thumbnails + post text beside every render), `vp publish` to
YouTube, Shorts, and Instagram Reels (#119), studio clip management (#105), and the
desktop app (#121: `vp desktop`, PyInstaller packaging in `packaging/`).

Then render speed part 2 (#108), clip in-points and speed ramps (#109), and section
detection (#11). The queue is empty after #11: check GitHub for the next issue.

Features stop for the user's review before merging. Test on the user's real beats as
well as the synthetic regression tracks: copy them into the track folder layout under
the gitignored `fixtures/` and never modify the originals.

## Workflow (issue-first)

Every change starts with an issue. See `CONTRIBUTING.md`.

- Branch: `<issue-number>-<short-slug>` (e.g. `9-ci`).
- Commits: imperative subject, `Refs #N` while in progress, `Closes #N` on the final
  commit.
- PRs: `Closes #N`, pass CI, complete the PR template checklist.
- Screenshots: every PR has a Screenshots section with the studio on the branch. Run
  `node scripts/screenshot_ui.mjs` (venv active; `--track` picks the track that shows
  the change), look at the PNGs yourself before publishing, then
  `scripts/publish_screenshots.sh` and paste its Markdown into the PR body. See
  `CONTRIBUTING.md`.
- Keep `main` green. Generated media (`fixtures/`, `out/`, `.venv/`) is gitignored.

## Docs

- `README.md` — user-facing install, manifest, commands, UI, troubleshooting.
- `DESIGN.md` — contract, pipeline math, decisions (§11), milestones (§12).
- `CONTRIBUTING.md` — issue-first workflow and checklist.
- `AGENTS.md` — this runbook.

## Known gotchas

- The synthetic fixtures mis-detect tempo (e.g. 140 → 92.3); use `--bpm` or
  `overrides.tempo_multiplier` to test tempo paths. For realistic analysis/planner
  checks use the regression tracks (`tests/test_regression_audio.py`): they assert
  BPM (±3%, octaves allowed), hook-on-drop, and a cut at every drop entry. Planner
  changes that fail there are real regressions, not fixture noise.
- UI tests `importorskip` FastAPI/httpx; install `.[dev,ui]` to run them.
- Starlette currently warns that `httpx` is deprecated for `TestClient`; tests still pass.
- `fixtures/` must exist before render/integration tests; otherwise they skip.

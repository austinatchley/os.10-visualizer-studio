# os.10.vs — Design

Status: **v1 + post-v1 web studio + VGM preset shipped** (decisions in §11; open work in §12)

## 1. Problem

I have a catalog of beats plus a small set of stills (performance photos, mood-board
images). I want to turn each beat into a short-form visualizer for Reels, feed, and
YouTube without editing every track by hand. The pipeline must be:

- **CLI-first** and **batchable** — drop a folder, run one command, get exports.
- **Deterministic** — same inputs and same settings produce the same video.
- **Cheap per track** — a new beat needs a folder and 3 images, nothing else.
- **Aspect-native** — one edit, rendered as 16:9, 9:16 and 1:1; a short hook window is opt-in.
- **Musical** — cuts and motion are keyed to the beat and to the track's energy.
- **Ready by default** — with no options set, the data-HUD look should be postable for
  most beats; settings are for tuning, not required setup (#88).

Non-goal (v1): a timeline editor, real-time/live visuals, generated imagery.

## 2. Success criteria

- `vp batch tracks/` renders every track folder to all variants with no per-track edits.
- A 3-minute beat renders in ≤3 min per variant on an M-series Mac (16:9 full is the
  slowest; hook windows are cheaper).
- Renders are beat-accurate: cuts land on the intended beats within one frame.
- Hook exports are 30–60 s and start on a musically sensible boundary.
- Re-running skips up-to-date outputs and is safe to interrupt.
- A failed track does not abort the batch; the summary names it.

## 3. Input contract

One folder per track:

```
tracks/midnight-drive/
  audio.wav            # or mp3/flac/m4a/aiff/ogg; exactly one
  title.txt            # OR track.json -> "title"
  images/              # OR images in the folder root
    01.jpg
    02.jpg
    03.jpg
  clips/               # optional video snippets, mixed between the images (#14)
  track.json           # optional manifest (overrides + metadata)
```

Rules:

- Audio: first matching file in root; more than one requires `audio` in the manifest.
- Images: `images/` if present, else image files in root; sorted by filename; 1+ required
  (3 is the expected default; fewer simply repeat).
- Clips: video files in `clips/` (or the manifest `clips` list), sorted by filename;
  optional. The auto mix spreads them evenly between the images (`track.mix_media`);
  a manifest `timeline` list of image/clip paths sets the order explicitly. At least one
  image is still required: it is the fallback for clips that fail to decode. A manifest
  `clip_options` map (#109) gives a clip an in-point (`start`), a constant `speed`, or
  a linear ramp to `ramp_to` across its segment.
- Title: `track.json.title` → `title.txt` → cleaned folder name.
- Image originals are never modified. Cropping/scaling happens at render time so the
  same source works for every aspect.

### Manifest (`track.json`, optional)

```json
{
  "title": "Midnight Drive",
  "artist": "AUSTIN",
  "handle": "@austinatchley",
  "audio": "audio.wav",
  "images": ["images/01.jpg", "images/02.jpg", "images/03.jpg"],
  "style": {
    "preset": "datahud",
    "beats_per_cut": 8,
    "crossfade": 0.35,
    "zoom": 0.0,
    "fps": 30,
    "title_font": null
  },
  "hook": {
    "mode": "full",
    "target": 45.0,
    "start": null,
    "end": null,
    "count": 1
  },
  "overrides": {
    "bpm": 140,
    "tempo_multiplier": 1,
    "cuts": [4.2, 12.8, 21.4],
    "hook": { "start": 32.0, "end": 76.0 }
  },
  "post": { "title": null, "description": null, "tags": null }
}
```

Precedence (low → high): built-in defaults → preset → `track.json.style` → CLI flags.
Only put values in the manifest that differ from the defaults.

## 4. Pipeline

```
discover → analyze (cached) → plan timeline(s) → build HUD → render variants → report
```

Each stage is a separate module so it can be unit-tested and reused:

| Stage | Module | Output |
|---|---|---|
| Discover inputs | `track.py` | `Track` object |
| Analyze audio | `analyze.py` | `.vp/beatmap.json` |
| Plan cuts/timeline | `plan.py` (pure) | `Plan` (boundaries, segments, offsets, hook window) |
| Build overlays | `hud.py` | `hud.png` per aspect |
| Render | `render.py` | `.mp4` per variant |
| Orchestrate | `cli.py` | exit code + summary |

Planning produces two windows from one analysis:

- **full** — the whole track: always for 16:9, and the default for 9:16 and 1:1.
- **hook** — a 30–60 s high-energy excerpt, for 9:16 and 1:1 when asked for (#151).

Both use the same energy-reactive planner and crossfade math; only the window and the
HUD/composition differ. This keeps the hook versions musically consistent with the full
edit.

### 4.1 Analysis

Use `librosa` at 22050 Hz mono. Extract:

- `duration`, `tempo` (BPM), `beats` (seconds), `downbeats` (every 4th beat)
- per-beat `energy` (RMS interpolated at beat times, normalized 0–1)
- bar (4-beat) and phrase (16-beat) energy aggregates, normalized
- onset novelty per beat
- `sections` (#11, `vp/sections.py`): Foote novelty over a beat-synchronous
  self-similarity matrix of MFCC + chroma + loudness (8 s kernel, peaks ≥ 6 s apart),
  then a label per section from its loudness relative to the loudest one: `intro`,
  `verse`, `build`, `drop`, `breakdown`, `outro`. Each is `{start, end, label, energy}`.
- musical `key` (#82): mean harmonic CQT chroma matched against Krumhansl-Kessler
  profiles picks the scale; a major key and its relative minor share one, so the
  chroma of the first ~4 s of harmony (the opening chord) breaks the tie
  (`vp/music.py`, weight `OPENING_WEIGHT`). Am-F-C-G reads as A minor, not C major.

Cache to `<track>/.vp/beatmap.json` (BPM-hinted analyses to `beatmap-bpm<N>.json`). The
beatmap records the audio file's size/mtime (`source`) and `bpm_hint`; it is reused only
while those and `analysis_version` match (#43). `--reanalyze` forces a rebuild.

**Tempo ambiguity:** beat trackers routinely detect half/double time (the `c_mixed`
fixture at 140 BPM reads 92.3). Provide `overrides.bpm`, `overrides.tempo_multiplier`
(0.5 / 1 / 2), and `--bpm` so a track can be corrected without re-analyzing.

```json
// beatmap.json
{
  "analysis_version": 2,
  "audio": "...",
  "sr": 22050,
  "duration": 90.0,
  "tempo": 117.5,
  "beats": [0.47, 0.98, ...],
  "downbeats": [0.47, 2.53, ...],
  "beat_energy": [0.12, 0.88, ...],
  "bar_energy": [0.31, 0.74, ...],
  "phrase_energy": [0.28, 0.81, ...],
  "onset_novelty": [0.05, 0.62, ...],
  "key": {"tonic": 9, "mode": "minor", "name": "A minor", "confidence": 0.61}
}
```

### 4.2 Timeline planning (section-paced)

Boundaries tile a window: `[0, cut_1, cut_2, ..., window_end]`. Cuts are chosen from
musical events, not a fixed interval:

1. **Section boundaries** — every section start (§4.1) is a guaranteed cut, with the
   section's label as its reason.
2. **Pace inside a section** — `beats_per_cut` (default 8) is the *base* interval,
   scaled by the label (`plan.SECTION_PACE`), counted from the section start:
   - `drop`, or any section at ≥ 0.8 of peak loudness → `base/2` beats (cut faster)
   - `verse`, `build` → `base` beats
   - `intro`, `breakdown`, `outro` → `base*2` beats (hold the shot)
   Pace cuts within 1 s of the next section start are dropped so the section cut wins.
   Beatmaps without `sections` (hand-made) use the older energy planner: phrase-energy
   jumps ≥ 0.2 plus an energy-scaled interval.
3. **Snap + guard** — snap to downbeats when close, skip guard bands (first ~1.2 s,
   last ~1.5 s), enforce a minimum gap (default 1.0 s / 2 beats), dedupe.
4. **Overrides** — `overrides.cuts` replaces the automatic list entirely.

Fallback: if analysis fails or energy is flat, use the fixed `beats_per_cut` interval.
Each boundary records a reason (a section label, or `pace`) and `vp inspect` lists the
sections with their energy and pace, so it can explain the edit.

Crossfade timing (validated in the prototype) — with fade length `x` and boundary `b_i`:

- transition `i` starts at `offset_i = b_i - x` (clip `i` is fully visible by `b_i`)
- clip duration `d_i = (b_{i+1} - b_i) + x + slack` for all but the last
- last clip duration `= window_end - offset_last`
- enforce `x ≤ 0.4 × shortest_segment` and `slack = 0.1 s`

This preserves audio sync: the total output equals the window length and every transition
is centered on its beat.

### 4.3 Hook selection (9:16 and 1:1)

Opt-in (#151): `hook.mode` defaults to `full`, so every aspect renders the whole track
from 0:00. With `hook.mode: "auto"` or `--hook auto`, select a short window:

- Target 45 s, clamped to 30–60 s and to the track length.
- Score candidate start points on downbeats / section boundaries:
  `mean(bar_energy) + 0.5*mean(onset_novelty) + bonus for starting at an energy rise`,
  minus a penalty for starting mid-phrase.
- Prefer a window that begins at a drop/section increase and contains the highest-energy
  plateau; require the window end to land on a boundary.
- Rebase the window to 0, then run the timeline planner inside it. Audio is trimmed to
  the same window.
- `overrides.hook` or `--hook START-END` forces an exact window.
- `hook.count` / `--hooks N` (1–3, #52): keep the top N auto candidates greedily, best
  first, skipping any that overlap an already chosen window by more than 25% of the
  shorter one. Hook 1 is the single best window regardless of N, so raising the count
  never re-renders it. `--hooks N`, or a count above 1 with no mode, implies `auto`;
  `--hooks` with `--hook full` is an error. Manual/full windows are single; short tracks may yield fewer.

### 4.4 Visual system

Layers, bottom to top:

1. **Base image** — cover-crop to the aspect (or, with `fit: contain`, the whole image
   scaled inside the frame over a blurred, darkened cover-crop of itself, #115),
   supersampled `style.supersample` (2×),
   held still by default; a gentle `beat_punch` zoom fires on big hits (the loudest,
   sharpest beats, `plan.big_hits`). An optional Ken Burns drift (`zoom`, off by
   default) alternates direction each segment (#100).
2. **Grade / effects** — `contrast`, optional `vignette`, fixed-seed `grain`, and an
   optional `texture` image from the `textures/` library blended with `texture_blend`
   (`multiply|overlay|screen|softlight`).
3. **Reactive layers** — optional per-frame overlays that move with the music
   (`vp/reactive.py`, epic #80). The spectrum analyzer (`spectrum`, #81) draws an STFT
   per video frame on a log-frequency axis (`vp/spectrum.py`: triangular log filterbank,
   +1.5 dB/oct display tilt, 60 dB range under the window's 99.5th-percentile ceiling,
   attack/release ballistics, a short lag trail and a slow peak-hold trail). Frames are
   drawn with Pillow at 2× in the layer's box only, in parallel worker processes, piped
   to a lossless FFV1+alpha clip, and overlaid at the box position before the HUD.
   Each layer encodes its own clip: the spectrum (with note callouts) and the readout
   strip (#82, `vp/readouts.py`). Note callouts come from a 16384-point FFT (2.7 Hz bins,
   parabolic peak refinement, 40–800 Hz) tracked into two slots with hold, fade, and
   naming hysteresis so labels don't flicker; band meters average the spectrum's display
   curve per band. Readout state (clock, beat-in-bar, beat flash, band levels) is
   precomputed per frame, so drawing stays a pure function of the frame index.
   The schematic background (#83, `vp/schematic.py`) is split by cost: its linework
   (self-avoiding orthogonal walks with 45° corners, sprouting from chip outlines, on a
   grid of 40 cells across the short side, thinned toward the frame center) never
   moves, so it is one full-frame PNG composited above the grade; its nodes are a
   half-resolution reactive clip that ffmpeg scales up, under the other layers. The
   board is seeded from the track id (crc32), and the grid is in cells, not pixels, so
   previews show the same board. Nodes follow their band meter at half strength and
   ~30% of them flash to full accent on downbeats.
4. **HUD** — bottom gradient, title, and a smaller meta line (`artist · handle`).
   Pre-rendered as a transparent PNG with Pillow (Homebrew ffmpeg has no `drawtext`),
   faded in with alpha.
5. **Global fade** — none in, 0.8 s out (video + audio). Frame 0 is a full picture because
   platforms use it as the cover (#150); a window that starts mid-track gets a 20 ms audio declick.

Moves are intentionally few and reused: beat/energy-aligned crossfade cuts + `beat_punch`
on big hits + title fade. No looping zoom: the image only moves when the music hits (#100). This is what makes it look intentional instead of random.

**Default look and presets.** `DEFAULT_STYLE` *is* the data-HUD look (`datahud`, #88):
`dim`, a light vignette, luma grain, small beat and color punches, the spectrum layer on a
`backplate` with note callouts, the schematic background, the readout strip, and the
title HUD. `presets/*.json` hold overrides layered on top of it;
`vgm` is the one variant. Style keys are declared once in `config.STYLE_FIELDS`;
validation, CLI flags, and the studio controls all read it. `config.STUDIO_LAYOUT`
places each key in a studio section (or `STUDIO_HIDDEN` keeps it CLI/`track.json` only,
#113); a test requires every key to be placed exactly once. The `clean`/`punchy`/`balanced` presets and the audio-picked `auto`
(#19) were retired in #88: `config.RETIRED_PRESETS` maps them to the default with a
warning, so older manifests keep rendering.

**Typography.** `vp/fonts.py` is the bundled OFL face registry (Redaction 50, Tiny5 Duo,
Pixelify Sans, Silkscreen, Syne, Instrument Serif, Anton) plus the system `clean`
fallback. `style.font`/`meta_font` pick faces; `text_case`, `tracking`, and
`line_spacing` control the set. `style.title_font` remains an advanced path override.

Per-aspect layout:

| | 9:16 (1080×1920) | 1:1 (1080×1080) | 16:9 (1920×1080) |
|---|---|---|---|
| Title size | 8.5% of width | 9% of width | 7.5% of height |
| Title position | centered, block bottom at 80% height | centered, block bottom at 82% | left, block bottom at 87% |
| Max text width | 86% | 82% | 55% |
| Meta line | centered below title | centered below title | left below title |
| Safe area | bottom ~15% / right ~12% | bottom ~10% | standard margins |

Text wraps to width using font metrics. Default font: `Arial Bold.ttf`; configurable via
`style.title_font`. Handle is optional and rendered smaller/muted after the artist.

### 4.5 Render

Build one filtergraph per variant, run as two ffmpeg processes joined by a raw rgb24
pipe (#97):

```
footage stage (ffmpeg #1, stdout = raw rgb24 frames):
[image/clip per segment] → scale (supersample×) cover crop → zoompan (big-hit punches; optional Ken Burns;
                            a constant zoom renders one frame and `loop`s it)
→ per-segment eq (color_punch saturation spike) → settb/setpts → xfade chain (beat offsets)
→ texture blend → grade (grade/saturation/vignette/grain/contrast), footage only (#86)
→ schematic linework PNG overlay → format=rgb24

compositing stage (ffmpeg #2, stdin = the footage):
→ settb/setpts → [reactive layer clips, FFV1+alpha, drawn per frame in a first pass]
→ HUD PNG overlay (alpha fade-in)
→ global fades → scale=out_range=tv,format=yuv420p
audio: atrim(window) → loudnorm -14 LUFS → aresample 48k → afade
encode: libx264 crf 18, preset faster (#108; was medium), AAC 192k, +faststart, yuv420p, 30 fps
```

FFmpeg 6 runs most of a filtergraph on one thread, so a single process used about 2.6
of 4 cores; the two stages run concurrently and use about 3.5. The pipe is lossless and
the compositor restores the footage timebase, so the frames, and the encoded file, are
byte-identical to the single-process graph (`tests/test_render_pipeline.py`). The split
sits after the linework overlay because that balances the stages best.

Variants: `16x9`, `9x16`, `1x1`, all full-length by default. Hook windows trim both video and audio to the
selected window.

Renderer notes:

- HUD is a Pillow PNG because ffmpeg lacks `drawtext`.
- Force `aresample=48000` after `loudnorm` (prototype emitted 96 kHz).
- Supersample factor is configurable (`style.supersample`, default 2×).
- `preview=True` renders a short, quarter-resolution, audio-less clip through the same
  graph for fast UI iteration.
- `progress=` / `cancel=` stream ffmpeg progress and abort mid-render; the UI runs full
  renders as background jobs.
- Temp files go in a per-render temp dir, always cleaned up.

## 5. CLI

```
vp analyze <track> [--bpm N] [--tempo-multiplier 0.5|1|2]
vp inspect <track>                     # print plan: cuts, windows, style, outputs
vp render  <track> [options]           # render one track
vp batch   <root>  [options]           # render every track folder under root
vp init    <track>                     # scaffold track.json / images/
vp ui      [--host H] [--port P] [--tracks DIR] [--out DIR] [--textures DIR] [--no-browser]
vp auth    youtube|instagram           # one-time sign-in for publishing (#119)
vp publish <track> [--to youtube,shorts,instagram] [--public] [--dry-run] [--force] [--out DIR]
```

Common flags: `--aspect`, `--out`, `--handle`, `--hook`, `--bpm`, `--tempo-multiplier`,
plus one flag per `STYLE_FIELDS` key (`--beats-per-cut`, `--font`, `--title-font`,
`--grade`, `--no-show-title`, ...), generated from the schema with its choices and ranges
(#48). `--font` is the bundled-face choice; `--title-font PATH` is the `.ttf` override.

Behavior:

- `--aspect`: `vertical`, `horizontal`, `square`, or `all` (default: all).
- `--hook`: `full` (default), `auto` (a scored window), or `START-END` seconds.
- `--hooks N`: the top N auto hook windows for 9:16 and 1:1 (1–3; `_hook1`.. `_hookN` when N > 1).
- `--force`: re-render even if outputs are current.
- `--jobs`: tracks rendered concurrently (default 1; ffmpeg is already multithreaded).
- Batch isolates failures, prints a `rendered n/m` summary, exits non-zero if any failed.
- Idempotency: skip when the output's sidecar fingerprint matches the current render
  inputs unless `--force` (see D17).

### 5.1 Local web UI (post-v1)

The CLI is the primary interface and the source of truth. **os.10.vs** (`vp ui`) is a
thin FastAPI wrapper over the same config/plan/render functions, keeping previews
and exports byte-identical to a headless run. Key constraints:

- **One style schema.** `config.STYLE_FIELDS` declaratively describes every style key
  (type, min/max/step, choices, help). `_validate_style` and the UI's generated controls
  both consume it, so adding a key later makes it validate *and* appear in the UI.
- **Deterministic preview.** `render(..., preview=True)` renders a short, quarter-
  resolution, audio-less clip for fast iteration. The UI shows all three aspects side by
  side (9:16, 1:1, 16:9) and slices around a real cut so the preview shows a transition.
  It is the same renderer, only smaller.
- **Jobs + progress.** `render(..., progress=cb, cancel=cb)` streams ffmpeg
  `-progress` (percent 0–100) and can be aborted mid-render. The UI runs full renders
  as background jobs with the same idempotency as the CLI (shared `vp/status.py`).
- **Minimal save.** The UI persists only the diff between the edited style and the
  resolved preset baseline, so `track.json` stays minimal and preset changes propagate.
- **Create projects.** `POST /api/tracks` (multipart: one audio + images + title)
  scaffolds a valid track folder reusing the DESIGN §3 contract and `track.py`
  validation, so anything created in the UI is exactly what the CLI accepts.
- **Manage projects.** Images are editable after creation: `GET/POST/DELETE/PUT
  /api/tracks/{id}/images` add, remove, and reorder (drag-and-drop). An explicit order
  is persisted as root-relative paths in `track.json` (same shape the CLI reads); with no
  explicit order the UI falls back to filename sorting. `DELETE /api/tracks/{id}`
  removes the folder after cancelling that track's jobs. Both resolve the folder
  leniently, so broken tracks can still be deleted.
- **Media (#105).** `TrackDetail.media` (also `GET /api/tracks/{id}/media`) lists the
  images, the clips, and the timeline in render order, each clip with its decode error
  (`clips.clip_error`, cached). `POST`/`DELETE /api/tracks/{id}/clips` add and remove
  files in `clips/`. `PUT /api/tracks/{id}/timeline` writes `timeline` (or, with `null`,
  removes it to return to the auto mix). Every image or clip add or remove re-syncs any
  explicit `clips`/`timeline` list (`_sync_media`), so `track.json` never names a
  missing file.
- **Playback only after completion.** Job summaries expose `url` only for `done`/
  `skipped` renders; publishing it mid-render let the browser latch onto a partially
  written mp4 that never recovered.
- **Post panel (#53).** `GET /api/tracks/{id}/post` returns the posting kit: saved
  `post` templates, their defaults, the filled-in title/description/hashtags, and the
  exported videos with thumbnail URLs. `PUT` saves the templates (empty fields drop out,
  so `track.json` keeps only what differs) and rewrites `post.txt`/`post.json` to match.
- Optional dependency: `pip install -e ".[ui]"`. Base install is unchanged.
- **Desktop app (#121, D18).** `vp desktop` serves the same app on a free 127.0.0.1
  port inside a native window. `DesktopApi` (`folders`, `choose_folder`, `reveal`) is
  the only extra surface. Reveal only accepts paths inside the output folder.

## 6. Outputs

```
out/<id>/                # id = track folder name
  <id>_16x9.mp4        # full track
  <id>_9x16.mp4        # full track (<id>_9x16_hook.mp4 with a hook window)
  <id>_1x1.mp4         # full track (<id>_1x1_hook.mp4 with a hook window)
  <id>_*.jpg           # one thumbnail per video: 1280x720 / 1080x1920 / 1080x1080
  <id>_post.txt|json   # posting kit: title, description, hashtags, videos (#53)
```

The posting kit (`vp/post.py`) is written after every CLI render and studio export,
for the variants that exist on disk. Each thumbnail is the finished video's frame at
the loudest beat that sits clear of the crossfades and the start/end fades (a
`fill`-ed `post` template supplies the text; see README "Post"). Thumbnails are
regenerated only when the video is newer; the text files are rewritten only when they
change.

`vp publish` (#119, `vp/publish.py`) reads the kit and uploads the 16:9 video to
YouTube, and the 9:16 video (hook 1 if it has windows) as a Short and as an Instagram Reel. A
video over a platform's length or size limit stops the run before any upload (#151),
rather than silently posting a shorter cut. It is private
first: YouTube uploads are `private` and Instagram is skipped without `--public`.
`<id>_published.json` records each post with the render's sidecar fingerprint, so
a rerun posts nothing twice. YouTube is the Data API v3 (loopback OAuth with PKCE,
resumable upload, `thumbnails.set`). Instagram uses the Facebook Login setup, the
only one that takes a local file: resumable REELS container, upload to rupload,
poll for `FINISHED`, then `media_publish`. Credentials live in `~/.config/vp/`.

Slug = lowercased title with non-alphanumerics collapsed to `-`. Override the root with
`--out`. `--debug` copies the beatmap and chosen hook window next to the outputs.

## 7. Repo layout (target)

```
os.10-visualizer-studio/
  pyproject.toml
  README.md
  DESIGN.md
  AGENTS.md
  vp/
    cli.py  track.py  analyze.py  plan.py  hud.py  audio.py
    render.py  config.py  status.py  fonts.py  textures.py
    assets/fonts/             # bundled OFL faces + licenses
    desktop.py                # `vp desktop`: native window over the studio
    ui/                       # local web studio
      server.py  static/      # app.js boots; components/ (Lit), core/ (store, actions)
  packaging/                  # PyInstaller spec + entry for the desktop app
  presets/
    vgm.json                  # overrides on the built-in datahud default
  textures/                   # starter texture library + picker choices
  tests/
    test_config.py  test_plan.py  test_analyze.py  test_windows.py
    test_hud.py  test_audio.py  test_cli.py  test_render_smoke.py
    test_ui.py  test_textures.py
  scripts/
    make_fixtures.py  make_textures.py
  fixtures/                           # generated, gitignored
  out/                                # generated, gitignored
```

## 8. Testing

- **Unit:** timeline math (offsets, durations, total = window, no negative offsets),
  energy-reactive cut selection, hook scoring/rebasing, tempo overrides, text
  wrapping/layout, discovery/precedence, slug/naming, cache invalidation, config schema.
- **Integration:** render `fixtures/d_short` for all variants; assert with `ffprobe`:
  resolution (1080×1920, 1080×1080, 1920×1080), fps, duration ±0.1 s, 48 kHz audio,
  faststart, TV-range yuv420p; hook window alignment on a long fixture.
- **Reactive layers + UI:** spectrum drawing and FastAPI endpoints/jobs (UI tests skip cleanly when
  the `.[dev,ui]` extras are absent).
- **CI:** `.github/workflows/ci.yml` installs `.[dev,ui]`, installs ffmpeg + DejaVu fonts,
  generates fixtures, and runs `pytest -q` (141 tests at the time of writing).

## 9. Performance

- Analysis is a one-time cost per track (cached; ~1–3 s).
- Rendering is dominated by `zoompan` + x264. Prototype: ~0.7× realtime for 9:16 at
  2× supersample. Target ≤ 1× realtime for the full 16:9 render.
- Hook windows (9:16 / 1:1) are cheaper because they only render 30–60 s.
- Optimizations kept in reserve: lower supersample factor, `preset veryfast`,
  pre-scaled image cache, concurrent variants.

## 10. Prototype issues (resolved)

- `showwaves` SIGKILL → replaced with the Pillow waveform strip (#15), itself later
  removed in favor of the spectrum layer (#87).
- `loudnorm` → 96 kHz → forced `aresample=48000`.
- No `drawtext` in Homebrew ffmpeg → Pillow HUD.
- Synthetic fixtures mis-detect tempo → documented `overrides.bpm` / `tempo_multiplier`.
- Horizontal output → verified by the ffprobe smoke tests.
- CI red after the UI landed → install `.[dev,ui]` + `httpx` (#26).

## 11. Decisions (locked, status updated post-v1)

- **D1 — Visual preset.** Revised in #88: the data-HUD look is the default
  (`DEFAULT_STYLE`, preset name `datahud`), and `vgm` is the one variant. The earlier
  `clean`/`punchy`/`balanced` presets and `auto` are retired, and their names fall back to
  the default with a warning.
- **D2 — Cut strategy.** Section-paced (#11): cut on every detected section, hold
  through intros and breakdowns, cut faster on drops and loud sections. No clustering
  or learned model: labels come from loudness steps, so they're deterministic and
  explainable. Fixed interval is the fallback and `overrides.cuts` is the escape
  hatch.
- **D3 — Audio strip.** Resolved: deterministic scrolling Pillow strip (#15); ffmpeg
  `showwaves` is never used.
- **D4 — Video snippets.** Resolved in #14: `clips/` video files are timeline segments.
  The planner takes the media kinds in timeline order and tags each segment `image` or
  `video`; cut timing ignores the kind. A clip segment reads the clip from frame 0,
  loops it (`-stream_loop -1`) when short, conforms it with `fps`, then runs the same
  cover-crop/zoompan (`d=1`, one output frame per input frame) and color chain as a
  still, and is cut with `trim`. Clips that fail a first-frame decode probe
  (`vp/clips.py`) drop out of the timeline with a warning, and stills take their
  segments. Image-only tracks produce identical graphs and fingerprints. Studio clip
  management followed in #105. In-points and speed ramps followed in #109
  (`clip_options`): per clip rather than per timeline entry, so they work with the auto
  mix and the studio's timeline stays a list of paths.
- **D5 — Text.** Title + artist + handle; bundled OFL faces with `font`/`meta_font`,
  `text_case`, `tracking`, and `line_spacing`. `title_font` remains a path override.
- **D6 — Naming.** `<id>_16x9.mp4`, `<id>_9x16.mp4`, `<id>_1x1.mp4`; a hook window adds
  `_hook` (`_hook1`, `_hook2`, ... when `hook.count` > 1, #52), where
  `<id>` is the track folder name (#42; originally a title slug, which collided on
  duplicate titles and moved outputs on rename). Titles are display-only.
- **D7 — Tempo override.** `overrides.bpm` + `tempo_multiplier` + `--bpm`.
- **D8 — Batch concurrency.** Default `--jobs 1`; expose the flag.
- **D9 — Loudness.** -14 LUFS integrated, -1.5 dBTP true peak, 48 kHz AAC.
- **D10 — FPS.** 30 default; 60 optional later.
- **D11 — Length/versioning.** Every aspect is the full track (#151; 9:16 and 1:1 were
  auto hooks before). 9:16 and 1:1 can opt into a 30–60 s hook (default 45 s),
  auto-selected or set by hand.
- **D12 — Formats.** 9:16, 1:1, and 16:9 at 30 fps.
- **D13 — Vibe tailoring.** Retired with `auto` in #88. The music shapes the look
  through the reactive layers and energy-reactive cuts instead of a preset switch.
- **D14 — Color/effects.** `contrast`, `saturation`, `beat_punch`, `color_punch`,
  `vignette`, `grain`, `texture`, and `texture_blend` shipped via `config.STYLE_FIELDS`.
  The `textures/` library feeds a studio dropdown; relative names resolve through
  `vp/textures.py`. `grade` supports `sunset`/`night`/`fog` `eq` filters and `analog`
  (a `colorbalance` warm-poison cast, #20); `saturation: 0` is true monochrome.
  `color_punch` (#21) emits a per-segment `eq=saturation=...:eval=frame` that spikes at
  each cut and decays ~0.3 s, with the baseline scaled by the segment's beat energy. The
  `vgm` preset adds a Pillow watermark layer (`watermark`, `watermark_*`, `show_title`);
  issue #37.
- **D15 — Web studio (os.10.vs).** `vp ui` is an optional FastAPI client over the same
  engine (preview/jobs/create-project); the CLI remains the source of truth. Render jobs,
  progress/cancel, playback, the drag-and-drop builder + image reorder (#24), inline
  metadata, and debounced autosave (#25) are shipped. #113 streamlined it: grouped,
  labeled controls with a collapsed Advanced section, one Export for all aspects, and
  the A/B compare (#23) removed. #29 split the frontend into Lit components
  (vendored, light DOM, layered CSS) with one observable store, still with no build step.
- **D16 — VGM look (#37).** A single `vgm` preset supplies a film grade + a translucent
  watermark overlay layer, all in the existing FFmpeg + Pillow pipeline (no
  shaders/generators, single encode pass). Adds a `text` `STYLE_FIELDS` type for
  `watermark_text`; overlays are gated by toggles + dropdowns in the UI (no path-based
  inputs). Optional soft-blend watermark variant deferred.
- **D18 — Desktop app (#121).** `vp desktop` wraps the studio in a pywebview window
  over the system webview, with the FastAPI server on a uvicorn thread in the same
  process. We chose this over Electron (bundled Chromium, about 150 MB, plus a Python
  sidecar to supervise) and Tauri (Rust plus a sidecar). The frontend stays one
  codebase: the desktop-only controls appear only when `window.pywebview.api` exists.
  Folder changes swap the ASGI app behind one server (`SwappableApp`), so `create_app`
  is unchanged. ffmpeg is found, not bundled (GPL x264 builds; `packaging/README.md`).
  Quitting cancels jobs and holds both render lanes before the server stops. PyInstaller
  packaging; `freeze_support()` keeps the forkserver/spawn pool working when frozen.
- **D17 — Fingerprint idempotency (#40).** Skips are decided by a sha256 fingerprint stored
  in `<output>.vp.json`, not by mtimes. It covers the resolved style (after preset and
  `auto`), HUD text, aspect, window, preview flag, cut overrides, the beatmap, input file
  identities (path + size + mtime for audio, images, texture, fonts) and
  `status.RENDER_VERSION`. `render()` deletes the sidecar before encoding and writes it
  only on success, so partial renders are never treated as current. Bump
  `RENDER_VERSION` when a code change alters output for identical inputs.

## 12. Milestones

- **M0 — Prototype (done):** discovery, librosa analysis, ffmpeg Ken Burns render, CLI,
  fixtures.
- **M1 — Design locked (done).**
- **M2 — Core rebuild (done):** config/presets + `STYLE_FIELDS`, energy-reactive planner +
  hook windows, HUD (title/artist/handle), renderer (3 variants, 48 kHz, TV-range),
  CLI (aspects, hook, idempotency, jobs, inspect), unit + ffprobe tests, CI (with the
  `.[dev,ui]` follow-up in #26).
- **M3 — Polished (mostly shipped):** `clean`/`punchy`/`balanced` presets (#10), Pillow
  waveform (#15), grain/vignette/texture (#16), README (#13), vibe-aware presets (#19).
  Section/phrase detection (#11) followed post-M5. Open: performance (#12).
- **M4 — Expansion:** video snippets (#14) landed with M5; waveform and overlays landed early.
- **Post-v1 — Web studio:** foundation, jobs/progress/playback/A-B, create-project, image
  editing (#38), track deletion (#39), drag-and-drop builder + reorder (#24), inline
  metadata, and autosave (#25) are implemented, and the frontend is Lit components (#29).
- **Post-v1 — Color (#20/#21):** `saturation`/`grade` (including `analog`) and
  beat-reactive `color_punch` ship in the finish chain; mono at `saturation: 0`.
- **Post-v1 — VGM preset (#37):** `vgm` preset ships with a `grade` filter (sunset/night/
  fog), a Pillow `VGM` watermark (bundled Anton, `watermark` + `watermark_*` keys), and
  `show_title` to compose or suppress the standard HUD; all overlay options are UI
  toggles/dropdowns. Soft-blend watermark variant and standalone grade keys are deferred.
- **M5 — Data-HUD (epic #80, done):** the reactive data-HUD becomes the
  *default* experience: a track rendered with no options set should be ready to post for
  most beats, and knobs remain only for tuning. Images and clips set the mood
  underneath; most of the motion comes from music-reactive overlay layers drawn per
  frame. We borrow the instrument-readout genre, not any artist's template. Features
  that don't serve this look are removed. Done: the reactive overlay engine and the
  spectrum analyzer (#81); overlays composite above the grade (#86); the scrolling
  waveform is removed (#87); the data-HUD is the default, with `dim`, a spectrum
  `backplate`, luma grain, and the old presets and `auto` retired (#88); readouts
  (#82): clock, BPM, detected key, beat cells, band meters, and spectrum note callouts,
  each with a `show_*` toggle, in bundled JetBrains Mono; the schematic background
  (#83): seeded circuit linework with nodes pulsing on bands and downbeats; video clips
  as timeline segments (#14, see D4).
- **Post-M5 — Render speed (#97):** two piped ffmpeg stages and looped constant-zoom
  stills (§4.5); a 90 s 16:9 render on 4 cores went from 287 s to 220 s, output
  byte-identical.
- **Post-M5 — Multiple hooks (#52):** `hook.count` / `--hooks N` renders the top N
  auto windows (at most 25% overlap) as `_hook1`..`_hookN`; hook 1 never moves (§4.3).
- **Post-M5 — Posting kit (#53):** a thumbnail per video plus `<id>_post.txt`/`.json`
  (title, description, hashtags from the metadata and `post` templates) beside every
  render (§6).
- **Post-M5 — Publishing (#119):** `vp publish` uploads the kit's videos to YouTube,
  Shorts, and Instagram Reels; private first, with a ledger against double posts (§6).
- **Post-M5 — Edit polish:** render speed part 2 (#108), clip in-points and speed
  ramps (#109), and section detection (#11: every arrangement change is a cut, pace
  follows the section label).
- **Post-M5 — Sampler look (#136):** a second look beside the photo one, inspired by
  instrument-display visualizers where the data is the picture: a hardware/electronics
  board (sampler-style LED readouts, pitch table, event log, spectrum screen, pads and
  knobs, a waveform scrubber). #140 makes the top the player (art, title, artist,
  album, scrubber) and eases the knobs. `style.look`;
  everything that moves is data.

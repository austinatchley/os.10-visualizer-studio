# os.10.vs

[![CI](https://github.com/austinatchley/os.10-visualizer-studio/actions/workflows/ci.yml/badge.svg)](https://github.com/austinatchley/os.10-visualizer-studio/actions/workflows/ci.yml)

**Visualizer studio by os.10.** Turn a beat plus a few stills into beat-synced visualizers from the command line:

- **16:9** full-track visualizer for YouTube
- **9:16** and **1:1** for Reels / Shorts / feed: the full track, or a short hook window
- Section-aware cuts: a cut on every intro/build/drop/breakdown change, holding through
  quiet parts and cutting faster on drops (`vp inspect` shows the sections)
- Batch a whole folder of beats, deterministically

Built for macOS + Homebrew ffmpeg, but the pipeline itself is plain Python + FFmpeg.

## Requirements

- macOS, Linux, or Windows (CI tests all three)
- Python 3.12+
- `ffmpeg` and `ffprobe` on `PATH`, any recent build with libx264:
  `brew install ffmpeg` (macOS), `sudo apt install ffmpeg` (Debian/Ubuntu), or
  `winget install Gyan.FFmpeg` (Windows)

The fonts are bundled. Only the `clean` face uses a system sans (Arial, DejaVu, or
Liberation); `style.title_font` overrides it. Text is drawn with Pillow, not ffmpeg's
`drawtext`, so any ffmpeg build works.

## Install

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e .
```

On Windows (PowerShell): `py -3.12 -m venv .venv`, then `.venv\Scripts\Activate.ps1`.

For development (tests, including the web UI):

```bash
pip install -e ".[dev,ui]"
```

For the local web UI (optional):

```bash
pip install -e ".[ui]"
```

For uploading to YouTube and Instagram (optional, see [Publishing](#publishing)):

```bash
pip install -e ".[publish]"
```

## Quickstart

```bash
vp init tracks/midnight-drive
# drop audio.wav into tracks/midnight-drive/
# drop 01.jpg / 02.jpg / 03.jpg into tracks/midnight-drive/images/
vp inspect tracks/midnight-drive   # review cuts, hook window, outputs
vp render  tracks/midnight-drive   # render every variant
```

Batch a catalog:

```bash
vp batch tracks --jobs 2
```

## Track folder

```
tracks/midnight-drive/
  audio.wav            # or mp3/flac/m4a/aiff/ogg; exactly one
  title.txt            # OR track.json -> "title"
  images/              # OR images in the folder root
    01.jpg
    02.jpg
    03.jpg
  clips/               # optional video snippets (mp4/mov/m4v/webm/mkv)
    a.mp4
  track.json           # optional manifest
```

- Audio: the first matching file in the folder root (more than one requires `audio`).
- Images: `images/` if present, else image files in the root; sorted by filename and
  cycled through the edit. One or more required; three is the expected default.
- Clips: video files in `clips/` (never the root), sorted by filename and mixed between
  the images. Optional; see [Clips](#clips).
- Title: `track.json.title` → `title.txt` → cleaned folder name.
- Originals are never modified; cover-cropping happens at render time per aspect.

## Manifest (`track.json`)

Everything is optional. Only include what differs from the defaults.

```json
{
  "title": "Midnight Drive",
  "artist": "AUSTIN",
  "handle": "@austinatchley",
  "album": "night drives",
  "audio": "audio.wav",
  "images": ["images/01.jpg", "images/02.jpg", "images/03.jpg"],
  "style": {
    "preset": "datahud",
    "beats_per_cut": 8,
    "crossfade": 0.35,
    "zoom": 0.0,
    "fps": 30,
    "supersample": 2,
    "title_font": null,
    "font": "redaction",
    "meta_font": "clean",
    "text_case": "upper",
    "tracking": 0.02,
    "line_spacing": 1.12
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
    "cuts": [12.0, 28.5, 41.0],
    "hook": { "start": 32.0, "end": 76.0 }
  },
  "post": {
    "title": "{title} (prod. {artist})",
    "description": "{title}\nprod. {artist}",
    "tags": ["lofi", "chillbeats"]
  }
}
```

### Style keys

| Key | Default | Notes |
|---|---|---|
| `look` | `photo` | `photo`: your images under the data HUD. `sampler`: a hardware-style board where the data is the picture (LED readouts, pitch table, event log, spectrum screen, pads, knobs, a waveform scrubber). The top is the player: the art, then the title, artist and `album`, the scrubber and the time. The `sampler` preset sets it, with the LEDs matched to the art (`accent_from_art`; orange for black-and-white art) |
| `preset` | `datahud` | `datahud` (the default look), `vgm`, or `sampler`. Retired names (`clean`, `punchy`, `balanced`, `auto`) fall back to `datahud` with a warning |
| `beats_per_cut` | `8` | Base interval; drops cut at half, intros and breakdowns at double |
| `crossfade` | `0.35` | Seconds; clamped to 40% of the shortest segment |
| `fade_in` | `0` | Seconds of fade from black + audio fade-in at the start. `0` opens on a full-brightness frame, which platforms may use as the cover; a hook that starts mid-track still gets a 20 ms audio fade so it doesn't click |
| `fade_out` | `0.8` | Seconds of fade to black + audio fade-out at the end; `0` = off. Both shrink proportionally on clips shorter than their sum |
| `zoom` | `0` | Ken Burns drift per cut (`1.0 → 1+zoom`, alternating in/out); `0` = still |
| `fps` | `30` | `24`, `30`, or `60` |
| `supersample` | `2` | Pre-zoom upscale factor (1–4); higher = sharper/slower |
| `contrast` | `1.0` | Luma contrast (`0.5–2.0`) |
| `saturation` | `1.0` | Color saturation (`0–2`); `0` renders true monochrome (and scales `color_punch` down with it) |
| `beat_punch` | `0.01` | Gentle zoom punch on big hits (loud, sharp beats): eases in over 0.15 s, settles within ~1 s (`0–0.3`) |
| `color_punch` | `0.2` | Saturation spike at each cut that decays over ~0.3s (`0–1`); baseline follows energy |
| `dim` | `0.15` | Darken the footage under the overlays (`0–0.6`); scales toward black, so bright skies drop most |
| `vignette` | `0.25` | Edge darkening strength (`0–1`); `0` = off |
| `grain` | `0.15` | Luma film-grain amount (`0–1`); `0` = off, fixed seed |
| `texture` | `null` | Texture name from `textures/` (or a custom image path) |
| `texture_blend` | `multiply` | `multiply`, `overlay`, `screen`, or `softlight` |
| `fit` | `cover` | `cover` crops images to fill the frame; `contain` shows the whole image over a blurred, darkened copy of itself (best for square album art in 16:9 / 9:16) |
| `title_font` | system Arial Bold | Path to a `.ttf`; overrides `font` |
| `font` | `redaction` | Bundled face: `redaction`, `redaction-regular`, `redaction-italic`, `tiny5`, `tiny5-round`, `tiny5-jitter`, `pixelify`, `silkscreen`, `syne`, `instrument`, `anton`, `mono`, or `clean` |
| `meta_font` | `auto` | Face for artist/handle; `auto` matches the title |
| `text_case` | `preserve` | `preserve`, `upper`, or `lower` |
| `tracking` | `0.0` | Letter spacing in em (`-0.05`–`0.25`) |
| `line_spacing` | `1.12` | Title line-height multiplier (`1.0`–`1.5`) |
| `grade` | `none` | Film grade (`none`, `sunset`, `night`, `fog`, or `analog` — the warm poison cast) |
| `show_title` | `true` | Show the title/artist/handle HUD |
| `watermark` | `false` | Giant translucent watermark overlay (on/off) |
| `watermark_text` | `postbag` | Watermark text; `watermark` turns it on/off |
| `watermark_font` | `anton` | Watermark typeface (any bundled face) |
| `watermark_opacity` | `0.15` | Watermark opacity (`0–0.5`) |
| `watermark_width` | `0.95` | Watermark width as a fraction of frame width |
| `watermark_stroke` | `0.06` | Watermark outline thickness as a fraction of font size |
| `watermark_x` / `watermark_y` | `0.0` | Watermark offset (`-1..1`; `0` = center, magnitude bleeds off-frame) |
| `spectrum` | `true` | Music-reactive spectrum analyzer layer (log-frequency curve with trailing lines), drawn per frame. Adds a drawing pass: roughly +35% render time |
| `spectrum_height` | `0.22` | Plot height as a fraction of frame height (`0.05–0.6`) |
| `spectrum_y` | `1.0` | Plot vertical position: `0` top, `0.5` centered, `1` on the bottom edge |
| `backplate` | `0.6` | Soft dark plate behind the reactive layers so they read on bright images (`0–1`); `0` = off |
| `accent_color` | `#d9708f` | Accent for reactive layers (`#rrggbb`); the studio shows a color picker |
| `accent_from_art` | `false` | Take the accent from the album art (the first image) instead: its dominant colored hue, brightened to glow on the dark panels. Neutral art (black and white, gray) keeps `accent_color`. On in the `sampler` preset. CLI `--accent-from-art` / `--no-accent-from-art`; studio **Match art color**, where the accent picker then shows the art's color, locked |
| `show_clock` | `true` | Readout: track position / total (`01:35 / 02:36`) |
| `show_tempo` | `true` | Readout: BPM and detected key (`99  C# MIN`) |
| `show_beats` | `true` | Readout: four beat-in-bar cells; the downbeat lights in the accent color |
| `show_meters` | `true` | Readout: sub / low / mid / high band meters |
| `show_notes` | `true` | Note callouts (`C#3 138Hz`) on the spectrum's strongest low peaks; needs `spectrum` |
| `schematic` | `true` | Circuit-trace background: seeded linework (one board per track, thinning toward the middle) whose nodes glow with the band meters and flash on downbeats |
| `schematic_density` | `0.5` | How many traces the board draws (`0.1–1`) |
| `schematic_opacity` | `0.24` | Linework opacity (`0–0.6`); `0` hides the traces, nodes still pulse |

The defaults *are* the look: a track with no `style` renders the **data-HUD**
(`datahud`). The footage is dimmed and graded underneath, and a music-reactive
spectrum sits on a soft backplate with note callouts on its peaks, over a faint
circuit-board schematic whose nodes pulse with the music. An instrument strip
across the top shows the clock, beat cells, BPM, key, and band meters in a bundled
monospace face (JetBrains Mono), with crisp text on top. It aims to be ready to post
for most beats without changes. Every key above is a knob for tuning to taste.

Presets are style overrides layered on the defaults, and can themselves be overridden
per track or per command:

- **`vgm`** — the data-HUD with a sunset grade and a giant translucent `postbag`
  watermark instead of the title: `grade: sunset`, `show_title: false`,
  `watermark: true`, `grain: 0.08`, `vignette: 0.2`.

### Fonts

Bundled under `vp/assets/fonts/` (all SIL OFL, licenses included):

- **Redaction 50** — Regular / Bold / Italic (rough, printed serif)
- **Tiny5 Duo** — Black plus variable Round/Jitter instances (chunky pixel display)
- **Pixelify Sans** — Bold pixel sans
- **Silkscreen** — classic pixel type
- **Syne** — ExtraBold experimental geometric
- **Instrument Serif** — editorial contrast
- **Anton** — condensed impact
- **JetBrains Mono** — SemiBold monospace (`mono`); the data readouts always use it
- **DSEG7 Classic** — Bold seven-segment digits for the sampler look's LED readouts

`clean` falls back to system Arial/DejaVu. Set `title_font` to a path to override the
dropdown for a specific track.

### Textures

`textures/` ships a starter library (`grain-35mm`, `dust-scratches`, `halftone`, `paper`,
`concrete`). Regenerate it deterministically with:

```bash
python scripts/make_textures.py
```

The studio's `texture` control is a dropdown populated from that library; `vp ui
--textures DIR` points at a different library. Relative `style.texture` names resolve
under `textures/`, while `vp render --texture PATH` still accepts a custom image file.

### Clips

Video snippets play as timeline segments alongside the stills (#14). Drop them in
`clips/` and they are spread evenly between the images, each used once per pass, with
the edit opening on a still: three images and two clips play
`01 a 02 b 03`, then repeat. Cuts are planned exactly as for stills; clips only change
what a segment shows.

- Each clip starts from its first frame (or its in-point) at its segment, loops if it is
  shorter than the segment, and is cut at the segment end. It is cover-cropped to each aspect and
  conformed to the output fps, and it gets the same beat punch and color treatment as a
  still. Clip audio is ignored.
- `"clips": ["broll/a.mp4"]` in `track.json` replaces the `clips/` scan (`[]` turns clips
  off).
- `"timeline": ["images/01.jpg", "clips/a.mp4", "clips/a.mp4", "images/02.jpg"]` sets
  the exact order instead of the auto mix. Segments cycle through it, and entries may
  repeat.
- `"clip_options"` sets an in-point and a speed per clip (#109), keyed by the clip's
  path:

  ```json
  "clip_options": {
    "clips/a.mp4": {"start": 2.5},
    "clips/b.mov": {"start": 1, "speed": 0.5, "ramp_to": 2}
  }
  ```

  `start` skips that many seconds of the file (dead air at the top). `speed` plays it
  slower or faster (0.25–4). `ramp_to` changes the speed linearly across each
  segment the clip plays in, ending at that speed, so `0.5` → `2` speeds up into the
  next cut, which lands on a hit. A looping clip restarts from the top of the file,
  not from `start`. It works with the auto mix and with `timeline`; deleting a clip in
  the studio removes its entry.
- A clip ffmpeg cannot decode is skipped with a warning and the images take its
  segments; `vp inspect` shows the timeline that will actually render, and the studio
  flags the clip. At least one image
  is always required.

### Hook

Every export is the full track by default. A hook makes the vertical and square exports
a short window instead; horizontal is always the full track.

- `mode: "full"` (default) renders the whole track.
- `mode: "auto"` (or `--hook auto`, or the studio's **9:16 / 1:1 length** menu) picks a
  30–60s high-energy window (`target`, default 45s).
- `start`/`end` (or `overrides.hook`, or `--hook START-END`) force an exact window.
- Tracks shorter than the target render full-length; their filenames omit `_hook`.
- `count` (1–3, default 1; or `--hooks N`) renders the top N auto windows for 9:16 and
  1:1, best first, as `_hook1`, `_hook2`, ... Windows overlap by at most 25%;
  a track too short for N such windows renders fewer. Hook 1 is the same window
  whatever the count. `--hooks N`, or a `count` above 1 with no `mode`, implies `auto`;
  `--hooks` with `--hook full` is an error. `vp inspect` lists every window with its score.

### Overrides

- `bpm` — re-run beat tracking with this tempo prior (fixes half/double-time reads).
- `tempo_multiplier` — `0.5`, `1`, or `2`; adjusts the beat grid after analysis.
- `cuts` — absolute seconds; replaces the automatic cut list.
- `hook` — absolute `{start, end}` seconds.

Precedence: defaults → preset → `track.json.style` → CLI flags.

### Post

Every render also writes a posting kit (see Outputs). The optional `post` section
shapes its text; with none set you get `<artist> - <title>`, a short description
(title, `prod.` artist, handle), and hashtags. The kit is for sharing music, not
selling beats, so BPM and key stay out of the text.

- `title`, `description` — templates over `{title}`, `{artist}`, `{handle}`, `{bpm}`,
  and `{key}` (detected, e.g. `C# minor`). A line whose placeholders are all empty is
  dropped, and a separator left hanging by an empty value is trimmed.
- `tags` — replaces the generic hashtags (`#newmusic #instrumental #beats`). Tags for
  the title and artist are always added first.

## Commands

```bash
vp init    <track>                     # scaffold folder, images/, track.json
vp analyze <track> [--bpm N] [--tempo-multiplier 0.5|1|2]
vp inspect <track>                     # print style, sections, hook windows + scores, cuts, outputs
vp render  <track> [options]           # render one track
vp batch   <root>  [options]           # render every track folder under root
vp ui      [options]                   # launch the local web studio (dark theme)
vp desktop [--tracks DIR] [--out DIR]  # the studio in its own window ([desktop] extra)
vp auth    youtube|instagram           # sign in once for publishing
vp publish <track> [options]           # upload renders to YouTube / Shorts / Instagram
```

Common options for `inspect`, `render`, and `batch`:

```
--aspect vertical|horizontal|square|all   (default: all)
--out DIR                                 output root (default: out/)
--handle @name
--hook full|auto|START-END                9:16 and 1:1 length (default full)
--hooks N                                 top N auto hook windows (1-3)
--bpm N  --tempo-multiplier 0.5|1|2
```

Every style key also has a flag: the key with dashes, e.g. `--beats-per-cut 4`,
`--grade analog`, `--font anton`, `--title-font /path/to/font.ttf`, `--fade-out 0`,
`--no-show-title`. Booleans take `--key` / `--no-key`. `vp render --help` lists them all
with their choices and ranges; they are generated from `config.STYLE_FIELDS`, so new
style keys get a flag automatically.

> **Changed:** `--font` now picks a bundled face (`anton`, `syne`, ...). The old
> `--font PATH` (a `.ttf` file) is now `--title-font PATH`.

`render` and `batch` also accept:

```
--force        re-render even when outputs are up to date
--reanalyze    ignore the cached beatmap
--jobs N       batch concurrency (default 1; ffmpeg is already multi-threaded)
```

`render` additionally accepts `--variant-jobs N` (default 1) to render aspects
concurrently — useful for `--aspect all`, where the 16:9 render is the long pole and
the others can run alongside it.

Renders are idempotent: each output gets a `<name>.mp4.vp.json` sidecar recording a
fingerprint of everything that shaped it (resolved style and preset, title/artist/handle,
aspect, hook window, beatmap, audio/image/texture/font files, renderer version). A rerun
skips an output only when the fingerprint matches, so changing `--preset`, a style flag,
a preset file, or a texture re-renders it. `--force` always re-renders.

## Local web UI

The CLI stays the headless core; **os.10.vs**, the `vp ui` web studio, is a thin client
over the same engine (config, resolution, rendering), so anything it produces matches a
CLI run exactly.

```bash
pip install -e ".[ui]"
vp ui --tracks tracks      # opens os.10.vs in the browser
```

`vp ui` options: `--host`, `--port` (default `127.0.0.1:8321`), `--tracks DIR`
(default `tracks/`), `--out DIR` (default `out/`), `--textures DIR` (default
`textures/`), `--no-browser`.

The studio has a track picker, a **New Project** dialog that scaffolds a track from
dragged-in (or browsed) audio + images (validated against the same extensions as the
CLI), a style panel built from the same `STYLE_FIELDS` schema that validates config
and laid out by `config.STUDIO_LAYOUT` (Cuts, Text, Layers and Look up front; fades,
typography details, grade numbers, punches and layer geometry under a collapsed
**Advanced**), three-up previews for
9:16 / 1:1 / 16:9 (a 4 s slice around a cut, quarter-resolution, audio-less), and
**autosave**: style edits persist to `track.json` ~1 s after you stop tweaking (validated
through the same `resolve_style` path, so an invalid value never reaches disk), with a
**Reset to preset** action to discard changes. Textures are selected from the
`textures/` library instead of typing a path. A few keys have no studio control
(`config.STUDIO_HIDDEN`: `title_font`, `fps`, `supersample`, `zoom`, `texture_blend`,
and the watermark font/opacity/size/stroke/position); set them in `track.json`, a
preset, or with CLI flags. Studio edits keep whatever values they already have.
The panel shows only the controls the current `look` uses (`config.LOOK_STYLE_KEYS`): with
the `sampler` look that is the preset, look, accent color, and note callouts (plus
the advanced fades). Hidden values stay in `track.json` and come back when you
switch to `photo`.

An existing track's **Media** strip lives at the top of the track view and shows the
timeline in render order (#105). **+ Images** and **+ Clips** add files (clips go to
`clips/`), × removes a card and deletes its file, and clips are marked. A clip ffmpeg
can't decode is flagged **broken** (hover for the reason); renders skip it. Dragging
reorders: on a track without clips it rewrites the `images` order, as before. With
clips it writes `timeline` to `track.json`, and **Use auto mix** removes it again.
Adding or removing files keeps an explicit `timeline` or `clips` list valid: new files
go at the end and deleted ones drop out. The track list and header show the clip count. The track header has inline **title / artist / album / handle** fields
that write back to `track.json`; the track keeps its folder-based id, so renaming never
moves outputs. **Delete
track** removes the whole folder after a confirmation; running jobs for that track are
cancelled first.

Full renders run as background **jobs** with live progress (streamed from ffmpeg), an
up-to-date skip that matches the CLI's idempotency exactly, per-job cancel for queued and
running renders, and in-browser playback of finished videos. **Export** queues all three
aspects (9:16 and 1:1 first, then 16:9); exports run one at a time.

The **Post** panel below Export edits the posting kit's `post` templates (title,
description, hashtags; they autosave to `track.json`), shows the filled-in title and
caption with **Copy** buttons, and shows each exported video's thumbnail (click one to
open the video). Every export refreshes the kit.

### Desktop app

`vp desktop` opens the same studio in its own window instead of a browser tab (#121).
It runs the same server and frontend in one process, and the window is the system
webview (WKWebView on macOS, WebView2 on Windows, WebKitGTK or Qt on Linux).

```bash
pip install -e ".[desktop]"
vp desktop                 # first launch asks for your tracks folder
```

The app remembers the tracks and output folders between launches. The top bar shows
both; click one to choose another folder with the system picker. Finished exports get
a **Show file** button and the Post panel a **Show files** button that reveal them in
Finder/Explorer. These controls appear only in the app; `vp ui` in a browser is
unchanged. Closing the window cancels running exports and waits until their ffmpeg and
worker processes exit. `--tracks`/`--out` override the folders for one launch without
saving them.

The app finds ffmpeg on `PATH` or in the Homebrew folders (a Finder launch doesn't see
your shell's `PATH`). If it can't, the window says how to install it. To build a
double-clickable `os.10.vs.app` (macOS) or `os.10.vs.exe` folder app (Windows), see
[`packaging/README.md`](packaging/README.md).

## Outputs

```
out/<id>/
  <id>_16x9.mp4        # full track
  <id>_9x16.mp4        # full track (<id>_9x16_hook.mp4 with a hook window)
  <id>_1x1.mp4         # full track (<id>_1x1_hook.mp4 with a hook window)
```

Next to them is the posting kit (#53), refreshed by every `vp render`/`vp batch` run
and every studio export:

```
  <id>_16x9.jpg        # 1280x720 YouTube thumbnail
  <id>_9x16.jpg        # 1080x1920 cover; one .jpg per rendered .mp4
  <id>_1x1.jpg         # 1080x1080 cover
  <id>_post.txt        # title, description, hashtags: ready to paste
  <id>_post.json       # the same, plus each video's file, thumbnail, and window
```

Thumbnails are frames grabbed from the finished video (the loudest beat clear of any
crossfade or fade), so they show the whole look. They are JPEG because YouTube caps
custom thumbnails at 2 MB. A thumbnail is redone only when its video is newer.

A hook window adds `_hook` to the name. With `hook.count` > 1 the short exports are numbered best first:
`<id>_9x16_hook1.mp4`, `<id>_9x16_hook2.mp4`, ... (same for `1x1`).

A track shorter than the hook target renders full-length, without the suffix. `<id>` is the track's folder name, so two tracks with
the same title never collide and renaming a title keeps its outputs. A custom `--out`
nests by id: `<out>/<id>/...`.

## Publishing

`vp publish` uploads a rendered track using its posting kit, so it posts exactly what
`vp render` made, with the kit's title, description, hashtags and thumbnail:

| Target | Video | Notes |
|---|---|---|
| `youtube` | `<id>_16x9.mp4` | category Music, custom thumbnail (`<id>_16x9.jpg`) |
| `shorts` | `<id>_9x16.mp4`, or hook 1 | YouTube makes a vertical video of 3 min or less a Short |
| `instagram` | `<id>_9x16.mp4`, or hook 1 | a Reel shared to feed; the cover is the kit's thumbnail frame |

```bash
vp publish tracks/foo --dry-run            # show what would be posted; no network
vp publish tracks/foo                      # YouTube + Shorts, private
vp publish tracks/foo --public             # public, and Instagram too
vp publish tracks/foo --to instagram --public
```

**Length limits.** Shorts take up to 3 minutes; Reels up to 15 minutes and 300 MB. If a
video is over, `vp publish` stops before uploading anything. Render a hook window
(`vp render TRACK --aspect vertical --hook auto`) or leave that target out with `--to`.

**Private first.** YouTube uploads are private unless you pass `--public`. Instagram has no
private posts, so it is skipped unless you pass `--public`. Check the private uploads in
YouTube Studio, then make them public there.

**No double posts.** `out/<id>/<id>_published.json` records each post (target, file, the
render's fingerprint, id, URL). A rerun skips anything already posted from the same
render; a re-render is a new video. `--force` posts again anyway. Without `--out`,
`vp publish` reads `out/`, like `vp render`.

Credentials are stored in `~/.config/vp/` (mode 600; `$VP_CONFIG_DIR` overrides), never
in the repo or `track.json`.

### YouTube setup (once)

1. In the [Google Cloud console](https://console.cloud.google.com/), create a project
   and enable **YouTube Data API v3**.
2. Set up the **OAuth consent screen** (External), add your Google account as a test
   user, then **publish the app** ("In production"). An app left in "Testing" signs you
   out after 7 days. It doesn't need verification for your own use: on the sign-in
   page, choose *Advanced → Go to (app)*.
3. Under **Credentials**, create an **OAuth client ID** of type **Desktop app** and
   download its JSON.
4. Run `vp auth youtube --client-secret ~/Downloads/client_secret_....json` and sign in
   to the channel in the browser.

Until Google audits an API project, YouTube locks its uploads to **private**, even with
`--public`. Make each video public in YouTube Studio, or request the free audit (the
"YouTube API Services - Audit and Quota Extension" form). Custom thumbnails need a
phone-verified channel; without one the upload still succeeds with a warning. The
default API quota allows only a few uploads a day.

### Instagram setup (once)

Instagram only accepts a local video file through the *Instagram API with Facebook
Login*, so the account must be a **Business or Creator** account **linked to a Facebook
Page**.

1. At [developers.facebook.com](https://developers.facebook.com/apps/), create an app
   with the Instagram use case for the API with Facebook Login. Your own account works
   with standard access; the app can stay in development mode.
2. In the [Graph API Explorer](https://developers.facebook.com/tools/explorer/), pick
   the app and generate a **User** token with `pages_show_list`,
   `pages_read_engagement`, `instagram_basic` and `instagram_content_publish` (add
   `business_management` if the Page belongs to a Business portfolio).
3. Run `vp auth instagram --app-id APP_ID`. It asks for the app secret and the token,
   swaps the token for the Page's long-lived token, and finds the linked Instagram
   account (`--page NAME` if several Pages have one). The app secret is not stored.

Instagram limits API posting to 100 posts a day. Reels must be 3 s to 15 min and
under 300 MB.

## How the edit is made

1. **Analyze** (`librosa`): tempo, beats, downbeats, per-beat energy, onset novelty,
   bar/phrase energy. Cached at `<track>/.vp/beatmap.json` (or `beatmap-bpm<N>.json` with a
   BPM hint) and re-analyzed automatically when the audio file changes.
2. **Plan** (pure Python): energy-reactive cut selection (section/drop boundaries plus
   an energy-scaled interval), hook-window scoring, and crossfade timing that keeps cuts
   on the beat.
3. **HUD** (Pillow): bottom gradient, title, artist, and handle per aspect.
4. **Render** (FFmpeg): cover-crop + Ken Burns on stills and looped/trimmed video clips,
   beat-aligned crossfades, HUD overlay,
   -14 LUFS audio, 48 kHz AAC, H.264 (yuv420p, faststart).

Full internals and decisions live in [`DESIGN.md`](DESIGN.md).

## Development

```bash
python scripts/make_fixtures.py   # generate 4 synthetic test tracks (gitignored)
pytest                            # unit + CLI + ffprobe integration tests
```

The integration tests skip if ffmpeg is missing or `fixtures/` has not been generated.
`fixtures/` and `out/` are gitignored.

## Contributing

Every change starts with an issue. See [`CONTRIBUTING.md`](CONTRIBUTING.md) for the
branch/commit/PR flow and checklist. Issue and PR templates live in `.github/`.

## Troubleshooting

- **Tempo detected half/double** — pass `--bpm` or set `overrides.bpm`; alternatively
  `overrides.tempo_multiplier: 0.5|2`.
- **No font found** — set `style.title_font` or pass `--title-font /path/to/font.ttf`.
- **Hook not applied** — `hook.mode` is `full` unless you ask for `auto`, or the track is
  shorter than the target. Check `vp inspect`.
- **Desktop app says it needs ffmpeg** — `brew install ffmpeg`, or set `VP_FFMPEG_DIR`
  to a folder that holds `ffmpeg` and `ffprobe`; then reopen the app.
- **Renders too slow** — with the default look a full 16:9 render takes about 2× the
  track length on 4 cores (#97, #108: about 17% less than the 2.4× before #108). The
  reactive layers are drawn first; the rest is the two-process ffmpeg pass. The render is CPU-bound, so
  more cores help directly. `--supersample 1` is faster but slightly softer. Use
  `--variant-jobs 2-3` to overlap the 9:16 and 1:1 renders with 16:9, or `--hook auto` for
  short ones.

## Status

v1 plus os.10.vs, the post-v1 studio, are shipped, including the `vgm` preset
(grade + watermark overlay, issue #37), studio image editing / track deletion
(#38/#39), film color grading (`saturation`/`grade`, #20), beat-reactive `color_punch`
(#21), the web studio render jobs / A-B / drag-and-drop builder (#23/#24), and autosave
(#25). The data-HUD epic (#80) made the reactive data-HUD the default look: spectrum,
readouts, schematic background, and video clips as timeline segments (#14). Full renders
got ~23% faster with identical output (#97), and every render writes a posting kit:
thumbnails plus paste-ready title, description, and hashtags (#53). `vp publish`
uploads them to YouTube, Shorts, and Instagram Reels (#119). Since then: studio clip
management (#105), faster renders (#108), clip in-points and speed ramps (#109),
section-paced cuts (#11), and a componentized studio frontend (#29). CI installs
`.[dev,ui]`, generates fixtures, and runs the full suite.

Open work is tracked in
[issues](https://github.com/austinatchley/os.10-visualizer-studio/issues).

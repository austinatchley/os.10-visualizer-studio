"""FFmpeg renderer: beat-synced Ken Burns slideshow for vertical + horizontal."""

from __future__ import annotations

import math
import shutil
import signal
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
from PIL import Image

from .artcolor import apply_art_accent
from .aspects import ASPECTS, Aspect
from .clips import playable
from .fonts import style_faces
from .hud import VgmConfig, build_hud, build_vgm_overlay, meta_line
from .plan import (
    VIDEO,
    HookWindow,
    Plan,
    big_hits,
    full_window,
    plan_timeline,
    preview_slice,
    select_hook,
    select_hooks,
)
from .reactive import (
    ReactiveCancelled,
    ReactiveClip,
    render_reactive,
    wants_reactive,
)
from .readouts import ReadoutPainter, wants_readouts
from .sampler import draw_board
from .schematic import draw_linework, seed_for
from .schematic import generate as generate_schematic
from .status import invalidate, record, render_fingerprint
from .textures import DEFAULT_TEXTURES_DIR, resolve_texture
from .track import ClipOptions, Track

HUD_FADE_IN = 0.3
HUD_FADE_DUR = 0.8
GRAIN_SEED = 2024
PREVIEW_SECONDS = 4.0
PREVIEW_SCALE = 4

# Film grades for the `grade` style key (issue #37 + #20). Applied as an `eq`/
# `colorbalance` filter in the finish chain, before vignette/grain. `analog` is
# the warm poison grade reference (crushed-green shadows, warm highlights); its
# saturation lives in the distinct `saturation` key so the two compose freely.
GRADES: dict[str, str] = {
    "sunset": "eq=contrast=1.08:saturation=1.15:gamma_r=1.04:gamma_b=0.96",
    "night": "eq=contrast=1.10:saturation=0.80:brightness=-0.03:gamma_b=1.06",
    "fog": "eq=contrast=0.90:saturation=0.40:brightness=0.02",
    "analog": (
        "colorbalance=rs=0.20:gs=-0.45:bs=0.10:"
        "rm=0.10:gm=-0.02:bm=-0.06:"
        "rh=0.12:gh=0.03:bh=-0.08:pl=1"
    ),
}


# A window that opens mid-music would click without a fade; short enough to keep the
# first hit's punch (#150). Audio only: the picture starts at full brightness.
DECLICK = 0.02


def fade_times(fade_in: float, fade_out: float, duration: float) -> tuple[float, float]:
    """Clamp the start/end fades to the clip (issue #45).

    Negative values become 0. If the two fades together are longer than the clip,
    both shrink proportionally so they meet without overlapping, which keeps the
    fade-out start time non-negative on very short clips."""
    fade_in, fade_out = max(0.0, float(fade_in)), max(0.0, float(fade_out))
    duration = max(0.0, float(duration))
    total = fade_in + fade_out
    if total > duration and total > 0:
        scale = duration / total
        fade_in, fade_out = fade_in * scale, fade_out * scale
    return fade_in, fade_out


def _fade_filters(kind: str, fade_in: float, fade_out: float, duration: float) -> list[str]:
    """`fade`/`afade` filters for the clamped fades; a zero-length fade is omitted."""
    filters = []
    if fade_in >= 0.001:
        filters.append(f"{kind}=t=in:st=0:d={fade_in:.3f}")
    if fade_out >= 0.001:
        filters.append(f"{kind}=t=out:st={duration - fade_out:.3f}:d={fade_out:.3f}")
    return filters


def _progress_percent(line: str, duration: float) -> float | None:
    """Parse one ffmpeg `-progress` line into a 0-100 percentage.

    ffmpeg emits `out_time_us=N/A` on its final update; ignore empty, N/A, and
    malformed values instead of failing the render.
    """
    if not line.startswith("out_time_us=") or duration <= 0:
        return None
    raw = line.partition("=")[2].strip()
    if raw in ("", "N/A"):
        return None
    try:
        microseconds = float(raw)
    except ValueError:
        return None
    return min(100.0, max(0.0, microseconds / 1e6 / duration * 100.0))


class RenderCancelled(RuntimeError):
    """Raised by render() when the optional cancel hook reports cancellation."""


def _cover_image(src: Path, width: int, height: int, out: Path) -> Path:
    img = Image.open(src).convert("RGB")
    scale = max(width / img.width, height / img.height)
    img = img.resize(
        (math.ceil(img.width * scale), math.ceil(img.height * scale)),
        Image.Resampling.LANCZOS,
    )
    left = (img.width - width) // 2
    top = (img.height - height) // 2
    img.crop((left, top, left + width, top + height)).save(out)
    return out


# A hit's zoom punch eases in over PUNCH_ATTACK (smoothstep, no one-frame jump),
# then relaxes exponentially at PUNCH_DECAY (1/s): settled within about a second.
PUNCH_ATTACK = 0.15
PUNCH_DECAY = 3.0
# Punches still settling when a cut lands carry into the next segment, so both
# sides of a crossfade sit at the same zoom.
PUNCH_CARRY = 1.5


def _zoom_expr(
    i: int, fps: int, frames: int, max_zoom: float, punch: float, hits: list[int] = ()
) -> str:
    """Per-segment zoompan zoom: an optional Ken Burns drift (alternating in and
    out, off by default) plus a decaying punch at each big-hit frame in `hits`."""
    rate = (max_zoom - 1.0) / max(frames - 1, 1)
    if rate <= 0:
        base = "1"
    elif i % 2 == 1:
        base = f"max({max_zoom:.5f}-{rate:.6f}*on,1)"
    else:
        base = f"min(1+{rate:.6f}*on,{max_zoom:.5f})"
    if not punch or not hits:
        return base
    a = max(1, round(PUNCH_ATTACK * fps))
    kicks = "+".join(_punch_term(f, a, fps) for f in hits)
    return f"{base}+{punch:.4f}*({kicks})"


def _punch_term(f: int, a: int, fps: int) -> str:
    """Envelope of one punch starting at segment frame `f` (may be negative for a
    hit before the cut): 0 before, smoothstep up over `a` frames, then decay."""
    t = f"(on-({f}))/{a}"
    rise = f"{t}*{t}*(3-2*{t})"
    fall = f"exp(-(on-({f + a}))/{fps}*{PUNCH_DECAY})"
    return f"if(lt(on,{f}),0,if(lt(on,{f + a}),{rise},{fall}))"


def _mean_beat_energy(beatmap: dict, start: float, end: float) -> float:
    """Mean normalized beat energy in the half-open absolute window [start, end)."""
    beats = beatmap.get("beats") or []
    energy = beatmap.get("beat_energy") or []
    values = [
        float(energy[i])
        for i, beat in enumerate(beats)
        if i < len(energy) and start <= float(beat) < end
    ]
    return sum(values) / len(values) if values else 0.5


def _energy_saturation(mean_energy: float, base: float) -> float:
    """Map a segment's mean energy in [0,1] to a saturation multiplier in
    [0.85, 1.2] (quiet sections less color, drops more), scaled by `base`."""
    multiplier = 0.85 + 0.35 * max(0.0, min(1.0, mean_energy))
    return max(0.0, min(2.0, base * multiplier))


def _color_punch(style: dict) -> float:
    """Effective cut punch: scaled by saturation, so `saturation: 0` stays true mono.

    Zero means the per-segment eq is skipped and the grade applies a static
    saturation instead; both call sites must agree on it."""
    return float(style["color_punch"]) * min(1.0, float(style["saturation"]))


def _saturation_expr(base: float, punch: float, fps: int) -> str:
    """Per-segment saturation that starts at ``base + punch`` and decays to
    ``base`` over roughly 0.3 s, mirroring the `beat_punch` zoom profile.

    Each segment is its own input stream, so `n` (the eq filter's frame counter)
    resets to 0 at the cut and the spike lands on the downbeat."""
    return f"eq=saturation='{base:.4f}+{punch:.4f}*exp(-n/{fps}*6.0)':eval=frame"


@dataclass(frozen=True)
class Variant:
    aspect: Aspect
    window: tuple[float, float]
    is_hook: bool
    path: Path
    hook: HookWindow | None = None  # the scored window behind a short-aspect variant
    hook_index: int = 1  # 1-based rank among the track's hook windows (#52)


def window_for(track: Track, beatmap: dict, aspect: Aspect) -> tuple[float, float]:
    duration = float(beatmap["duration"])
    if aspect.kind == "horizontal":
        return full_window(duration)
    return select_hook(beatmap, track.hook)


@dataclass(frozen=True)
class RenderAssets:
    """Prepared overlay PNGs for one render (see `prepare_assets`)."""

    hud: Path | None  # None: no HUD overlay (the sampler look draws its own text)
    texture: Path | None = None  # already cover-cropped to the output size
    schematic: Path | None = None  # static circuit linework, full frame (#83)
    reactive: tuple[ReactiveClip, ...] = ()  # per-frame layers, bottom first (#81, #82)
    # The HUD cut into the row bands that have any alpha, as (png, y). Overlaying
    # only those is lossless and skips the empty middle of the frame (#108).
    # Empty: overlay `hud` full-frame.
    hud_bands: tuple[tuple[Path, int], ...] = ()
    # The sampler look's static board (#136): it replaces the photo footage.
    board: Path | None = None


FOOTAGE = "footage"  # label of the footage stage's output, and of the compositor's input


@dataclass(frozen=True)
class RenderGraph:
    """Everything ffmpeg needs except encoder settings (see `build_commands`).

    The render runs as two ffmpeg processes joined by a raw rgb24 pipe (#97): the
    *footage* stage (segments, crossfades, texture, grade, schematic linework)
    and the *compositing* stage (reactive layers, HUD, fades, audio, encode).
    FFmpeg runs most of a filtergraph on one thread, so splitting it lets both
    halves use separate cores. The pipe is lossless, so the frames are identical
    to a single-process graph."""

    footage_inputs: list[str]
    footage_filter: str  # ends with [footage], rgb24
    inputs: list[str]  # compositor inputs; input 0 is the piped footage
    filter_complex: str
    maps: list[str]
    has_audio: bool

    @property
    def full_filter(self) -> str:
        """Both stages' chains in order (for inspection and order tests)."""
        return self.footage_filter + ";" + self.filter_complex


def _still_input(path: Path, fps: int, duration: float) -> list[str]:
    return ["-loop", "1", "-framerate", str(fps), "-t", f"{duration:.3f}", "-i", str(path)]


def _segment_frames(seg, fps: int) -> int:
    """Frames a segment's chain emits: its duration plus two frames of headroom
    so xfade never runs short."""
    return max(2, math.ceil(seg.duration * fps) + 2)


def _segment_input(seg, path: Path, fps: int, clip: ClipOptions | None = None) -> list[str]:
    """A still is one decoded frame (zoompan holds it); a clip is read from its
    in-point (`-ss`, #109) and looped (`-stream_loop -1`) when it runs out before
    the segment does, then cut to length by `-t` and the chain's `trim` (#14).
    `-t` counts source seconds, so a fast clip reads more of the file."""
    if seg.kind != VIDEO:
        return ["-i", str(path)]
    clip = clip or ClipOptions()
    shown = (_segment_frames(seg, fps) + 1) / fps
    seconds = max(clip.source_time(shown, seg.duration), 1.0 / fps)
    seek = ["-ss", f"{clip.start:.3f}"] if clip.start > 0 else []
    return [*seek, "-stream_loop", "-1", "-t", f"{seconds:.3f}", "-i", str(path)]


def _speed_filter(clip: ClipOptions, duration: float) -> list[str]:
    """Retime a clip's frames before `fps` resamples them (#109).

    Constant speed divides the timestamps. A ramp inverts source time
    T = s0*t + k*t^2 (k = (s1-s0)/2D) for output time t:
    t = (sqrt(s0^2 + 4kT) - s0) / 2k."""
    if clip.ramp_to is None or clip.ramp_to == clip.speed or duration <= 0:
        return [] if clip.speed == 1.0 else [f"setpts=(PTS-STARTPTS)/{clip.speed:g}"]
    s0, k = clip.speed, (clip.ramp_to - clip.speed) / (2 * duration)
    # max(0, ...): a slowing ramp can pass its peak in the frames of headroom.
    root = f"sqrt(max(0,{s0 * s0:.6f}+{4 * k:.6f}*(PTS-STARTPTS)*TB))"
    return [f"setpts='({root}-{s0:.6f})/{2 * k:.6f}/TB'"]


def plan_for(
    track: Track, beatmap: dict, window: tuple[float, float], preview: bool = False
) -> Plan:
    """The timeline to render: the full plan, or a short slice of it for previews."""
    kinds = track.media_kinds
    plan = plan_timeline(beatmap, window, kinds, track.style, track.overrides)
    if preview:
        return preview_slice(plan, kinds, PREVIEW_SECONDS)
    return plan


def output_size(aspect: Aspect, preview: bool = False) -> tuple[int, int]:
    if preview:
        return max(1, aspect.width // PREVIEW_SCALE), max(1, aspect.height // PREVIEW_SCALE)
    return aspect.width, aspect.height


TITLE_GAP = 0.035  # of the short side: space between the readout strip and the title


def title_top(style: dict, size: tuple[int, int]) -> int | None:
    """The title starts just below the readout strip (#98); None (the layout's
    default, the strip's top) when the readouts are off."""
    if not wants_readouts(style):
        return None
    return ReadoutPainter(size, style, {}).bottom + round(min(size) * TITLE_GAP)


def prepare_assets(
    track: Track,
    size: tuple[int, int],
    aspect: Aspect,
    tmp: Path,
    textures_dir: str | Path = DEFAULT_TEXTURES_DIR,
    beatmap: dict | None = None,
) -> RenderAssets:
    """Write the HUD (with VGM overlay) and texture PNGs into `tmp`, or the
    sampler look's board (which needs `beatmap`)."""
    style = track.style
    width, height = size
    if style.get("look") == "sampler":
        board = tmp / "board.png"
        draw_board(
            size,
            style,
            beatmap or {},
            track.title,
            [meta_line(track.artist, track.handle) or "", track.album or ""],
            track.images[0] if track.images else None,
            seed_for(track.id),
        ).save(board)
        return RenderAssets(None, board=board)
    font_face, meta_face = style_faces(style)
    hud_aspect = Aspect(aspect.key, width, height, aspect.label, aspect.kind)
    vgm_cfg = VgmConfig.from_style(style)
    vgm_img = build_vgm_overlay((width, height), vgm_cfg) if vgm_cfg.active else None
    hud = tmp / "hud.png"
    build_hud(
        hud,
        hud_aspect,
        track.title,
        track.artist,
        track.handle,
        font_face=font_face,
        meta_font_face=meta_face,
        text_case=str(style["text_case"]),
        tracking=float(style["tracking"]),
        line_spacing=float(style["line_spacing"]),
        show_title=bool(style["show_title"]),
        overlay=vgm_img,
        top=title_top(style, size),
    )

    texture = None
    texture_path = resolve_texture(style["texture"], textures_dir)
    if texture_path:
        texture = _cover_image(texture_path, width, height, tmp / "texture.png")
    schematic = None
    if style["schematic"] and float(style["schematic_opacity"]) > 0:
        board = generate_schematic(size, seed_for(track.id), float(style["schematic_density"]))
        schematic = tmp / "schematic.png"
        draw_linework(board, float(style["schematic_opacity"])).save(schematic)
    return RenderAssets(hud, texture, schematic, hud_bands=hud_bands(hud, tmp))


HUD_BAND_GAP = 64  # transparent runs shorter than this stay inside one band


def hud_bands(hud: Path, tmp: Path) -> tuple[tuple[Path, int], ...]:
    """Crop the HUD into full-width bands of rows that have any alpha.

    Returns (png, y) per band, top first. A fully transparent HUD yields one
    1-row band, so the graph keeps the same shape."""
    img = Image.open(hud).convert("RGBA")
    rows = np.flatnonzero(np.asarray(img.getchannel("A")).max(axis=1)).tolist()
    if not rows:
        rows = [0]
    spans: list[list[int]] = [[rows[0], rows[0] + 1]]
    for y in rows[1:]:
        if y - spans[-1][1] < HUD_BAND_GAP:
            spans[-1][1] = y + 1
        else:
            spans.append([y, y + 1])
    bands = []
    for i, (y0, y1) in enumerate(spans):
        path = tmp / f"hud_band{i}.png"
        img.crop((0, y0, img.width, y1)).save(path)
        bands.append((path, y0))
    return tuple(bands)


FILL_SCALE = 8  # the contain fill is blurred at 1/8 size: smooth and cheap
FILL_BLUR = 6.0  # gaussian sigma at that size
FILL_GAIN = 0.45  # the fill is darkened so the image itself stays the subject


def _fit_filters(fit: str, width: int, height: int, i: int) -> list[str]:
    """Fill a `width`x`height` frame with the segment's image (#115).

    `cover` crops to fill. `contain` scales the whole image inside the frame over
    a blurred, darkened, cover-cropped copy of itself. Both are one frame before
    zoompan, so punches, crossfades and the grade treat them the same. The
    returned filters join the chain with commas; `contain` carries its own
    labelled branches (`;`), named per segment so the graph stays unique."""
    if fit != "contain":
        return [
            f"scale={width}:{height}:force_original_aspect_ratio=increase",
            f"crop={width}:{height}",
        ]
    small_w, small_h = max(2, width // FILL_SCALE), max(2, height // FILL_SCALE)
    fill, image = f"fill{i}", f"img{i}"
    return [
        f"split[{fill}][{image}];"
        f"[{fill}]scale={small_w}:{small_h}:force_original_aspect_ratio=increase,"
        f"crop={small_w}:{small_h},gblur=sigma={FILL_BLUR:g},"
        f"colorchannelmixer=rr={FILL_GAIN}:gg={FILL_GAIN}:bb={FILL_GAIN},"
        f"scale={width}:{height}[{fill}b];"
        f"[{image}]scale={width}:{height}:force_original_aspect_ratio=decrease[{image}f];"
        f"[{fill}b][{image}f]overlay=(W-w)/2:(H-h)/2",
    ]


def _segment_chain(
    seg,
    i: int,
    style: dict,
    size: tuple[int, int],
    beatmap: dict,
    window_start: float,
    clip: ClipOptions | None = None,
) -> str:
    width, height = size
    fps = int(style["fps"])
    supersample = int(style["supersample"])
    color_punch = _color_punch(style)
    frames = _segment_frames(seg, fps)
    abs_start = window_start + seg.offset
    hits = [
        round((t - abs_start) * fps)
        for t in big_hits(beatmap, abs_start - PUNCH_CARRY, abs_start + seg.duration)
    ]
    zexpr = _zoom_expr(i, fps, frames, 1.0 + float(style["zoom"]), float(style["beat_punch"]), hits)
    video = seg.kind == VIDEO
    # A still whose zoom never changes (no drift, no punch: most segments with the
    # default style) renders one zoompan frame and loops it, instead of resampling
    # the supersampled image again for every frame. Same pixels, far less work (#97).
    static = not video and zexpr == "1"
    # A clip is conformed to the output frame rate first, then zoompan maps each
    # input frame to one output frame (d=1), so `on` still counts segment frames
    # and the drift/punch math is the same as for a still.
    chain = [*_speed_filter(clip or ClipOptions(), seg.duration), f"fps={fps}"] if video else []
    chain += _fit_filters(style["fit"], width * supersample, height * supersample, i)
    chain += [
        "setsar=1",
        f"zoompan=z='{zexpr}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
        f"d={1 if video or static else frames}:s={width}x{height}:fps={fps}",
    ]
    if static:
        chain.append(f"loop=loop={frames - 1}:size=1")
    if video:
        chain.append(f"trim=end_frame={frames}")
    if color_punch > 0:
        # Baseline follows the segment's energy; the punch decays from the cut.
        # `n` is this segment's own frame counter.
        base = _energy_saturation(
            _mean_beat_energy(beatmap, abs_start, abs_start + seg.duration),
            float(style["saturation"]),
        )
        chain.append(_saturation_expr(base, color_punch, fps))
    chain += ["settb=AVTB", "setpts=PTS-STARTPTS"]
    return f"[{i}:v]" + ",".join(chain) + f"[v{i}]"


def _grade_filters(style: dict) -> list[str]:
    """Grade, saturation, vignette, grain, contrast: the footage-only finish.

    Runs on the base footage before any overlay, so the HUD, watermark and
    reactive layers stay crisp on top of the grade (issue #86)."""
    finish: list[str] = []
    grade = GRADES.get(style["grade"])
    if grade:
        finish.append(grade)
    saturation = float(style["saturation"])
    if _color_punch(style) <= 0 and saturation != 1.0:
        # When color_punch is active the per-segment eq already carries the base
        # saturation, so only apply a static one when it is off. 0.0 must give a
        # true monochrome phase: eq=saturation=0 yields R=G=B per frame.
        finish.append(f"eq=saturation={saturation:.3f}")
    dim = float(style["dim"])
    if dim > 0:
        # Scale toward black (not a brightness offset): blacks stay black and
        # bright skies drop the most, so overlays read on any image (#88).
        gain = 1.0 - dim
        finish.append(f"colorchannelmixer=rr={gain:.3f}:gg={gain:.3f}:bb={gain:.3f}")
    vignette = float(style["vignette"])
    if vignette > 0:
        # dither=0: the ±1-level dither cost more than the rest of the vignette
        # and is invisible under the grain and the encode (#108).
        finish.append(f"vignette=angle=(PI/5)*(1+{vignette:.3f}*1.6):dither=0")
    grain = float(style["grain"])
    if grain > 0:
        # Luma-only grain: noise on the Y plane, so it never adds chroma speckle
        # (and `saturation: 0` stays true mono).
        finish.append(
            f"format=yuv444p,noise=c0s={int(grain * 25)}:c0f=t+u:c0_seed={GRAIN_SEED},format=rgb24"
        )
    contrast = float(style["contrast"])
    if contrast != 1.0:
        finish.append(f"eq=contrast={contrast:.3f}")
    return finish


def _photo_footage(
    track: Track, plan: Plan, beatmap: dict, size: tuple[int, int], assets: RenderAssets
) -> tuple[list[str], str]:
    """The photo look's footage stage: (inputs, filter ending in [footage])."""
    style = track.style
    fps = int(style["fps"])
    window_start = plan.window[0]
    duration = plan.duration
    segments = plan.segments

    # Footage stage inputs: one image or video clip per segment, then the texture
    # and the schematic linework stills. Compositor inputs: the piped footage (0),
    # audio, HUD, reactive clips. Every input adds exactly one "-i", so indices
    # follow an explicit counter per stage.
    footage_inputs: list[str] = []
    media = track.media
    clips = [track.clip_options.get(media[seg.media_index]) for seg in segments]
    for seg, clip in zip(segments, clips, strict=True):
        footage_inputs += _segment_input(seg, media[seg.media_index], fps, clip)
    index = len(segments)
    tex_idx = None
    if assets.texture:
        tex_idx, index = index, index + 1
        footage_inputs += _still_input(assets.texture, fps, duration)
    sch_idx = None
    if assets.schematic:
        sch_idx, index = index, index + 1
        footage_inputs += _still_input(assets.schematic, fps, duration)

    # --- Footage stage: segments, crossfades, texture, grade, linework. ---
    parts = [
        _segment_chain(seg, i, style, size, beatmap, window_start, clips[i])
        for i, seg in enumerate(segments)
    ]
    prev = "v0"
    for i in range(1, len(segments)):
        parts.append(
            f"[{prev}][v{i}]xfade=transition=fade:duration={plan.xfade:.3f}:"
            f"offset={segments[i].offset:.3f}[x{i}]"
        )
        prev = f"x{i}"

    if tex_idx is not None:
        parts.append(f"[{tex_idx}:v]format=rgb24,settb=AVTB,setpts=PTS-STARTPTS[tex]")
        parts.append(f"[{prev}]format=rgb24[base]")
        parts.append(f"[tex][base]blend=all_mode={style['texture_blend']}[comp]")
        prev = "comp"

    grade = _grade_filters(style)
    if grade:
        parts.append(f"[{prev}]format=rgb24," + ",".join(grade) + "[graded]")
        prev = "graded"

    if sch_idx is not None:
        parts.append(
            f"[{sch_idx}:v]format=rgba,"
            f"fade=t=in:st={HUD_FADE_IN}:d={HUD_FADE_DUR}:alpha=1,"
            f"settb=AVTB,setpts=PTS-STARTPTS[sch]"
        )
        parts.append(f"[{prev}][sch]overlay=0:0:format=auto[vs]")
        prev = "vs"
    parts.append(f"[{prev}]format=rgb24[{FOOTAGE}]")
    footage_filter = ";".join(parts)
    return footage_inputs, footage_filter


def build_graph(
    track: Track,
    plan: Plan,
    beatmap: dict,
    size: tuple[int, int],
    assets: RenderAssets,
    preview: bool = False,
) -> RenderGraph:
    """Pure: inputs + filtergraph for a plan. No file I/O and no subprocesses, so
    the graph can be snapshot-tested without ffmpeg (issue #47)."""
    style = track.style
    fps = int(style["fps"])
    window_start, window_end = plan.window
    duration = plan.duration

    width, height = size

    # Footage stage: the photo look's segments, or the sampler look's still board.
    if assets.board is not None:
        footage_inputs = _still_input(assets.board, fps, duration)
        footage_filter = f"[0:v]format=rgb24[{FOOTAGE}]"
    else:
        footage_inputs, footage_filter = _photo_footage(track, plan, beatmap, size, assets)

    # Compositor inputs: the piped footage (0), audio, HUD, reactive clips. Every
    # input adds exactly one "-i", so indices follow an explicit counter.
    inputs = ["-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{width}x{height}"]
    inputs += ["-r", str(fps), "-i", "pipe:0"]
    index = 1
    audio_idx = None
    if not preview:
        audio_idx, index = index, index + 1
        inputs += ["-i", str(track.audio)]
    hud_layers = assets.hud_bands or (((assets.hud, 0),) if assets.hud else ())
    hud_idx: list[int] = []
    for path, _y in hud_layers:
        hud_idx.append(index)
        index += 1
        inputs += _still_input(path, fps, duration)
    re_idx: list[int] = []
    for clip in assets.reactive:
        re_idx.append(index)
        index += 1
        inputs += ["-i", str(clip.path)]

    # --- Compositing stage: reactive layers, HUD, fades, audio. ---
    # The pipe carries frames, not timestamps; restore the timebase the footage
    # chain had so the overlays sync exactly as in a single graph.
    # Overlays blend in planar RGB (gbrp/gbrap): cheaper than packed rgb24/rgba
    # and within rounding of it (#108).
    parts = [f"[0:v]format=gbrp,settb=AVTB,setpts=PTS-STARTPTS[{FOOTAGE}]"]
    prev = FOOTAGE
    for n, (idx, clip) in enumerate(zip(re_idx, assets.reactive, strict=True)):
        # Reduced-res layers upscale bilinearly: soft glows, not edges (#108).
        scale = (
            f"scale={clip.scale_to[0]}:{clip.scale_to[1]}:flags=bilinear," if clip.scale_to else ""
        )
        parts.append(
            f"[{idx}:v]format=gbrap,{scale}"
            f"fade=t=in:st={HUD_FADE_IN}:d={HUD_FADE_DUR}:alpha=1,"
            f"settb=AVTB,setpts=PTS-STARTPTS[re{n}]"
        )
        parts.append(f"[{prev}][re{n}]overlay={clip.x}:{clip.y}:format=gbrp[vr{n}]")
        prev = f"vr{n}"

    for n, (idx, (_path, y)) in enumerate(zip(hud_idx, hud_layers, strict=True)):
        parts.append(
            f"[{idx}:v]format=gbrap,"
            f"fade=t=in:st={HUD_FADE_IN}:d={HUD_FADE_DUR}:alpha=1,"
            f"settb=AVTB,setpts=PTS-STARTPTS[hud{n}]"
        )
        parts.append(f"[{prev}][hud{n}]overlay=0:{y}:format=gbrp[vg{n}]")
        prev = f"vg{n}"

    fades = fade_times(style["fade_in"], style["fade_out"], duration)
    # Fades cover the whole frame (overlays included); then the output range.
    finish = [] if preview else _fade_filters("fade", *fades, duration)
    finish.append("scale=out_range=tv,format=yuv420p")
    parts.append(f"[{prev}]format=rgb24," + ",".join(finish) + "[vout]")

    maps = ["-map", "[vout]"]
    if audio_idx is not None:
        audio_in = max(style["fade_in"], DECLICK) if window_start > 0 else style["fade_in"]
        audio_fades = fade_times(audio_in, style["fade_out"], duration)
        audio_chain = [
            f"atrim={window_start:.3f}:{window_end:.3f}",
            "asetpts=PTS-STARTPTS",
            "loudnorm=I=-14:TP=-1.5:LRA=11",
            "aresample=48000",
            "aformat=channel_layouts=stereo",
            *_fade_filters("afade", *audio_fades, duration),
        ]
        parts.append(f"[{audio_idx}:a]" + ",".join(audio_chain) + "[aout]")
        maps += ["-map", "[aout]"]

    return RenderGraph(
        footage_inputs, footage_filter, inputs, ";".join(parts), maps, audio_idx is not None
    )


FFMPEG = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]


def build_commands(
    graph: RenderGraph, fps: int, duration: float, out_path: Path, preview: bool = False
) -> list[list[str]]:
    """Pure: the two ffmpeg argument lists for a graph, footage stage first. Run
    them with `run_ffmpeg`, which pipes the first one's stdout into the second."""
    footage = [
        *FFMPEG,
        *graph.footage_inputs,
        "-filter_complex",
        graph.footage_filter,
        "-map",
        f"[{FOOTAGE}]",
        "-t",
        f"{duration:.3f}",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "pipe:1",
    ]
    enc = [
        "-c:v",
        "libx264",
        "-preset",
        # faster, not medium: ~14% less CPU for an invisible change at CRF 18 (#108).
        "veryfast" if preview else "faster",
        "-crf",
        "23" if preview else "18",
    ]
    audio_enc = ["-c:a", "aac", "-b:a", "192k"] if graph.has_audio else []
    composite = [
        *FFMPEG,
        *graph.inputs,
        "-filter_complex",
        graph.filter_complex,
        *graph.maps,
        *enc,
        "-pix_fmt",
        "yuv420p",
        "-r",
        str(fps),
        *audio_enc,
        "-movflags",
        "+faststart",
        "-t",
        f"{duration:.3f}",
        str(out_path),
    ]
    return [footage, composite]


def run_ffmpeg(
    cmds: list[list[str]],
    duration: float,
    progress: Callable[[float, str], None] | None = None,
    cancel: Callable[[], bool] | None = None,
) -> None:
    """Run the footage → compositing ffmpeg pipeline from `build_commands`,
    streaming the compositor's progress and honoring cancellation.

    Raises `RenderCancelled` when `cancel()` turns true, and `RuntimeError` with
    the stderr tail of whichever stage failed."""
    if cancel is not None and cancel():
        raise RenderCancelled("render cancelled")
    if progress is not None:
        progress(0.0, "rendering")
    results = _pipeline(cmds, duration, progress, cancel)
    failed = [(i, code, err) for i, (code, err) in enumerate(results) if code != 0]
    # A stage that died only because the next one closed the pipe is a symptom,
    # not a cause: harmless when the compositor succeeded, and otherwise the
    # compositor's own error explains it. Report the first real failure.
    real = [f for f in failed if not _broken_pipe(f[1], f[2])]
    if real or results[-1][0] != 0:
        index, code, err = real[0] if real else failed[-1]
        tail = "\n".join(err.strip().splitlines()[-40:])
        stage = "footage" if index < len(cmds) - 1 else "compositing"
        raise RuntimeError(f"ffmpeg failed in the {stage} stage (exit {code}):\n{tail}")
    if progress is not None:
        progress(100.0, "done")


def _broken_pipe(code: int, err: str) -> bool:
    # Windows has no SIGPIPE; there the writer only reports it in stderr.
    sigpipe = getattr(signal, "SIGPIPE", None)
    return (sigpipe is not None and code == -sigpipe) or "Broken pipe" in err


def _pipeline(cmds, duration, progress, cancel) -> list[tuple[int, str]]:
    """Start every stage with stdout → next stage's stdin; read progress from the
    last. Returns (exit code, stderr) per stage. Stderr goes to temp files so a
    chatty stage can never block on a full pipe."""
    errs = [tempfile.TemporaryFile() for _ in cmds]
    procs: list[subprocess.Popen] = []
    try:
        upstream = None
        for i, cmd in enumerate(cmds):
            last = i == len(cmds) - 1
            proc = subprocess.Popen(
                [*cmd, "-nostats", "-progress", "pipe:1"] if last else cmd,
                stdin=upstream if upstream is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=errs[i],
            )
            if upstream is not None:
                upstream.close()  # only the next stage holds the read end
            upstream = proc.stdout
            procs.append(proc)
        final = procs[-1]
        assert final.stdout is not None
        for raw in final.stdout:
            if cancel is not None and cancel():
                _stop(procs)
                raise RenderCancelled("render cancelled")
            line = raw.decode(errors="replace")
            pct = _progress_percent(line, duration)
            if pct is not None:
                if progress is not None:
                    progress(pct, "rendering")
            elif line.strip() == "progress=end" and progress is not None:
                progress(100.0, "done")
        codes = [proc.wait() for proc in procs]
    except BaseException:
        _stop(procs)
        raise
    finally:
        out = []
        for f in errs:
            f.seek(0)
            out.append(f.read().decode(errors="replace"))
            f.close()
    return list(zip(codes, out, strict=True))


def _stop(procs: list[subprocess.Popen]) -> None:
    for proc in procs:
        if proc.poll() is None:
            proc.terminate()
    for proc in procs:
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def render(
    track: Track,
    aspect: Aspect,
    beatmap: dict,
    out_path: Path,
    window: tuple[float, float] | None = None,
    preview: bool = False,
    progress: Callable[[float, str], None] | None = None,
    cancel: Callable[[], bool] | None = None,
    textures_dir: str | Path = DEFAULT_TEXTURES_DIR,
) -> Path:
    """Render an mp4 variant. `preview=True` renders a short, quarter-resolution,
    audio-less clip (no audio stream) for fast UI iteration.

    `progress`, when given, is called with ``(percent 0-100, stage)`` as encoding
    progresses; `cancel`, when given, is polled and raises `RenderCancelled` early.
    Both are optional and change nothing when omitted."""
    track = apply_art_accent(track)  # #148: before the fingerprint, which then covers it
    if window is None:
        window = window_for(track, beatmap, aspect)
    fingerprint = render_fingerprint(
        track, aspect, beatmap, window, preview=preview, textures_dir=textures_dir
    )
    track = playable(track)  # undecodable clips drop out; stills take their place
    plan = plan_for(track, beatmap, window, preview)
    size = output_size(aspect, preview)

    tmp = Path(tempfile.mkdtemp(prefix="vp-"))
    try:
        assets = prepare_assets(track, size, aspect, tmp, textures_dir, beatmap)
        encode_progress = progress
        if wants_reactive(track.style):
            # Two passes: draw the reactive layers (first 40% of progress), then
            # the main encode (the rest).
            def overlay_progress(pct: float) -> None:
                if progress is not None:
                    progress(0.4 * pct, "drawing")

            overlay_progress(0.0)  # report the start before the first chunk lands
            try:
                clips = render_reactive(
                    track.audio,
                    plan.window,
                    size,
                    track.style,
                    tmp / "reactive",
                    beatmap,
                    overlay_progress,
                    cancel,
                    seed=seed_for(track.id),
                    title=track.title,
                )
            except ReactiveCancelled:
                raise RenderCancelled("render cancelled") from None
            assets = replace(assets, reactive=tuple(clips))
            if progress is not None:
                encode_progress = lambda pct, stage: progress(40.0 + 0.6 * pct, stage)  # noqa: E731
        graph = build_graph(track, plan, beatmap, size, assets, preview)
        cmds = build_commands(graph, int(track.style["fps"]), plan.duration, out_path, preview)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        invalidate(out_path)
        run_ffmpeg(cmds, plan.duration, encode_progress, cancel)
        record(out_path, fingerprint)
        return out_path
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def plan_variants(track: Track, beatmap: dict, out_dir: Path, aspects: list[str]) -> list[Variant]:
    """One variant per aspect, except that 9:16 and 1:1 get one per hook window
    when `hook.count` > 1 (`_hook1`, `_hook2`, ...). A single hook keeps the
    plain `_hook` name; a window spanning the whole track drops the suffix."""
    duration = float(beatmap["duration"])
    hooks: list[HookWindow] | None = None
    variants: list[Variant] = []
    for key in aspects:
        aspect = ASPECTS[key]
        if aspect.kind == "horizontal":
            windows = [HookWindow(*full_window(duration))]
        else:
            if hooks is None:
                hooks = select_hooks(beatmap, track.hook)
            windows = hooks
        numbered = len(windows) > 1
        for index, hook in enumerate(windows, start=1):
            window = hook.window
            is_hook = abs(window[0]) > 1e-6 or abs(window[1] - duration) > 1e-6
            label = aspect.label
            if is_hook:
                label += f"_hook{index}" if numbered else "_hook"
            variants.append(
                Variant(
                    aspect=aspect,
                    window=window,
                    is_hook=is_hook,
                    path=out_dir / f"{track.id}_{label}.mp4",
                    hook=None if aspect.kind == "horizontal" else hook,
                    hook_index=index,
                )
            )
    return variants


def render_aspects(track: Track, beatmap: dict, out_dir: Path, aspects: list[str]) -> list[Path]:
    outputs = []
    for variant in plan_variants(track, beatmap, out_dir, aspects):
        render(track, variant.aspect, beatmap, variant.path, window=variant.window)
        outputs.append(variant.path)
    return outputs

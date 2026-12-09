"""The sampler look (#136): a hardware-style board where the data is the picture.

`style["look"] == "sampler"` swaps the photo footage for a static *board* drawn
once per render (`draw_board`: panel modules, PCB traces, unlit LED segments,
the art and now-playing modules) and the photo look's reactive layers for the sampler's
own (`build_layers`): lit readouts, the pitch table, the event log, the spectrum
screen, pads and knobs, and the waveform scrubber.

Board and layers share one `SamplerLayout`, so every lit element lands exactly
on its unlit twin. Layers are transparent except where something is lit, and
drawing is a pure function of the frame index (caches only memoize).
"""

from __future__ import annotations

import bisect
import math
import random
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps

from .config import parse_color
from .fonts import FONT_DIR, FONT_FACES, FontFace, load_font
from .music import NOTE_NAMES
from .readouts import beat_state
from .schematic import draw_linework, generate
from .spectrum import (
    BANDS,
    NotePeaks,
    SpectrumFrames,
    _coef,
    _frame_power,
    ballistics,
    band_levels,
)

SEGMENT_FONT = FontFace("segment", "DSEG7 Classic Bold", FONT_DIR / "DSEG7Classic-Bold.ttf")
LABEL_FONT = FONT_FACES["silkscreen"]
TEXT_FONT = FONT_FACES["pixelify"]

BG = (14, 14, 13)
PANEL = (24, 24, 22)
PANEL_EDGE = (46, 46, 42)
SCREW = (50, 50, 46)
SILK = (222, 216, 202)  # silkscreen off-white
DIM = (92, 90, 84)
TRACE = (74, 76, 68)
DESIGNATOR = (54, 56, 50)
CELL_OFF = (38, 38, 35)
SCREEN = (7, 7, 7)
GRID = (24, 24, 22)
WHITE = (238, 236, 228)
PAD_OFF = (31, 31, 29)
PAD_EDGE = (62, 62, 58)

# Module rectangles as fractions of the frame (x0, y0, x1, y1), per orientation.
# A module left out of a layout is not drawn at that aspect. The top is the
# player (#140): the art, then what's playing and where in the track, like a
# sampler's screen. The bottom is hardware dressing and easter eggs.
PORTRAIT = {
    "header": (0.06, 0.026, 0.94, 0.13),
    "art": (0.06, 0.146, 0.512, 0.40),
    "now": (0.54, 0.146, 0.94, 0.40),
    "spectrum": (0.06, 0.415, 0.94, 0.645),
    "ctrl": (0.06, 0.66, 0.62, 0.75),
    "log": (0.64, 0.66, 0.94, 0.75),
    "pitch": (0.06, 0.765, 0.5, 0.974),
    "pads": (0.528, 0.765, 0.94, 0.974),
}
SQUARE = {
    "header": (0.05, 0.04, 0.95, 0.17),
    "art": (0.05, 0.19, 0.33, 0.47),
    "now": (0.35, 0.19, 0.95, 0.47),
    "spectrum": (0.05, 0.49, 0.64, 0.96),
    "pitch": (0.66, 0.49, 0.95, 0.74),
    "pads": (0.66, 0.76, 0.95, 0.96),
}
LANDSCAPE = {
    "header": (0.03, 0.04, 0.97, 0.20),
    "art": (0.03, 0.22, 0.27, 0.647),
    "now": (0.03, 0.665, 0.27, 0.96),
    "spectrum": (0.29, 0.22, 0.71, 0.80),
    "ctrl": (0.29, 0.82, 0.71, 0.96),
    "pitch": (0.73, 0.22, 0.97, 0.52),
    "pads": (0.73, 0.54, 0.97, 0.80),
    "log": (0.73, 0.82, 0.97, 0.96),
}
LABELS = {
    "now": "NOW PLAYING",
    "pitch": "PITCH",
    "log": "EVENT LOG",
    "spectrum": "SPECTRUM",
    "pads": "PADS",
    "ctrl": "CTRL",
}
BRAND = "OS.10.VS  //  SAMPLER"

PITCH_HOT = 0.85  # a pitch row at this share of the loudest lights in the accent
CHROMA_FFT = 8192
CHROMA_MIN_HZ, CHROMA_MAX_HZ = 55.0, 2000.0
CHROMA_RANGE_DB = 30.0  # chroma loudness scale below the window's loud ceiling
PADS = 16
LOG_EVERY_BARS = 8  # the log notes every 8th bar
SS = 2  # spectrum screen supersampling
# Knobs move like hand-turned controls (#140): they ease toward their band level
# far slower than the analyzer's 20 ms / 120 ms, so a single hit barely nudges them.
KNOB_ATTACK_S = 0.35
KNOB_RELEASE_S = 0.9


@dataclass(frozen=True)
class Box:
    """A rectangle in pixels; `width`/`height` let a layer use it as its clip box."""

    x: int
    y: int
    w: int
    h: int

    @property
    def x1(self) -> int:
        return self.x + self.w

    @property
    def y1(self) -> int:
        return self.y + self.h

    @property
    def width(self) -> int:
        return self.w

    @property
    def height(self) -> int:
        return self.h

    @property
    def rect(self) -> tuple[int, int, int, int]:
        return (self.x, self.y, self.x1 - 1, self.y1 - 1)

    def inset(self, left: int, top: int, right: int, bottom: int) -> Box:
        return Box(self.x + left, self.y + top, self.w - left - right, self.h - top - bottom)

    def local(self, inner: Box) -> Box:
        """`inner` relative to this box's top-left."""
        return Box(inner.x - self.x, inner.y - self.y, inner.w, inner.h)

    def split(self, weights: Iterable[float], gap: int) -> list[Box]:
        """Columns across this box, sized by weight."""
        weights = list(weights)
        free = self.w - gap * (len(weights) - 1)
        out, x = [], float(self.x)
        for wt in weights:
            w = free * wt / sum(weights)
            out.append(Box(round(x), self.y, round(x + w) - round(x), self.h))
            x += w + gap
        return out


@dataclass(frozen=True)
class SamplerLayout:
    size: tuple[int, int]
    modules: dict[str, Box]

    @property
    def unit(self) -> int:
        return min(self.size)

    @property
    def pad(self) -> int:
        return max(3, round(self.unit * 0.022))

    @property
    def label_size(self) -> int:
        return max(5, round(self.unit * 0.016))

    def content(self, name: str) -> Box:
        """A module's inside: below its silkscreen label, inside its padding."""
        p = self.pad
        return self.modules[name].inset(p, p + round(self.label_size * 1.8), p, p)


def sampler_layout(size: tuple[int, int]) -> SamplerLayout:
    width, height = size
    if height > width * 1.2:
        table = PORTRAIT
    elif width > height * 1.2:
        table = LANDSCAPE
    else:
        table = SQUARE
    modules = {}
    for name, (x0, y0, x1, y1) in table.items():
        left, top = round(x0 * width), round(y0 * height)
        modules[name] = Box(left, top, round(x1 * width) - left, round(y1 * height) - top)
    return SamplerLayout(size, modules)


# --- shared geometry ---------------------------------------------------------------


def _text_fit(face: FontFace, text: str, max_w: float, max_h: float) -> int:
    """Largest size at which `text` fits the box (by ink bounds)."""
    ref = 100
    left, top, right, bottom = load_font(face, ref).getbbox(text)
    scale = min(max_w / max(1, right - left), max_h / max(1, bottom - top))
    return max(4, int(ref * scale))


@dataclass(frozen=True)
class Readout:
    label: str
    ghost: str
    label_xy: tuple[int, int]
    origin: tuple[int, int]  # left-baseline of the digits
    size: int


def header_parts(layout: SamplerLayout) -> tuple[list[Readout], list[tuple[int, int, int]]]:
    """The three seven-segment readouts and the beat lamps as (cx, cy, r)."""
    c = layout.content("header")
    cols = c.split([1, 1, 1, 0.7], gap=layout.pad)
    label_h = round(layout.label_size * 1.7)
    names = [("BPM", "888.8"), ("BAR.BEAT", "888.8"), ("TIME", "88:88")]
    size = min(
        _text_fit(SEGMENT_FONT, ghost, col.w * 0.92, (c.h - label_h) * 0.9)
        for col, (_, ghost) in zip(cols, names, strict=False)
    )
    readouts = []
    for col, (label, ghost) in zip(cols, names, strict=False):
        base = c.y1 - max(1, round((c.h - label_h) * 0.05))
        readouts.append(Readout(label, ghost, (col.x, c.y), (col.x, base), size))
    lamp_col = cols[3]
    r = max(2, min(round(lamp_col.w / 11), round((c.h - label_h) * 0.22)))
    cy = c.y + label_h + (c.h - label_h) // 2
    lamps = [(lamp_col.x + r + i * round(r * 2.8), cy, r) for i in range(4)]
    return readouts, lamps


@dataclass(frozen=True)
class PitchGrid:
    rows: list[int]  # baseline-ish top of each row
    row_h: int
    label_x: int
    cell_x0: int
    cell: int
    step: int
    cols: int
    label_size: int


def pitch_grid(layout: SamplerLayout) -> PitchGrid:
    c = layout.content("pitch")
    row_h = c.h / 12
    cell = max(2, round(row_h * 0.58))
    step = max(cell + 1, round(row_h * 0.8))
    label_w = round(layout.label_size * 2.8)
    cols = max(4, (c.w - label_w + step - cell) // step)
    rows = [round(c.y + i * row_h + (row_h - cell) / 2) for i in range(12)]
    label = max(4, min(layout.label_size, round(row_h * 0.72)))  # short rows: smaller notes
    return PitchGrid(rows, round(row_h), c.x, c.x + label_w, cell, step, cols, label)


def spectrum_plot(layout: SamplerLayout) -> tuple[Box, Box]:
    """(screen, plot): the dark screen and the curve's area inside it."""
    screen = layout.content("spectrum")
    side = round(screen.w * 0.03)
    top = round(screen.h * 0.22)
    axis = round(layout.label_size * 2.6)
    return screen, screen.inset(side, top, side, axis)


def pad_boxes(layout: SamplerLayout) -> list[Box]:
    """Pad 1 is bottom-left (lowest band), pad 16 top-right."""
    c = layout.content("pads")
    gap = max(2, round(min(c.w, c.h) * 0.04))
    pw, ph = (c.w - 3 * gap) / 4, (c.h - 3 * gap) / 4
    out = []
    for k in range(PADS):
        row, col = divmod(k, 4)
        x, y = c.x + col * (pw + gap), c.y + (3 - row) * (ph + gap)
        out.append(Box(round(x), round(y), round(pw), round(ph)))
    return out


def knob_spots(layout: SamplerLayout) -> list[tuple[int, int, int, tuple[int, int], str]]:
    """(cx, cy, r, label xy, label anchor) per band knob. A wide strip puts the
    knobs in one row with each label beside its knob; otherwise two per row,
    labels below."""
    c = layout.content("ctrl")
    out = []
    if c.w > c.h * 2.2:
        cw = c.w / len(BANDS)
        r = max(3, round(min(c.h * 0.44, cw * 0.24)))
        cy = c.y + c.h // 2
        for i in range(len(BANDS)):
            cx = round(c.x + cw * i + r + cw * 0.08)
            out.append((cx, cy, r, (cx + r + round(r * 0.55), cy), "lm"))
        return out
    label_h = round(layout.label_size * 1.8)
    cw, ch = c.w / 2, c.h / 2
    r = max(3, round(min(cw, ch - label_h) * 0.36))
    for i in range(len(BANDS)):
        row, col = divmod(i, 2)
        cx = round(c.x + cw * (col + 0.5))
        cy = round(c.y + ch * row + (ch - label_h) / 2)
        out.append((cx, cy, r, (cx, cy + r + round(label_h * 0.35)), "mt"))
    return out


@dataclass(frozen=True)
class NowParts:
    """The now-playing module: a text area (title, artist, album) over the
    scrubber and the time. Text-independent, so the board and the layer agree."""

    text: Box
    scrub: Box
    bars: list[Box]
    time: Readout
    total_xy: tuple[int, int]


def now_parts(layout: SamplerLayout) -> NowParts:
    c = layout.content("now")
    ls = layout.label_size
    digit_size = _text_fit(SEGMENT_FONT, "88:88", c.w * 0.42, c.h * 0.13)
    base = c.y1 - max(1, round(c.h * 0.01))
    digit_w = round(load_font(SEGMENT_FONT, digit_size).getlength("88:88"))
    time = Readout("", "88:88", (0, 0), (c.x, base), digit_size)
    total_xy = (c.x + digit_w + round(ls * 0.8), base - round(ls * 1.1))
    scrub_h = max(4, round(c.h * 0.3))
    scrub_y = base - round(digit_size * 1.05) - round(layout.pad * 0.8) - scrub_h
    scrub = Box(c.x, scrub_y, c.w, scrub_h)
    text = Box(c.x, c.y, c.w, max(1, scrub_y - layout.pad - c.y))
    pitch = max(3, round(layout.unit * 0.0075))
    n = max(8, scrub.w // pitch)
    bar_w = scrub.w / n
    bars = [
        Box(round(scrub.x + i * bar_w), scrub.y, max(1, round(bar_w * 0.6)), scrub.h)
        for i in range(n)
    ]
    return NowParts(text, scrub, bars, time, total_xy)


def scrub_levels(beatmap: dict, n: int) -> np.ndarray:
    """One loudness value per scrubber bar, from the beatmap's beat energy."""
    beats = np.asarray(beatmap.get("beats") or [], float)
    energy = np.asarray(beatmap.get("beat_energy") or [], float)
    duration = float(beatmap.get("duration") or 0.0)
    if duration <= 0 or len(beats) == 0 or len(energy) != len(beats):
        return np.full(n, 0.5)
    mids = (np.arange(n) + 0.5) / n * duration
    out = np.interp(mids, beats, energy)
    for i in range(n):
        lo, hi = i / n * duration, (i + 1) / n * duration
        inside = energy[(beats >= lo) & (beats < hi)]
        if len(inside):
            out[i] = inside.max()
    return out / max(out.max(), 1e-6)


def clock(seconds: float) -> str:
    minutes, secs = divmod(max(0, int(seconds)), 60)
    return f"{minutes % 100:02d}:{secs:02d}"


def _blend(a: tuple[int, ...], b: tuple[int, ...], t: float) -> tuple[int, int, int]:
    t = min(1.0, max(0.0, t))
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))  # type: ignore[return-value]


def led_dim(accent: tuple[int, int, int]) -> tuple[int, int, int]:
    """Unlit segments: the accent at a glimmer over the panel."""
    return _blend(PANEL, accent, 0.09)


class _Fonts:
    """Lazy font cache; dropped when pickled for the worker pool."""

    def __init__(self) -> None:
        self._cache: dict = {}

    def get(self, face: FontFace, size: int):
        key = (face.key, size)
        if key not in self._cache:
            self._cache[key] = load_font(face, size)
        return self._cache[key]

    def __getstate__(self) -> dict:
        return {}

    def __setstate__(self, _state: dict) -> None:
        self._cache = {}


class SegmentInk:
    """Lit seven-segment text with an LED glow, memoized per string."""

    def __init__(self, size: int, rgb: tuple[int, int, int]):
        self.size = size
        self.rgb = rgb
        self.fonts = _Fonts()
        self._cache: dict[str, tuple[Image.Image, int, int]] = {}

    def __getstate__(self) -> dict:
        return {"size": self.size, "rgb": self.rgb, "fonts": self.fonts, "_cache": {}}

    def sprite(self, text: str) -> tuple[Image.Image, int, int]:
        """(RGBA sprite, dx, dy) to paste at origin + (dx, dy)."""
        if text not in self._cache:
            font = self.fonts.get(SEGMENT_FONT, self.size)
            g = max(2, self.size // 7)
            left, top, right, bottom = ImageDraw.Draw(Image.new("L", (1, 1))).textbbox(
                (0, 0), text, font=font, anchor="ls"
            )
            mask = Image.new("L", (right - left + 2 * g, bottom - top + 2 * g), 0)
            ImageDraw.Draw(mask).text((g - left, g - top), text, font=font, fill=255, anchor="ls")
            glow = mask.filter(ImageFilter.GaussianBlur(g / 2)).point(lambda v: int(v * 0.7))
            alpha = Image.fromarray(np.maximum(np.asarray(mask), np.asarray(glow)))
            sprite = Image.new("RGBA", mask.size, (*self.rgb, 0))
            sprite.putalpha(alpha)
            self._cache[text] = (sprite, left - g, top - g)
        return self._cache[text]


def _paste_clipped(img: Image.Image, sprite: Image.Image, x: int, y: int) -> None:
    """alpha_composite that tolerates sprites hanging off the canvas."""
    sx, sy = max(0, -x), max(0, -y)
    w = min(sprite.width - sx, img.width - max(0, x))
    h = min(sprite.height - sy, img.height - max(0, y))
    if w > 0 and h > 0:
        img.alpha_composite(sprite.crop((sx, sy, sx + w, sy + h)), dest=(max(0, x), max(0, y)))


def _ink(img: Image.Image, ink: SegmentInk, origin: tuple[int, int], text: str) -> None:
    sprite, dx, dy = ink.sprite(text)
    _paste_clipped(img, sprite, origin[0] + dx, origin[1] + dy)


# --- the board (static) ------------------------------------------------------------


def _module(draw: ImageDraw.ImageDraw, layout: SamplerLayout, name: str, fonts: _Fonts) -> None:
    box = layout.modules[name]
    edge = max(1, round(layout.unit * 0.002))
    draw.rectangle(box.rect, fill=PANEL, outline=PANEL_EDGE, width=edge)
    s = max(1, round(layout.unit * 0.003))
    inset = round(layout.pad * 0.45)
    for cx, cy in (
        (box.x + inset, box.y + inset),
        (box.x1 - 1 - inset, box.y + inset),
        (box.x + inset, box.y1 - 1 - inset),
        (box.x1 - 1 - inset, box.y1 - 1 - inset),
    ):
        draw.ellipse((cx - s, cy - s, cx + s, cy + s), fill=SCREW)
    label = BRAND if name == "header" else LABELS.get(name)
    if label:
        draw.text(
            (box.x + layout.pad, box.y + round(layout.pad * 0.75)),
            label,
            font=fonts.get(LABEL_FONT, layout.label_size),
            fill=SILK,
        )


def _draw_art(img: Image.Image, draw: ImageDraw.ImageDraw, layout: SamplerLayout, image) -> None:
    """The album art module: the cover, cropped to fill the module's inside."""
    box = layout.modules["art"].inset(*(round(layout.pad * 0.6),) * 4)
    art = None
    if image is not None and box.w > 4 and box.h > 4:
        try:
            with Image.open(image) as im:
                art = ImageOps.fit(im.convert("RGB"), (box.w, box.h), Image.Resampling.LANCZOS)
        except OSError:
            art = None
    if art is not None:
        img.paste(art, (box.x, box.y))
    else:
        draw.rectangle(box.rect, fill=SCREEN)
    draw.rectangle(box.rect, outline=PAD_EDGE, width=max(1, layout.unit // 540))


def _draw_now_text(draw, layout: SamplerLayout, box: Box, title: str, lines: list[str], fonts):
    """Title (the largest that fits), then the artist and album lines. The
    whole stack scales down to stay inside `box` at small sizes (previews)."""
    ls = layout.label_size
    if lines and box.w > box.h * 2.5:  # a wide, short panel: one meta line, more title
        lines = ["  //  ".join(lines)]
    sizes = [ls * 1.35, ls * 1.1][: len(lines)]
    text = (title or "").upper()
    below = sum(sz * 1.7 for sz in sizes)
    room = max(ls, box.h - below)
    size = max(ls * 1.2, min(room * 0.75, _text_fit(TEXT_FONT, text or "X", box.w, room)))
    k = min(1.0, box.h / (size * 1.4 + below))
    size = max(3, min(round(size * k), _text_fit(TEXT_FONT, text or "X", box.w, box.h)))
    draw.text((box.x, box.y), text, font=fonts.get(TEXT_FONT, size), fill=WHITE)
    y = box.y + round(size * 1.4)
    for i, (line, sz) in enumerate(zip(lines, sizes, strict=False)):
        line = line.upper()
        sz = max(3, min(round(sz * k), round(size * 0.7), _text_fit(LABEL_FONT, line, box.w, sz)))
        if y + sz > box.y1:
            break
        draw.text(
            (box.x, y), line.upper(), font=fonts.get(LABEL_FONT, sz), fill=SILK if i == 0 else DIM
        )
        y += round(sz * 1.7)


def key_label(beatmap: dict) -> str:
    key = beatmap.get("key") or {}
    name = str(key.get("name") or "").upper()
    return name.replace(" MINOR", " MIN").replace(" MAJOR", " MAJ")


def draw_board(
    size: tuple[int, int],
    style: dict,
    beatmap: dict,
    title: str,
    lines: list[str],
    image: Path | None,
    seed: int = 0,
) -> Image.Image:
    """The static board (RGB, full frame): everything that never lights up.
    `lines` go under the title in the now-playing module (artist, then album)."""
    layout = sampler_layout(size)
    accent = parse_color(style["accent_color"])
    dim_led = led_dim(accent)
    fonts = _Fonts()
    img = Image.new("RGBA", size, (*BG, 255))
    traces = draw_linework(generate(size, seed, 0.5), 0.55, TRACE)
    img.alpha_composite(traces)
    draw = ImageDraw.Draw(img)

    rng = random.Random(seed)
    tiny = fonts.get(LABEL_FONT, max(4, round(layout.label_size * 0.8)))
    for _ in range(max(6, layout.unit // 40)):
        x, y = rng.randrange(0, size[0]), rng.randrange(0, size[1])
        draw.text((x, y), f"{rng.choice('RCUQDL')}{rng.randint(1, 48)}", font=tiny, fill=DESIGNATOR)

    for name in layout.modules:
        _module(draw, layout, name, fonts)

    label_font = fonts.get(LABEL_FONT, layout.label_size)

    # Header: the key on the brand line, readout labels and ghost digits, BPM lit.
    header = layout.modules["header"]
    key = key_label(beatmap)
    if key:
        kx = header.x1 - layout.pad - round(label_font.getlength(f"KEY {key}"))
        draw.text(
            (kx, header.y + round(layout.pad * 0.75)), f"KEY {key}", font=label_font, fill=DIM
        )
    readouts, lamps = header_parts(layout)
    for r in readouts:
        draw.text(r.label_xy, r.label, font=label_font, fill=SILK)
        draw.text(
            r.origin, r.ghost, font=fonts.get(SEGMENT_FONT, r.size), fill=dim_led, anchor="ls"
        )
    tempo = float(beatmap.get("tempo") or 0.0)
    _ink(
        img, SegmentInk(readouts[0].size, accent), readouts[0].origin, f"{min(tempo, 999.9):05.1f}"
    )
    c = layout.content("header")
    draw.text((lamps[0][0] - lamps[0][2], c.y), "BEAT", font=label_font, fill=SILK)
    for cx, cy, r in lamps:
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=dim_led, outline=PANEL_EDGE)

    if "pitch" in layout.modules:
        g = pitch_grid(layout)
        for i, y in enumerate(g.rows):
            draw.text(
                (g.label_x, y), NOTE_NAMES[i], font=fonts.get(LABEL_FONT, g.label_size), fill=SILK
            )
            for col in range(g.cols):
                x = g.cell_x0 + col * g.step
                draw.rectangle((x, y, x + g.cell - 1, y + g.cell - 1), fill=CELL_OFF)

    screen, plot = spectrum_plot(layout)
    draw.rectangle(screen.rect, fill=SCREEN)
    for i in range(1, 4):
        y = plot.y + round(plot.h * i / 4)
        draw.line((plot.x, y, plot.x1, y), fill=GRID, width=1)
    draw.line((plot.x, plot.y1, plot.x1, plot.y1), fill=DIM, width=1)
    axis_font = fonts.get(LABEL_FONT, max(4, round(layout.label_size * 0.85)))
    lo, hi = math.log(FREQ_AXIS[0]), math.log(FREQ_AXIS[1])
    for hz in (50, 100, 200, 500, 1000, 2000, 5000, 10000):
        x = plot.x + (math.log(hz) - lo) / (hi - lo) * plot.w
        tick = round(layout.label_size * 0.5)
        draw.line((x, plot.y1 + 2, x, plot.y1 + 2 + tick), fill=DIM, width=1)
        label = f"{hz // 1000}K" if hz >= 1000 else str(hz)
        tw = axis_font.getlength(label)
        draw.text((x - tw / 2, plot.y1 + 4 + tick), label, font=axis_font, fill=DIM)

    if "pads" in layout.modules:
        num = fonts.get(LABEL_FONT, max(4, round(layout.label_size * 0.75)))
        for k, b in enumerate(pad_boxes(layout)):
            draw.rounded_rectangle(b.rect, radius=max(1, b.h // 7), fill=PAD_OFF, outline=PAD_EDGE)
            draw.text((b.x + b.h // 8, b.y + b.h // 10), f"{k + 1:02d}", font=num, fill=DIM)

    if "ctrl" in layout.modules:
        spots = zip(knob_spots(layout), BANDS, strict=True)
        for (cx, cy, r, (lx, ly), anchor), (name, _, _) in spots:
            ring = r + max(2, r // 4)
            width = max(1, r // 8)
            draw.arc(
                (cx - ring, cy - ring, cx + ring, cy + ring), 135, 405, fill=PANEL_EDGE, width=width
            )
            draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(34, 34, 32), outline=(72, 72, 66))
            draw.text((lx, ly), name, font=label_font, fill=SILK, anchor=anchor)

    if "art" in layout.modules:
        _draw_art(img, draw, layout, image)
    total = "/ " + clock(float(beatmap.get("duration") or 0.0))
    f = now_parts(layout)
    levels = scrub_levels(beatmap, len(f.bars))
    for b, v in zip(f.bars, levels, strict=True):
        h = max(1, round(b.h * (0.12 + 0.88 * v)))
        top = b.y + (b.h - h) // 2
        draw.rectangle((b.x, top, b.x1 - 1, top + h - 1), fill=DIM)
    _draw_now_text(draw, layout, f.text, title, [line for line in lines if line], fonts)
    draw.text(
        f.time.origin,
        f.time.ghost,
        font=fonts.get(SEGMENT_FONT, f.time.size),
        fill=dim_led,
        anchor="ls",
    )
    draw.text(f.total_xy, total, font=label_font, fill=SILK)
    return img.convert("RGB")


FREQ_AXIS = (40.0, 16000.0)  # matches spectrum.FREQ_MIN / FREQ_MAX


# --- per-frame data ----------------------------------------------------------------


def chroma_frames(
    samples: np.ndarray, fps: int, n_frames: int, sr: int, start_offset: float
) -> np.ndarray:
    """Pitch-class levels in [0, 1], shape (n_frames, 12): each frame's shape
    (relative to its loudest class) scaled by its loudness in the window."""
    bins = np.fft.rfftfreq(CHROMA_FFT, 1.0 / sr)
    keep = (bins >= CHROMA_MIN_HZ) & (bins <= CHROMA_MAX_HZ)
    classes = np.round(12 * np.log2(bins[keep] / 440.0) + 69).astype(int) % 12
    weights = np.zeros((int(keep.sum()), 12), np.float32)
    weights[np.arange(len(classes)), classes] = 1.0
    centers = np.round((start_offset + np.arange(n_frames) / fps) * sr).astype(np.int64)
    power = np.empty((n_frames, 12), np.float32)
    for lo in range(0, n_frames, 256):
        frames = _frame_power(samples, centers[lo : lo + 256], CHROMA_FFT)
        power[lo : lo + 256] = frames[:, keep] @ weights
    if n_frames == 0:
        return power
    shape = power / np.maximum(power.max(axis=1, keepdims=True), 1e-12)
    db = 10.0 * np.log10(power.sum(axis=1) + 1e-12)
    top = float(np.percentile(db, 99))
    loud = np.clip((db - (top - CHROMA_RANGE_DB)) / CHROMA_RANGE_DB, 0.0, 1.0)
    return ballistics((shape * loud[:, None]).astype(np.float32), fps)


def pad_levels(main: np.ndarray) -> np.ndarray:
    """16 band levels (frames, 16), each stretched to its own window range."""
    if len(main) == 0:
        return np.zeros((0, PADS), np.float32)
    groups = np.array_split(np.arange(main.shape[1]), PADS)
    levels = np.stack([main[:, g].mean(axis=1) for g in groups], axis=1)
    floor = np.percentile(levels, 20, axis=0)
    ceil = np.percentile(levels, 99.5, axis=0)
    return np.clip((levels - floor) / np.maximum(ceil - floor, 0.1), 0.0, 1.0).astype(np.float32)


def ease(levels: np.ndarray, fps: int, attack_s: float, release_s: float) -> np.ndarray:
    """One-pole smoothing per column with separate rise and fall times (seconds)."""
    out = np.empty_like(levels)
    if len(levels) == 0:
        return out
    up, down = _coef(attack_s, fps), _coef(release_s, fps)
    y = levels[0].astype(np.float64)
    for k, x in enumerate(levels):
        y = y + np.where(x > y, up, down) * (x - y)
        out[k] = y
    return out


def log_events(beatmap: dict, title: str) -> list[tuple[float, str]]:
    """The event log's lines with their times, in order."""
    events: list[tuple[float, str]] = [(0.0, f"LOAD {(title or 'TRACK').upper()}"[:22])]
    key = key_label(beatmap)
    if key:
        events.append((0.0, f"KEY  {key}"))
    tempo = float(beatmap.get("tempo") or 0.0)
    if tempo:
        events.append((0.0, f"TEMPO {tempo:.1f}"))
    for i, sec in enumerate(beatmap.get("sections") or []):
        events.append((float(sec["start"]), f"SEC {i + 1:02d} {str(sec['label']).upper()}"))
    for j, t in enumerate(beatmap.get("downbeats") or []):
        if j and j % LOG_EVERY_BARS == 0:
            events.append((float(t), f"BAR {j + 1:03d}"))
    events.sort(key=lambda e: e[0])
    return events


@dataclass(frozen=True)
class SamplerFrames:
    clock: np.ndarray  # absolute track seconds
    bar: np.ndarray  # bar number (0 before the first downbeat)
    beat_pos: np.ndarray  # 0..3, -1 before the first beat
    flash: np.ndarray
    chroma: np.ndarray  # (frames, 12)
    pads: np.ndarray  # (frames, 16)
    knobs: np.ndarray  # (frames, len(BANDS))


def sampler_frames(
    samples: np.ndarray,
    lead: float,
    data: SpectrumFrames,
    window: tuple[float, float],
    fps: int,
    sr: int,
    beatmap: dict,
) -> SamplerFrames:
    n = len(data.main)
    times = float(window[0]) + np.arange(n) / fps
    pos, flash = beat_state(beatmap.get("beats") or [], beatmap.get("downbeats") or [], times)
    downbeats = np.asarray(beatmap.get("downbeats") or [], float)
    bar = np.searchsorted(downbeats, times + 1e-6, side="right")
    return SamplerFrames(
        times,
        bar,
        pos,
        flash,
        chroma_frames(samples, fps, n, sr, lead),
        pad_levels(data.main),
        ease(band_levels(data.main, data.freqs), fps, KNOB_ATTACK_S, KNOB_RELEASE_S),
    )


# --- layers ------------------------------------------------------------------------


class _Layer:
    """Common layer plumbing: a clip box, no rescale, fonts dropped on pickle."""

    name = ""
    scale_to = None

    def __init__(self, box: Box, accent: tuple[int, int, int]):
        self.box = box
        self.accent = accent
        self.fonts = _Fonts()

    def canvas(self) -> Image.Image:
        return Image.new("RGBA", (self.box.w, self.box.h), (0, 0, 0, 0))


class HeaderLayer(_Layer):
    name = "sampler_header"

    def __init__(self, layout: SamplerLayout, frames: SamplerFrames, accent):
        super().__init__(layout.content("header"), accent)
        self.frames = frames
        readouts, lamps = header_parts(layout)
        self.bar_origin = self._local(readouts[1].origin)
        self.time_origin = self._local(readouts[2].origin)
        self.ink = SegmentInk(readouts[1].size, accent)
        self.lamps = [(*self._local((cx, cy)), r) for cx, cy, r in lamps]

    def _local(self, xy: tuple[int, int]) -> tuple[int, int]:
        return xy[0] - self.box.x, xy[1] - self.box.y

    def frame(self, k: int) -> Image.Image:
        f = self.frames
        img = self.canvas()
        beat = int(f.beat_pos[k]) + 1
        _ink(img, self.ink, self.bar_origin, f"{min(int(f.bar[k]), 999):03d}.{beat}")
        _ink(img, self.ink, self.time_origin, clock(float(f.clock[k])))
        if beat > 0:
            cx, cy, r = self.lamps[beat - 1]
            level = 0.35 + 0.65 * float(f.flash[k])
            color = _blend(led_dim(self.accent), self.accent, level)
            draw = ImageDraw.Draw(img)
            halo = round(r * 1.6)
            draw.ellipse(
                (cx - halo, cy - halo, cx + halo, cy + halo), fill=(*self.accent, round(70 * level))
            )
            draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(*color, 255))
        return img


class PitchLayer(_Layer):
    name = "sampler_pitch"

    def __init__(self, layout: SamplerLayout, frames: SamplerFrames, accent):
        super().__init__(layout.content("pitch"), accent)
        self.frames = frames
        self.grid = pitch_grid(layout)

    def frame(self, k: int) -> Image.Image:
        g, ox, oy = self.grid, self.box.x, self.box.y
        img = self.canvas()
        draw = ImageDraw.Draw(img)
        levels = self.frames.chroma[k]
        top = float(levels.max()) ** 0.6
        font = self.fonts.get(LABEL_FONT, g.label_size)
        for i, y in enumerate(g.rows):
            v = float(levels[i]) ** 0.6  # display curve: quiet classes stay visible
            hot = top > 0.05 and v >= PITCH_HOT * top
            color = (*(self.accent if hot else SILK), 255)
            lit = min(g.cols, round(v * g.cols))
            for col in range(lit):
                x = g.cell_x0 + col * g.step - ox
                draw.rectangle((x, y - oy, x + g.cell - 1, y - oy + g.cell - 1), fill=color)
            if hot:
                draw.text((g.label_x - ox, y - oy), NOTE_NAMES[i], font=font, fill=color)
        return img


class LogLayer(_Layer):
    name = "sampler_log"

    def __init__(self, layout: SamplerLayout, frames: SamplerFrames, accent, beatmap, title):
        super().__init__(layout.content("log"), accent)
        self.frames = frames
        self.events = log_events(beatmap, title)
        self.times = [t for t, _ in self.events]
        self.text_size = max(5, round(layout.label_size * 1.15))
        self.line_h = round(self.text_size * 1.55)
        self.rows = max(1, self.box.h // self.line_h)

    def frame(self, k: int) -> Image.Image:
        t = float(self.frames.clock[k])
        idx = bisect.bisect_right(self.times, t + 1e-6)
        shown = self.events[max(0, idx - self.rows) : idx]
        img = self.canvas()
        draw = ImageDraw.Draw(img)
        font = self.fonts.get(TEXT_FONT, self.text_size)
        for row, (_, text) in enumerate(shown):
            newest = row == len(shown) - 1
            age = len(shown) - 1 - row
            if newest:
                color, text = self.accent, "> " + text
            else:
                color = _blend(SILK, DIM, age / max(1, self.rows - 1))
            draw.text((0, row * self.line_h), text, font=font, fill=(*color, 255))
            if newest and float(self.frames.flash[k]) > 0.5:
                x = round(font.getlength(text + " "))
                h = round(self.text_size * 0.9)
                draw.rectangle(
                    (x, row * self.line_h + 2, x + h // 2, row * self.line_h + h),
                    fill=(*color, 255),
                )
        return img


class ScreenLayer(_Layer):
    """The spectrum screen: fill, hold and lag trails, the live line, callouts."""

    name = "sampler_spectrum"

    def __init__(
        self, layout: SamplerLayout, data: SpectrumFrames, notes: NotePeaks | None, accent
    ):
        screen, plot = spectrum_plot(layout)
        super().__init__(screen, accent)
        self.data = data
        self.notes = notes
        self.plot = screen.local(plot)
        lo, hi = math.log(FREQ_AXIS[0]), math.log(FREQ_AXIS[1])
        self.xs = self.plot.x + (np.log(data.freqs) - lo) / (hi - lo) * self.plot.w
        self.line = max(1, round(layout.unit * 0.0032))
        self.label_size = layout.label_size

    def _pts(self, levels: np.ndarray) -> list[tuple[float, float]]:
        ys = self.plot.y1 - np.clip(levels, 0, 1) * self.plot.h
        return [(float(x) * SS, float(y) * SS) for x, y in zip(self.xs, ys, strict=True)]

    def frame(self, k: int) -> Image.Image:
        d = self.data
        big = Image.new("RGBA", (self.box.w * SS, self.box.h * SS), (0, 0, 0, 0))
        draw = ImageDraw.Draw(big)
        main = self._pts(d.main[k])
        floor = self.plot.y1 * SS
        draw.polygon(main + [(main[-1][0], floor), (main[0][0], floor)], fill=(*self.accent, 46))
        draw.line(
            self._pts(d.hold[k]), fill=(*self.accent, 80), width=self.line * SS, joint="curve"
        )
        draw.line(
            self._pts(d.lag[k]), fill=(*self.accent, 150), width=self.line * SS, joint="curve"
        )
        draw.line(main, fill=(*WHITE, 255), width=self.line * SS + SS, joint="curve")
        img = big.resize((self.box.w, self.box.h), Image.Resampling.BOX)
        if self.notes is not None:
            for s in range(self.notes.hz.shape[1]):
                alpha = float(self.notes.alpha[k, s])
                if alpha > 0:
                    self._callout(
                        img,
                        s,
                        float(self.notes.hz[k, s]),
                        int(self.notes.midi[k, s]),
                        alpha,
                        d.main[k],
                    )
        return img

    def _callout(self, img, slot, hz, midi, alpha, levels) -> None:
        lo, hi = math.log(FREQ_AXIS[0]), math.log(FREQ_AXIS[1])
        x = self.plot.x + (math.log(hz) - lo) / (hi - lo) * self.plot.w
        y = self.plot.y1 - float(np.interp(hz, self.data.freqs, levels)) * self.plot.h
        name = f"{NOTE_NAMES[midi % 12]}{midi // 12 - 1}"
        hz_text = f"{hz:.0f} HZ" if hz < 1000 else f"{hz / 1000:.1f}K HZ"
        name_font = self.fonts.get(LABEL_FONT, round(self.label_size * 1.7))
        hz_font = self.fonts.get(LABEL_FONT, max(4, round(self.label_size * 0.8)))
        bw = round(
            max(name_font.getlength(name), hz_font.getlength(hz_text)) + self.label_size * 1.6
        )
        bh = round(self.label_size * 3.4)
        by = round(self.plot.y * 0.12) + slot * round(bh * 0.45)
        bx = round(min(max(0, x - bw / 2), self.box.w - bw - 1))
        top = min(by, self.box.h - 1)
        bottom = max(round(y), by + bh)
        layer = Image.new("RGBA", (self.box.w, bottom - top + 6), (0, 0, 0, 0))
        dl = ImageDraw.Draw(layer)
        oy = top
        lw = max(1, self.line // 2 + 1)
        dl.line((x, by + bh - oy, x, y - oy), fill=(*self.accent, 255), width=lw)
        r = max(2, self.line + 1)
        dl.ellipse((x - r, y - oy - r, x + r, y - oy + r), fill=(*self.accent, 255))
        dl.rectangle(
            (bx, by - oy, bx + bw, by + bh - oy),
            fill=(*SCREEN, 255),
            outline=(*self.accent, 255),
            width=lw,
        )
        dl.text(
            (bx + bw / 2, by - oy + bh * 0.42),
            name,
            font=name_font,
            fill=(*WHITE, 255),
            anchor="mm",
        )
        dl.text(
            (bx + bw / 2, by - oy + bh * 0.8), hz_text, font=hz_font, fill=(*DIM, 255), anchor="mm"
        )
        if alpha < 1:
            layer.putalpha(layer.getchannel("A").point(lambda v: round(v * alpha)))
        _paste_clipped(img, layer, 0, oy)


class PadsLayer(_Layer):
    name = "sampler_pads"

    def __init__(self, layout: SamplerLayout, frames: SamplerFrames, accent):
        super().__init__(layout.content("pads"), accent)
        self.frames = frames
        self.pads = [self.box.local(b) for b in pad_boxes(layout)]
        self.num_size = max(4, round(layout.label_size * 0.75))

    def frame(self, k: int) -> Image.Image:
        img = self.canvas()
        draw = ImageDraw.Draw(img)
        num = self.fonts.get(LABEL_FONT, self.num_size)
        for i, b in enumerate(self.pads):
            v = float(self.frames.pads[k, i]) ** 1.6
            if v < 0.04:
                continue
            fill = _blend(PAD_OFF, self.accent, v)
            draw.rounded_rectangle(
                b.rect, radius=max(1, b.h // 7), fill=(*fill, 255), outline=(*PAD_EDGE, 255)
            )
            draw.text(
                (b.x + b.h // 8, b.y + b.h // 10),
                f"{i + 1:02d}",
                font=num,
                fill=(*(BG if v > 0.6 else DIM), 255),
            )
        return img


class KnobsLayer(_Layer):
    name = "sampler_knobs"

    def __init__(self, layout: SamplerLayout, frames: SamplerFrames, accent):
        super().__init__(layout.content("ctrl"), accent)
        self.frames = frames
        self.spots = [(cx - self.box.x, cy - self.box.y, r) for cx, cy, r, *_ in knob_spots(layout)]

    def frame(self, k: int) -> Image.Image:
        img = self.canvas()
        draw = ImageDraw.Draw(img)
        for (cx, cy, r), v in zip(self.spots, self.frames.knobs[k], strict=True):
            v = float(v)
            ring = r + max(2, r // 4)
            if v > 0.01:
                draw.arc(
                    (cx - ring, cy - ring, cx + ring, cy + ring),
                    135,
                    135 + 270 * v,
                    fill=(*self.accent, 255),
                    width=max(1, r // 8),
                )
            ang = math.radians(135 + 270 * v)
            tip = (cx + math.cos(ang) * r * 0.78, cy + math.sin(ang) * r * 0.78)
            draw.line(((cx, cy), tip), fill=(*SILK, 255), width=max(1, r // 9))
        return img


class NowLayer(_Layer):
    """The now-playing module's moving parts: played bars, playhead, the time."""

    name = "sampler_now"

    def __init__(self, layout: SamplerLayout, frames: SamplerFrames, accent, beatmap):
        super().__init__(layout.content("now"), accent)
        self.frames = frames
        self.duration = max(float(beatmap.get("duration") or 0.0), 1e-6)
        parts = now_parts(layout)
        self.bars = [self.box.local(b) for b in parts.bars]
        self.levels = scrub_levels(beatmap, len(self.bars))
        self.scrub = self.box.local(parts.scrub)
        self.time_origin = (parts.time.origin[0] - self.box.x, parts.time.origin[1] - self.box.y)
        self.ink = SegmentInk(parts.time.size, accent)
        self.head = max(1, round(layout.unit * 0.003))

    def frame(self, k: int) -> Image.Image:
        t = float(self.frames.clock[k])
        img = self.canvas()
        draw = ImageDraw.Draw(img)
        played = t / self.duration
        n = len(self.bars)
        for i, (b, v) in enumerate(zip(self.bars, self.levels, strict=True)):
            if (i + 0.5) / n > played:
                break
            h = max(1, round(b.h * (0.12 + 0.88 * float(v))))
            top = b.y + (b.h - h) // 2
            draw.rectangle((b.x, top, b.x1 - 1, top + h - 1), fill=(*self.accent, 255))
        x = self.scrub.x + round(min(1.0, played) * (self.scrub.w - 1))
        draw.rectangle(
            (
                x - self.head // 2,
                self.scrub.y - self.head,
                x + self.head // 2,
                self.scrub.y1 + self.head,
            ),
            fill=(*WHITE, 255),
        )
        _ink(img, self.ink, self.time_origin, clock(t))
        return img


def build_layers(
    samples: np.ndarray,
    lead: float,
    data: SpectrumFrames,
    notes: NotePeaks | None,
    window: tuple[float, float],
    size: tuple[int, int],
    style: dict,
    beatmap: dict,
    title: str,
    sr: int,
) -> list:
    """The sampler's reactive layers, bottom first."""
    layout = sampler_layout(size)
    accent = parse_color(style["accent_color"])
    frames = sampler_frames(samples, lead, data, window, int(style["fps"]), sr, beatmap)
    layers: list = [HeaderLayer(layout, frames, accent)]
    if "pitch" in layout.modules:
        layers.append(PitchLayer(layout, frames, accent))
    if "log" in layout.modules:
        layers.append(LogLayer(layout, frames, accent, beatmap, title))
    layers.append(ScreenLayer(layout, data, notes, accent))
    if "pads" in layout.modules:
        layers.append(PadsLayer(layout, frames, accent))
    if "ctrl" in layout.modules:
        layers.append(KnobsLayer(layout, frames, accent))
    layers.append(NowLayer(layout, frames, accent, beatmap))
    return layers

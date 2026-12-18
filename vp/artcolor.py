"""Accent color from the album art (#148).

`art_accent` reads a cover image and returns the `#rrggbb` accent that matches it:
the cover's dominant *colored* hue, at a lightness and chroma that read as lit LEDs
and lines on the dark panels. `apply_art_accent` swaps it into a track's style when
`style.accent_from_art` is on. `render` and `status.render_fingerprint` both call
it, so the fingerprint follows the derived color and swapping the cover re-renders.

The work happens in OKLab, where lightness and chroma are perceptual: a pale blue
and a saturated blue come out as the same hue, lifted to the same glow. It is a
pure function of the image's pixels (no sampling, no random state).
"""

from __future__ import annotations

import dataclasses
import functools
import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

SAMPLE = 96  # the cover is reduced to at most this many pixels a side first
MIN_CHROMA = 0.03  # pixels below this are gray: they never pick the hue
L_RANGE = (0.12, 0.98)  # near-black and near-white pixels carry no reliable hue
# The art is neutral (no accent) unless it is faintly colored all over (a mean
# chroma weight of MIN_TINT, like a hazy sky) or clearly colored somewhere (a
# MIN_COLOR_SHARE of pixels at COLORED chroma, like a teal subject on black).
MIN_TINT = 0.02
COLORED = 0.06
MIN_COLOR_SHARE = 0.03
HUE_BINS = 36
HUE_WINDOW = math.radians(20)  # pixels this close to the peak hue set the color
TARGET_L = (0.70, 0.84)  # lightness of the result: bright enough to glow on the panel
TARGET_C = (0.07, 0.17)  # chroma: clearly colored, never neon


def _srgb_to_linear(c: np.ndarray) -> np.ndarray:
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def _linear_to_srgb(c: np.ndarray) -> np.ndarray:
    c = np.clip(c, 0.0, 1.0)
    return np.where(c <= 0.0031308, c * 12.92, 1.055 * c ** (1 / 2.4) - 0.055)


def _to_oklab(rgb: np.ndarray) -> np.ndarray:
    """sRGB in [0, 1], shape (..., 3), to OKLab."""
    lin = _srgb_to_linear(rgb)
    lms = lin @ np.array(
        [
            [0.4122214708, 0.2119034982, 0.0883024619],
            [0.5363325363, 0.6806995451, 0.2817188376],
            [0.0514459929, 0.1073969566, 0.6299787005],
        ]
    )
    lms = np.cbrt(lms)
    return lms @ np.array(
        [
            [0.2104542553, 1.9779984951, 0.0259040371],
            [0.7936177850, -2.4285922050, 0.7827717662],
            [-0.0040720468, 0.4505937099, -0.8086757660],
        ]
    )


def _from_oklab(lab: np.ndarray) -> np.ndarray:
    """OKLab to *linear* sRGB (may fall outside [0, 1])."""
    lms = lab @ np.array(
        [
            [1.0, 1.0, 1.0],
            [0.3963377774, -0.1055613458, -0.0894841775],
            [0.2158037573, -0.0638541728, -1.2914855480],
        ]
    )
    lms = lms**3
    return lms @ np.array(
        [
            [4.0767416621, -1.2684380046, -0.0041960863],
            [-3.3077115913, 2.6097574011, -0.7034186147],
            [0.2309699292, -0.3413193965, 1.7076147010],
        ]
    )


def _oklch_to_hex(lightness: float, chroma: float, hue: float) -> str:
    """The color at this lightness and hue, its chroma reduced until it fits sRGB."""
    for _ in range(40):
        lab = np.array([lightness, chroma * math.cos(hue), chroma * math.sin(hue)])
        lin = _from_oklab(lab)
        if lin.min() >= -1e-4 and lin.max() <= 1 + 1e-4:
            break
        chroma *= 0.95
    rgb = np.round(_linear_to_srgb(lin) * 255).astype(int)
    return "#" + "".join(f"{int(v):02x}" for v in rgb)


def art_accent(path: str | Path) -> str | None:
    """The accent matching the art at `path`, or None when it is neutral or unreadable."""
    path = Path(path)
    try:
        stat = path.stat()
    except OSError:
        return None
    # Keyed on the file's identity, like the render fingerprint, so an edited cover
    # is read again while repeat calls (fingerprint, then render) are free.
    return _art_accent(str(path.resolve()), stat.st_size, stat.st_mtime_ns)


@functools.lru_cache(maxsize=64)
def _art_accent(path: str, _size: int, _mtime_ns: int) -> str | None:
    try:
        with Image.open(path) as im:
            im = ImageOps.exif_transpose(im)
            if im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info:
                # Transparent areas have no color of their own: judge the art on black.
                im = im.convert("RGBA")
                bg = Image.new("RGBA", im.size, (0, 0, 0, 255))
                im = Image.alpha_composite(bg, im)
            im = im.convert("RGB")
            im.thumbnail((SAMPLE, SAMPLE), Image.Resampling.BOX)
            rgb = np.asarray(im, dtype=np.float64).reshape(-1, 3) / 255.0
    except (OSError, ValueError):
        return None
    lab = _to_oklab(rgb)
    lightness, a, b = lab[:, 0], lab[:, 1], lab[:, 2]
    chroma = np.hypot(a, b)
    hue = np.arctan2(b, a)
    usable = (chroma >= MIN_CHROMA) & (lightness >= L_RANGE[0]) & (lightness <= L_RANGE[1])
    weight = np.where(usable, chroma, 0.0)
    tinted = weight.mean() >= MIN_TINT
    colored = np.count_nonzero(usable & (chroma >= COLORED)) >= MIN_COLOR_SHARE * len(weight)
    if not (tinted or colored):
        return None

    # The dominant hue: a chroma-weighted histogram, smoothed around the circle.
    bins = ((hue + math.pi) / (2 * math.pi) * HUE_BINS).astype(int) % HUE_BINS
    hist = np.bincount(bins, weights=weight, minlength=HUE_BINS)
    hist = 0.5 * hist + 0.25 * np.roll(hist, 1) + 0.25 * np.roll(hist, -1)
    peak = (int(hist.argmax()) + 0.5) / HUE_BINS * 2 * math.pi - math.pi

    # Refine with the pixels near the peak: their circular mean hue, and how
    # colored and how light they are.
    near = usable & (np.abs(np.angle(np.exp(1j * (hue - peak)))) <= HUE_WINDOW)
    w = weight[near]
    mean_hue = float(np.angle((w * np.exp(1j * hue[near])).sum()))
    order = np.argsort(chroma[near])
    cum = np.cumsum(w[order])
    c_art = float(chroma[near][order][np.searchsorted(cum, 0.75 * cum[-1])])
    l_art = float((w * lightness[near]).sum() / w.sum())

    target_l = min(max(l_art, TARGET_L[0]), TARGET_L[1])
    target_c = min(max(c_art * 1.15, TARGET_C[0]), TARGET_C[1])
    return _oklch_to_hex(target_l, target_c, mean_hue)


def apply_art_accent(track):
    """`track` with `style.accent_color` set from its art when `accent_from_art` is on.

    Returns `track` unchanged when the option is off, the track has no images,
    or the art is neutral (the preset's or the user's `accent_color` stays)."""
    style = track.style
    if not style["accent_from_art"] or not track.images:
        return track
    color = art_accent(track.images[0])
    if color is None or color == style["accent_color"]:
        return track
    return dataclasses.replace(track, style={**style, "accent_color": color})

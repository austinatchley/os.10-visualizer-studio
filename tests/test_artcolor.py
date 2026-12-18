"""Accent color from the album art (#148)."""

import math
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from vp import artcolor
from vp.artcolor import TARGET_C, TARGET_L, apply_art_accent, art_accent
from vp.aspects import ASPECTS
from vp.config import parse_color, resolve_style
from vp.status import render_fingerprint
from vp.track import Track

BEATMAP = {"tempo": 120.0, "beats": [0.5, 1.0], "downbeats": [0.5], "duration": 60.0}
WINDOW = (0.0, 30.0)


def _oklch(hex_color: str) -> tuple[float, float, float]:
    rgb = np.array(parse_color(hex_color), dtype=np.float64) / 255.0
    lightness, a, b = artcolor._to_oklab(rgb)
    return float(lightness), float(math.hypot(a, b)), float(math.atan2(b, a))


def _hue_gap(h1: float, h2: float) -> float:
    return abs(math.degrees(math.atan2(math.sin(h1 - h2), math.cos(h1 - h2))))


def _save(tmp_path: Path, name: str, img: Image.Image) -> Path:
    path = tmp_path / name
    img.save(path)
    return path


@pytest.mark.parametrize(
    "rgb", [(220, 40, 40), (255, 140, 0), (40, 170, 80), (30, 90, 220), (150, 60, 200)]
)
def test_a_colored_cover_keeps_its_hue_and_glows(tmp_path, rgb):
    path = _save(tmp_path, "art.png", Image.new("RGB", (64, 64), rgb))
    color = art_accent(path)
    assert color is not None
    lightness, chroma, hue = _oklch(color)
    src_hue = _oklch("#{:02x}{:02x}{:02x}".format(*rgb))[2]
    assert _hue_gap(hue, src_hue) < 8
    assert TARGET_L[0] - 0.01 <= lightness <= TARGET_L[1] + 0.01
    assert chroma >= TARGET_C[0] - 0.01


def test_a_pale_cover_still_gets_a_clear_color(tmp_path):
    """A washed-out blue (like a hazy sky) becomes a lit, clearly blue accent."""
    path = _save(tmp_path, "haze.png", Image.new("RGB", (64, 64), (176, 200, 216)))
    lightness, chroma, hue = _oklch(art_accent(path))
    assert _hue_gap(hue, _oklch("#b0c8d8")[2]) < 10
    assert chroma >= TARGET_C[0] - 0.01


@pytest.mark.parametrize("rgb", [(0, 0, 0), (128, 128, 128), (255, 255, 255)])
def test_neutral_art_has_no_accent(tmp_path, rgb):
    assert art_accent(_save(tmp_path, "gray.png", Image.new("RGB", (64, 64), rgb))) is None


def test_black_and_white_art_has_no_accent(tmp_path):
    img = Image.new("RGB", (64, 64), (10, 10, 10))
    img.paste((240, 240, 240), (0, 0, 32, 64))
    assert art_accent(_save(tmp_path, "bw.png", img)) is None


def test_a_dark_background_does_not_win(tmp_path):
    """Mostly black with a teal subject: the subject sets the color."""
    img = Image.new("RGB", (64, 64), (5, 5, 8))
    img.paste((20, 170, 190), (20, 20, 44, 44))
    hue = _oklch(art_accent(_save(tmp_path, "subject.png", img)))[2]
    assert _hue_gap(hue, _oklch("#14aabe")[2]) < 10


def test_the_dominant_hue_wins(tmp_path):
    img = Image.new("RGB", (64, 64), (30, 90, 220))
    img.paste((220, 40, 40), (0, 0, 64, 12))
    hue = _oklch(art_accent(_save(tmp_path, "mostly-blue.png", img)))[2]
    assert _hue_gap(hue, _oklch("#1e5adc")[2]) < 10


def test_transparent_areas_do_not_count(tmp_path):
    img = Image.new("RGBA", (64, 64), (255, 255, 255, 0))
    img.paste((220, 40, 40, 255), (16, 16, 48, 48))
    hue = _oklch(art_accent(_save(tmp_path, "cutout.png", img)))[2]
    assert _hue_gap(hue, _oklch("#dc2828")[2]) < 8


def test_extraction_is_deterministic(tmp_path):
    rng = np.random.default_rng(7)
    pixels = rng.integers(0, 256, (80, 120, 3), dtype=np.uint8)
    pixels[..., 2] = np.maximum(pixels[..., 2], 180)  # lean blue
    path = _save(tmp_path, "noise.png", Image.fromarray(pixels))
    first = art_accent(path)
    artcolor._art_accent.cache_clear()
    assert art_accent(path) == first is not None


def test_unreadable_or_missing_art_has_no_accent(tmp_path):
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"not an image")
    assert art_accent(bad) is None
    assert art_accent(tmp_path / "missing.png") is None


def test_an_edited_cover_is_read_again(tmp_path):
    path = _save(tmp_path, "art.png", Image.new("RGB", (64, 64), (220, 40, 40)))
    red = art_accent(path)
    Image.new("RGB", (64, 64), (30, 90, 220)).save(path)
    import os

    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
    assert art_accent(path) != red


def _track(tmp_path: Path, art: Path, **style) -> Track:
    audio = tmp_path / "audio.wav"
    audio.write_bytes(b"RIFF-audio")
    return Track(
        root=tmp_path,
        audio=audio,
        title="Demo",
        images=[art],
        style=resolve_style({"font": "anton", **style}),
        overrides={"cuts": None},
    )


def _fp(track: Track) -> str:
    return render_fingerprint(track, ASPECTS["vertical"], BEATMAP, WINDOW)


def test_off_by_default_leaves_the_track_alone(tmp_path):
    art = _save(tmp_path, "art.png", Image.new("RGB", (64, 64), (30, 90, 220)))
    track = _track(tmp_path, art)
    assert track.style["accent_from_art"] is False
    assert apply_art_accent(track) is track


def test_on_takes_the_accent_from_the_first_image(tmp_path):
    art = _save(tmp_path, "art.png", Image.new("RGB", (64, 64), (30, 90, 220)))
    track = _track(tmp_path, art, preset="sampler", accent_from_art=True)
    applied = apply_art_accent(track)
    assert applied.style["accent_color"] == art_accent(art)
    assert track.style["accent_color"] == "#ff5c1c"  # the original is not mutated


def test_neutral_art_keeps_the_preset_accent(tmp_path):
    art = _save(tmp_path, "gray.png", Image.new("RGB", (64, 64), (128, 128, 128)))
    track = _track(tmp_path, art, preset="sampler", accent_from_art=True)
    assert apply_art_accent(track).style["accent_color"] == "#ff5c1c"


def test_the_default_keeps_existing_fingerprints(tmp_path, monkeypatch):
    """The key enters the fingerprint only when on, so renders made before it
    existed stay current (no re-render)."""
    from vp import status

    art = _save(tmp_path, "art.png", Image.new("RGB", (64, 64), (30, 90, 220)))
    seen = []
    real_dumps = status.json.dumps

    def spy(payload, **kwargs):
        seen.append(payload)
        return real_dumps(payload, **kwargs)

    monkeypatch.setattr(status.json, "dumps", spy)
    _fp(_track(tmp_path, art))
    _fp(_track(tmp_path, art, accent_from_art=True))
    assert "accent_from_art" not in seen[0]["style"]
    assert seen[1]["style"]["accent_from_art"] is True


def test_the_fingerprint_follows_the_art(tmp_path):
    blue = _save(tmp_path, "blue.png", Image.new("RGB", (64, 64), (30, 90, 220)))
    red = _save(tmp_path, "red.png", Image.new("RGB", (64, 64), (220, 40, 40)))
    on_blue = _track(tmp_path, blue, accent_from_art=True)
    on_red = _track(tmp_path, red, accent_from_art=True)
    assert _fp(on_blue) != _fp(_track(tmp_path, blue))
    assert _fp(on_blue) != _fp(on_red)


def test_render_and_the_skip_check_agree(tmp_path):
    """`render` fingerprints the applied track; the CLI and studio fingerprint the
    track as loaded. They must match, or a finished render never skips."""
    art = _save(tmp_path, "art.png", Image.new("RGB", (64, 64), (30, 90, 220)))
    track = _track(tmp_path, art, accent_from_art=True)
    assert _fp(track) == _fp(apply_art_accent(track))

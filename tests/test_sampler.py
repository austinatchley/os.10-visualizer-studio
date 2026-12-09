"""The sampler look (#136): layout, board, per-frame data, and layers."""

import pickle
import shutil
import subprocess
from itertools import combinations
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from vp import sampler
from vp.aspects import ASPECTS
from vp.config import DEFAULT_STYLE, LOOK_STYLE_KEYS, STYLE_FIELDS, resolve_style
from vp.render import output_size
from vp.spectrum import SAMPLE_RATE, note_peaks, spectrum_frames
from vp.status import render_fingerprint
from vp.track import Track

SIZES = [output_size(a, preview) for a in ASPECTS.values() for preview in (False, True)]

BEATS = [round(0.5 + i * 0.5, 4) for i in range(40)]
BEATMAP = {
    "duration": 20.0,
    "tempo": 120.0,
    "beats": BEATS,
    "downbeats": BEATS[::4],
    "beat_energy": [0.2 + 0.8 * (i % 8 == 0) for i in range(len(BEATS))],
    "key": {"name": "C# minor"},
    "sections": [
        {"start": 0.0, "end": 8.0, "label": "intro"},
        {"start": 8.0, "end": 20.0, "label": "drop"},
    ],
}


def _style(**over) -> dict:
    return resolve_style({"preset": "sampler", **over})


def _tone(seconds: float, hz: float = 440.0) -> np.ndarray:
    t = np.arange(int(seconds * SAMPLE_RATE)) / SAMPLE_RATE
    return (0.5 * np.sin(2 * np.pi * hz * t)).astype(np.float32)


def _layers(size, style=None, seconds=1.0, window=(4.0, 5.0)):
    style = style or _style()
    samples = _tone(seconds + 0.2)
    n = int(seconds * 30)
    data = spectrum_frames(samples, 30, n, SAMPLE_RATE, 0.1)
    notes = note_peaks(samples, 30, n, SAMPLE_RATE, 0.1)
    layers = sampler.build_layers(
        samples, 0.1, data, notes, window, size, style, BEATMAP, "Demo", SAMPLE_RATE
    )
    return layers, n


def test_preset_selects_the_look():
    style = _style()
    assert style["look"] == "sampler"
    assert DEFAULT_STYLE["look"] == "photo"


@pytest.mark.parametrize("size", SIZES)
def test_modules_fit_the_frame_without_overlap(size):
    layout = sampler.sampler_layout(size)
    for box in layout.modules.values():
        assert 0 <= box.x and 0 <= box.y and box.x1 <= size[0] and box.y1 <= size[1]
        assert box.w > 0 and box.h > 0
    for a, b in combinations(layout.modules.values(), 2):
        assert a.x1 <= b.x or b.x1 <= a.x or a.y1 <= b.y or b.y1 <= a.y


@pytest.mark.parametrize("size", SIZES)
def test_board_draws_at_every_size(size):
    img = sampler.draw_board(size, _style(), BEATMAP, "Demo", ["artist", "album"], None, seed=3)
    assert img.mode == "RGB" and img.size == size


def test_board_is_deterministic(tmp_path):
    image = tmp_path / "art.png"
    Image.new("RGB", (40, 30), (200, 40, 40)).save(image)
    size = (270, 480)
    a = sampler.draw_board(size, _style(), BEATMAP, "Demo", [], image, seed=5)
    b = sampler.draw_board(size, _style(), BEATMAP, "Demo", [], image, seed=5)
    assert a.tobytes() == b.tobytes()


@pytest.mark.parametrize("size", [(1080, 1920), (1080, 1080), (480, 270)])
def test_layers_draw_box_sized_rgba_inside_the_frame(size):
    layers, n = _layers(size)
    names = [layer.name for layer in layers]
    assert names[0] == "sampler_header" and names[-1] == "sampler_now"
    assert len(set(names)) == len(names)
    for layer in layers:
        box = layer.box
        assert 0 <= box.x and 0 <= box.y
        assert box.x + box.width <= size[0] and box.y + box.height <= size[1]
        for k in (0, n - 1):
            img = layer.frame(k)
            assert img.mode == "RGBA" and img.size == (box.width, box.height)


def _perturbed(key: str, value):
    """A different value for a style key (raw: the sampler code must not read it)."""
    spec = STYLE_FIELDS[key]
    kind = spec["type"]
    if kind == "bool":
        return not value
    if kind in ("int", "float"):
        hi = spec.get("max")
        return spec.get("min", 0) if hi is not None and value == hi else (hi or value + 1)
    if kind == "choice":
        return next(c for c in spec["choices"] if c != value)
    if kind == "color":
        return "#123456" if value != "#123456" else "#654321"
    return "/nonexistent/perturbed"  # text, path, texture


def test_sampler_ignores_keys_outside_its_list():
    """The studio hides every control the sampler doesn't read (#143), so the
    board and every layer must draw the same bytes whatever those keys hold."""
    base = _style()
    keys = set(STYLE_FIELDS) - LOOK_STYLE_KEYS["sampler"]
    other = {**base, **{k: _perturbed(k, base[k]) for k in keys}}
    assert all(other[k] != base[k] for k in keys)
    size = (270, 480)
    a = sampler.draw_board(size, base, BEATMAP, "Demo", ["artist", "album"], None, seed=3)
    b = sampler.draw_board(size, other, BEATMAP, "Demo", ["artist", "album"], None, seed=3)
    assert a.tobytes() == b.tobytes()
    layers_a, n = _layers(size, base)
    layers_b, _ = _layers(size, other)
    for la, lb in zip(layers_a, layers_b, strict=True):
        assert la.box == lb.box
        for k in (0, n // 2, n - 1):
            assert la.frame(k).tobytes() == lb.frame(k).tobytes(), la.name


def test_layers_survive_the_worker_pool_pickle():
    """The pool pickles layers; a round trip must draw the same bytes."""
    layers, n = _layers((270, 480))
    for layer in layers:
        layer.frame(n // 2)  # warm the caches that pickling drops
        clone = pickle.loads(pickle.dumps(layer))
        assert clone.frame(n // 2).tobytes() == layer.frame(n // 2).tobytes()


def test_chroma_lights_the_played_pitch_class():
    samples = _tone(1.2, 440.0)  # A4
    chroma = sampler.chroma_frames(samples, 30, 30, SAMPLE_RATE, 0.1)
    assert chroma.shape == (30, 12)
    assert int(np.argmax(chroma[-1])) == 9  # A
    assert chroma.max() <= 1.0 + 1e-6


def test_pad_levels_shape_and_range():
    main = np.random.default_rng(0).random((50, 160)).astype(np.float32)
    pads = sampler.pad_levels(main)
    assert pads.shape == (50, sampler.PADS)
    assert pads.min() >= 0.0 and pads.max() <= 1.0


def test_scrub_levels_follow_beat_energy():
    levels = sampler.scrub_levels(BEATMAP, 40)
    assert levels.shape == (40,)
    assert levels.max() == pytest.approx(1.0)
    assert sampler.scrub_levels({}, 10).tolist() == [0.5] * 10


def test_log_events_are_ordered_and_name_sections():
    events = sampler.log_events(BEATMAP, "Demo")
    times = [t for t, _ in events]
    assert times == sorted(times)
    texts = [text for _, text in events]
    assert texts[0] == "LOAD DEMO"
    assert "KEY  C# MIN" in texts
    assert "SEC 02 DROP" in texts


def test_header_shows_bar_beat_and_clock():
    layers, _ = _layers((1080, 1920), window=(4.0, 5.0))
    frames = layers[0].frames
    # 4.0 s: the 8th beat (bar 2, beat 4) at 120 BPM from 0.5 s.
    assert int(frames.bar[0]) == 2
    assert int(frames.beat_pos[0]) == 3
    assert sampler.clock(float(frames.clock[0])) == "00:04"


def _track(style: dict) -> Track:
    return Track(
        root=Path("/tracks/demo"),
        audio=Path("/tracks/demo/audio.wav"),
        title="Demo",
        images=[Path("/tracks/demo/images/01.jpg")],
        style=style,
        hook={"mode": "auto", "target": 45.0, "start": None, "end": None},
        overrides={"cuts": None},
    )


def test_photo_fingerprint_ignores_the_new_key():
    """Renders made before `look` existed keep their fingerprints."""
    style = resolve_style({})
    old = {k: v for k, v in style.items() if k != "look"}
    aspect, window = ASPECTS["vertical"], (0.0, 10.0)
    assert render_fingerprint(_track(style), aspect, BEATMAP, window) == render_fingerprint(
        _track(old), aspect, BEATMAP, window
    )
    sampled = render_fingerprint(_track(_style()), aspect, BEATMAP, window)
    assert sampled != render_fingerprint(_track(style), aspect, BEATMAP, window)


SHORT = Path(__file__).resolve().parent.parent / "fixtures" / "d_short"


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
@pytest.mark.usefixtures("small_exports")
def test_sampler_preview_renders(tmp_path):
    if not SHORT.is_dir():
        pytest.skip("fixtures missing; run scripts/make_fixtures.py")
    from vp.analyze import load_beatmap
    from vp.render import render
    from vp.track import load_track

    track = load_track(SHORT, overrides={"preset": "sampler"})
    beatmap = load_beatmap(track)
    dest = tmp_path / "sampler.mp4"
    render(track, ASPECTS["vertical"], beatmap, dest, preview=True)
    out = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height",
            "-of",
            "csv=p=0",
            str(dest),
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert out == "{},{}".format(*output_size(ASPECTS["vertical"], preview=True))


def test_ease_smooths_a_jittery_band():
    rng = np.random.default_rng(0)
    raw = rng.random((300, 4))
    eased = sampler.ease(raw, 30, sampler.KNOB_ATTACK_S, sampler.KNOB_RELEASE_S)
    assert eased.shape == raw.shape
    assert np.abs(np.diff(eased, axis=0)).mean() < np.abs(np.diff(raw, axis=0)).mean() / 4
    step = np.r_[np.zeros(30), np.ones(60)][:, None]
    up = sampler.ease(step, 30, sampler.KNOB_ATTACK_S, sampler.KNOB_RELEASE_S)[:, 0]
    assert up[30] < 0.2 and up[-1] > 0.9  # eases in, still arrives


@pytest.mark.parametrize("size", [(1080, 1920), (1080, 1080), (1920, 1080)])
def test_the_player_sits_at_the_top(size):
    layout = sampler.sampler_layout(size)
    art, now = layout.modules["art"], layout.modules["now"]
    assert art.y < layout.modules["spectrum"].y + layout.modules["spectrum"].h // 2
    parts = sampler.now_parts(layout)
    c = layout.content("now")
    for b in (parts.text, parts.scrub):
        assert c.x <= b.x and b.x1 <= c.x1 and c.y <= b.y and b.y1 <= c.y1
    assert parts.text.y1 <= parts.scrub.y
    assert now.w > 0


def test_wide_knob_strip_is_one_row():
    layout = sampler.sampler_layout((1080, 1920))
    spots = sampler.knob_spots(layout)
    assert len({cy for _, cy, *_ in spots}) == 1
    assert all(anchor == "lm" for *_, anchor in spots)

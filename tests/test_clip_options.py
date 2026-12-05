"""Clip in-points, speed and speed ramps (#109)."""

from __future__ import annotations

import json
import shutil
import subprocess
import wave
from pathlib import Path

import numpy as np
import pytest

from vp.config import resolve_style
from vp.plan import VIDEO, Segment
from vp.render import FFMPEG, _segment_chain, _segment_input
from vp.status import render_fingerprint
from vp.track import ClipOptions, load_track

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
FPS = 30


def _folder(tmp_path: Path, manifest: dict) -> Path:
    from PIL import Image

    root = tmp_path / "demo"
    (root / "images").mkdir(parents=True)
    (root / "clips").mkdir()
    with wave.open(str(root / "audio.wav"), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(22050)
        w.writeframes(b"\0\0" * 22050)
    Image.new("RGB", (32, 32)).save(root / "images" / "01.jpg")
    (root / "clips" / "a.mp4").write_bytes(b"")
    (root / "clips" / "b.mov").write_bytes(b"")
    (root / "track.json").write_text(json.dumps({"title": "Demo", **manifest}))
    return root


# --- manifest ------------------------------------------------------------------------


def test_clip_options_parse(tmp_path):
    opts = {"clips/a.mp4": {"start": 2.5}, "clips/b.mov": {"speed": 0.5, "ramp_to": 2}}
    track = load_track(_folder(tmp_path, {"clip_options": opts}))
    by_name = {p.name: o for p, o in track.clip_options.items()}
    assert by_name == {
        "a.mp4": ClipOptions(start=2.5),
        "b.mov": ClipOptions(speed=0.5, ramp_to=2.0),
    }


def test_no_clip_options_is_the_old_behavior(tmp_path):
    track = load_track(_folder(tmp_path, {}))
    assert track.clip_options == {}


@pytest.mark.parametrize(
    "opts, match",
    [
        ({"start": -1}, "start must be >= 0"),
        ({"speed": 8}, "speed must be between"),
        ({"ramp_to": 0.1}, "ramp_to must be between"),
        ({"speed": True}, "speed must be a number"),
        ({"pitch": 2}, "only: start, speed, ramp_to"),
    ],
)
def test_bad_clip_options(tmp_path, opts, match):
    with pytest.raises(ValueError, match=match):
        load_track(_folder(tmp_path, {"clip_options": {"clips/a.mp4": opts}}))


def test_options_for_a_missing_clip_warn(tmp_path):
    with pytest.warns(UserWarning, match="not one of this track's clips"):
        track = load_track(_folder(tmp_path, {"clip_options": {"clips/gone.mp4": {"start": 1}}}))
    assert track.clip_options == {}


def test_fingerprint_covers_clip_options(tmp_path):
    from vp.aspects import ASPECTS

    root = _folder(tmp_path, {})
    beatmap = {"beats": [], "duration": 1.0}
    aspect, window = ASPECTS["square"], (0.0, 1.0)

    def fingerprint() -> str:
        return render_fingerprint(load_track(root), aspect, beatmap, window)

    plain = fingerprint()
    manifest = json.loads((root / "track.json").read_text())
    manifest["clip_options"] = {"clips/a.mp4": {"start": 1.0}}
    (root / "track.json").write_text(json.dumps(manifest))
    with_start = fingerprint()
    manifest["clip_options"]["clips/a.mp4"]["speed"] = 2
    (root / "track.json").write_text(json.dumps(manifest))
    assert len({plain, with_start, fingerprint()}) == 3


def test_ramp_source_time():
    ramp = ClipOptions(speed=0.5, ramp_to=2.0)
    assert ramp.source_time(0, 4) == 0
    # Average speed over the segment is (0.5 + 2) / 2.
    assert ramp.source_time(4, 4) == pytest.approx(1.25 * 4)
    assert ClipOptions(speed=2).source_time(3, 4) == 6


# --- frames --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def counter_clip(tmp_path_factory) -> Path:
    """10 s, 30 fps, gray level = 2 * (frame % 120): each frame says where it is."""
    path = tmp_path_factory.mktemp("clip") / "counter.mkv"
    subprocess.run(
        [
            *FFMPEG,
            "-f",
            "lavfi",
            "-i",
            f"nullsrc=s=64x64:r={FPS}:d=10,format=gray,geq=lum='2*mod(N,120)'",
            "-c:v",
            "ffv1",
            str(path),
        ],
        check=True,
    )
    return path


def _shown_frames(clip_path: Path, clip: ClipOptions, duration: float) -> np.ndarray:
    """Source frame index shown on each output frame of one clip segment."""
    style = resolve_style(
        {"zoom": 0, "beat_punch": 0, "color_punch": 0, "supersample": 1, "fps": FPS}
    )
    seg = Segment(offset=0.0, duration=duration, media_index=0, kind=VIDEO)
    chain = _segment_chain(seg, 0, style, (64, 64), {"beats": []}, 0.0, clip)
    cmd = [
        *FFMPEG,
        *_segment_input(seg, clip_path, FPS, clip),
        "-filter_complex",
        chain,
        "-map",
        "[v0]",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "gray",
        "pipe:1",
    ]
    raw = subprocess.run(cmd, capture_output=True, check=True).stdout
    frames = np.frombuffer(raw, np.uint8).reshape(-1, 64, 64)
    return frames[:, 16:48, 16:48].mean(axis=(1, 2)) / 2


@needs_ffmpeg
@pytest.mark.parametrize(
    "clip",
    [
        ClipOptions(),
        ClipOptions(start=1.5),
        ClipOptions(start=0.5, speed=2.0),
        ClipOptions(start=1.0, speed=0.5),
        ClipOptions(speed=0.5, ramp_to=2.0),
        ClipOptions(start=0.5, speed=2.0, ramp_to=0.5),
    ],
    ids=["plain", "in-point", "2x", "half", "ramp-up", "ramp-down"],
)
def test_frames_follow_in_point_and_speed(counter_clip, clip):
    duration = 2.0
    shown = _shown_frames(counter_clip, clip, duration)
    n = round(duration * FPS)
    assert len(shown) >= n
    t = np.arange(n) / FPS
    expected = np.array([(clip.start + clip.source_time(x, duration)) * FPS for x in t])
    # The fps filter picks the nearest source frame: within one frame of exact.
    assert np.abs(shown[:n] - expected % 120).max() <= 1.5, (shown[:8], expected[:8])

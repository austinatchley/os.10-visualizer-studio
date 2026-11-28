"""Video clips as timeline segments (#14): discovery, the auto mix, the manifest
`timeline`, the undecodable-clip fallback, fingerprints, and real renders."""

from __future__ import annotations

import json
import shutil
import subprocess
import warnings
from pathlib import Path

import pytest

from vp import clips as clips_mod
from vp.analyze import load_beatmap
from vp.aspects import ASPECTS, HORIZONTAL
from vp.clips import playable
from vp.render import output_size, plan_for, plan_variants, render
from vp.status import render_fingerprint
from vp.track import load_track, mix_media

ROOT = Path(__file__).resolve().parent.parent
SHORT = ROOT / "fixtures" / "d_short"

needs_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg/ffprobe not installed",
)


def _touch(path: Path, data: bytes = b"x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _make_clip(path: Path, seconds: float, size: str = "320x180", rate: int = 24) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=size={size}:rate={rate}",
            "-t",
            str(seconds),
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        check=True,
    )
    return path


@pytest.fixture
def folder(tmp_path):
    root = tmp_path / "song"
    _touch(root / "audio.wav")
    for name in ("01.jpg", "02.jpg", "03.jpg"):
        _touch(root / "images" / name)
    return root


@pytest.fixture(autouse=True)
def _fresh_probe_cache():
    clips_mod._cache.clear()
    clips_mod._warned.clear()
    yield


# --- The auto mix ------------------------------------------------------------


def _names(paths):
    return [Path(p).name for p in paths]


@pytest.mark.parametrize(
    ("images", "clips", "expected"),
    [
        (3, 0, ["i1", "i2", "i3"]),
        (3, 1, ["i1", "i2", "c1", "i3"]),
        (3, 2, ["i1", "c1", "i2", "c2", "i3"]),
        (4, 2, ["i1", "i2", "c1", "i3", "c2", "i4"]),
        (1, 2, ["i1", "c1", "c2"]),
        (2, 5, ["i1", "c1", "c2", "c3", "i2", "c4", "c5"]),
    ],
)
def test_mix_spreads_clips_through_the_stills(images, clips, expected):
    imgs = [Path(f"i{i}") for i in range(1, images + 1)]
    vids = [Path(f"c{i}") for i in range(1, clips + 1)]
    mixed = mix_media(imgs, vids)
    assert _names(mixed) == expected
    assert sorted(_names(mixed)) == sorted(_names(imgs + vids))  # each used once
    assert mixed[0] == imgs[0]  # the edit opens on a still


# --- Track loading -----------------------------------------------------------


def test_no_clips_keeps_the_image_only_track(folder):
    track = load_track(folder)
    assert track.clips == [] and track.timeline == []
    assert track.media == track.images
    assert track.media_kinds == ["image"] * 3


def test_clips_dir_is_scanned_and_mixed(folder):
    _touch(folder / "clips" / "b.mov")
    _touch(folder / "clips" / "a.mp4")
    _touch(folder / "clips" / "notes.txt")
    track = load_track(folder)
    assert _names(track.clips) == ["a.mp4", "b.mov"]
    assert _names(track.media) == ["01.jpg", "a.mp4", "02.jpg", "b.mov", "03.jpg"]
    assert track.media_kinds == ["image", "video", "image", "video", "image"]


def test_videos_in_the_root_are_not_clips(folder):
    _touch(folder / "render.mp4")
    assert load_track(folder).clips == []


def test_manifest_clips_list_wins(folder):
    _touch(folder / "clips" / "a.mp4")
    _touch(folder / "broll" / "z.mp4")
    (folder / "track.json").write_text(json.dumps({"clips": ["broll/z.mp4"]}))
    assert _names(load_track(folder).clips) == ["z.mp4"]


def test_manifest_clips_can_switch_clips_off(folder):
    _touch(folder / "clips" / "a.mp4")
    (folder / "track.json").write_text(json.dumps({"clips": []}))
    track = load_track(folder)
    assert track.clips == [] and track.media == track.images


@pytest.mark.parametrize(
    ("clips", "error"),
    [(["clips/missing.mp4"], FileNotFoundError), (["images/01.jpg"], ValueError)],
)
def test_manifest_clips_are_validated(folder, clips, error):
    (folder / "track.json").write_text(json.dumps({"clips": clips}))
    with pytest.raises(error):
        load_track(folder)


def test_timeline_sets_the_order(folder):
    _touch(folder / "clips" / "a.mp4")
    order = ["clips/a.mp4", "images/03.jpg", "clips/a.mp4", "images/01.jpg"]
    (folder / "track.json").write_text(json.dumps({"timeline": order}))
    track = load_track(folder)
    assert _names(track.media) == ["a.mp4", "03.jpg", "a.mp4", "01.jpg"]
    assert track.media_kinds == ["video", "image", "video", "image"]


@pytest.mark.parametrize(
    ("timeline", "error"),
    [
        ([], ValueError),
        ("images/01.jpg", ValueError),
        (["images/nope.jpg"], FileNotFoundError),
        (["audio.wav"], ValueError),
    ],
)
def test_timeline_is_validated(folder, timeline, error):
    (folder / "track.json").write_text(json.dumps({"timeline": timeline}))
    with pytest.raises(error):
        load_track(folder)


def test_plan_for_assigns_kinds_from_the_media(folder):
    _touch(folder / "clips" / "a.mp4")
    (folder / "track.json").write_text(json.dumps({"overrides": {"cuts": [2, 4, 6, 8]}}))
    track = load_track(folder)
    beatmap = {"duration": 10.0, "tempo": 120.0, "beats": [], "beat_energy": []}
    plan = plan_for(track, beatmap, (0.0, 10.0))
    assert [s.kind for s in plan.segments] == ["image", "image", "video", "image", "image"]


# --- Fingerprints --------------------------------------------------------------


def test_image_only_fingerprint_has_no_timeline_key(folder, monkeypatch):
    track = load_track(folder)
    beatmap = {"duration": 10.0}
    seen = {}
    real_dumps = json.dumps

    def spy(payload, **kw):
        seen.update(payload)
        return real_dumps(payload, **kw)

    monkeypatch.setattr("vp.status.json.dumps", spy)
    render_fingerprint(track, HORIZONTAL, beatmap, (0.0, 10.0))
    assert "timeline" not in seen["inputs"]


def test_fingerprint_follows_the_clips(folder):
    clip = _touch(folder / "clips" / "a.mp4")
    beatmap = {"duration": 10.0}
    base = render_fingerprint(load_track(folder), HORIZONTAL, beatmap, (0.0, 10.0))
    clip.write_bytes(b"changed")
    edited = render_fingerprint(load_track(folder), HORIZONTAL, beatmap, (0.0, 10.0))
    assert edited != base
    (folder / "track.json").write_text(json.dumps({"timeline": ["clips/a.mp4", "images/01.jpg"]}))
    reordered = render_fingerprint(load_track(folder), HORIZONTAL, beatmap, (0.0, 10.0))
    assert reordered != edited


# --- Decode probe and fallback ---------------------------------------------------


@needs_ffmpeg
def test_playable_keeps_good_clips(folder):
    _make_clip(folder / "clips" / "a.mp4", 0.5)
    track = load_track(folder)
    assert playable(track) is track


@needs_ffmpeg
def test_broken_clip_falls_back_to_images_with_one_warning(folder):
    _make_clip(folder / "clips" / "a.mp4", 0.5)
    _touch(folder / "clips" / "b.mp4", b"not a video")
    track = load_track(folder)
    with pytest.warns(UserWarning, match="skipping clip b.mp4"):
        usable = playable(track)
    assert _names(usable.media) == ["01.jpg", "a.mp4", "02.jpg", "03.jpg"]
    assert _names(usable.clips) == ["a.mp4"]
    assert _names(track.media) == ["01.jpg", "a.mp4", "02.jpg", "b.mp4", "03.jpg"]  # untouched
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # a second render does not warn again
        assert _names(playable(track).media) == _names(usable.media)


@needs_ffmpeg
def test_all_clips_broken_falls_back_to_the_stills(folder):
    _touch(folder / "clips" / "b.mp4", b"not a video")
    (folder / "track.json").write_text(json.dumps({"timeline": ["clips/b.mp4"]}))
    with pytest.warns(UserWarning):
        usable = playable(load_track(folder))
    assert usable.media == usable.images
    assert usable.media_kinds == ["image"] * 3


@needs_ffmpeg
def test_probe_result_is_cached(folder, monkeypatch):
    clip = _make_clip(folder / "clips" / "a.mp4", 0.5)
    calls = []
    real = clips_mod._decode_error
    monkeypatch.setattr(clips_mod, "_decode_error", lambda p: calls.append(p) or real(p))
    assert clips_mod.clip_error(clip) is None
    assert clips_mod.clip_error(clip) is None
    assert len(calls) == 1


# --- End to end (acceptance) -------------------------------------------------------


def _probe(path: Path) -> dict:
    out = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-count_frames",
            "-show_entries",
            "stream=width,height,r_frame_rate,nb_read_frames:format=duration",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(out.stdout)
    return {**data["streams"][0], "duration": float(data["format"]["duration"])}


@pytest.fixture(scope="module")
def clip_track(tmp_path_factory):
    """d_short plus a 0.5 s 24 fps clip (shorter than every segment, so it loops
    and is conformed to 30 fps) and a broken one, with cuts that put both on the
    timeline: 01 | a.mp4 | 02 | broken → falls back | 03."""
    if not SHORT.is_dir():
        pytest.skip("fixtures missing; run scripts/make_fixtures.py")
    root = tmp_path_factory.mktemp("clips") / "d_short_clips"
    shutil.copytree(SHORT, root, ignore=shutil.ignore_patterns(".vp", "track.json"))
    _make_clip(root / "clips" / "a.mp4", 0.5)
    _touch(root / "clips" / "b.mp4", b"not a video")
    (root / "track.json").write_text(json.dumps({"overrides": {"cuts": [1.5, 3.0, 4.5, 6.0]}}))
    return root


@needs_ffmpeg
@pytest.mark.usefixtures("small_exports")
def test_clip_track_renders_in_every_aspect(clip_track, tmp_path):
    track = load_track(clip_track)
    beatmap = load_beatmap(track)
    plan = plan_for(track, beatmap, (0.0, float(beatmap["duration"])))
    assert "video" in {s.kind for s in plan.segments}

    with pytest.warns(UserWarning, match="skipping clip b.mp4"):
        variants = plan_variants(track, beatmap, tmp_path, list(ASPECTS))
        for variant in variants:
            render(track, variant.aspect, beatmap, variant.path, window=variant.window)

    for variant in variants:
        info = _probe(variant.path)
        width, height = output_size(variant.aspect, preview=True)
        assert (info["width"], info["height"]) == (width, height)
        assert info["r_frame_rate"] == "30/1"
        seconds = variant.window[1] - variant.window[0]
        assert info["duration"] == pytest.approx(seconds, abs=0.1)
        assert int(info["nb_read_frames"]) == pytest.approx(seconds * 30, abs=2)


@needs_ffmpeg
def test_clip_preview_renders(clip_track, tmp_path):
    track = load_track(clip_track)
    beatmap = load_beatmap(track)
    out = tmp_path / "preview.mp4"
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)  # the broken clip
        render(track, ASPECTS["vertical"], beatmap, out, preview=True)
    info = _probe(out)
    assert (info["width"], info["height"]) == output_size(ASPECTS["vertical"], preview=True)
    assert info["duration"] == pytest.approx(4.0, abs=0.1)

"""Posting kit (#53): thumbnails and post text beside each render."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from PIL import Image

from vp.cli import main
from vp.config import resolve_post
from vp.plan import Boundary, Plan, Segment
from vp.post import fill, format_post_txt, hashtag, post_text, thumbnail_time
from vp.track import Track

ROOT = Path(__file__).resolve().parent.parent
SHORT = ROOT / "fixtures" / "d_short"

BEATMAP = {
    "duration": 60.0,
    "tempo": 99.4,
    "beats": [i * 0.5 for i in range(120)],
    "beat_energy": [0.5] * 120,
    "key": {"tonic": 1, "mode": "minor", "name": "C# minor", "confidence": 0.8},
}


def _track(**kw) -> Track:
    base = dict(root=Path("/t/the-tip"), audio=Path("/t/a.wav"), title="The Tip", images=[])
    return Track(**{**base, **kw})


def test_fill_drops_lines_whose_placeholders_are_empty():
    template = "{title}\n\nprod. {artist}\n{handle}\nfree for profit"
    out = fill(template, {"title": "The Tip", "artist": "", "handle": ""})
    assert out == "The Tip\n\nfree for profit"


def test_fill_keeps_unknown_placeholders():
    assert fill("{title} {nope}", {"title": "x"}) == "x {nope}"


def test_hashtag():
    assert hashtag("So Be It (Cumbia)") == "#sobeitcumbia"
    assert hashtag("C# minor") == "#cminor"
    assert hashtag("  ") is None and hashtag(None) is None


def test_post_text_defaults():
    text = post_text(_track(artist="os.trumentals", handle="@postbag"), BEATMAP)
    assert text["title"] == "os.trumentals - The Tip"
    assert text["description"] == "The Tip\n99 BPM · C# minor\nprod. os.trumentals\n@postbag"
    assert text["tags"][:4] == ["#thetip", "#ostrumentals", "#99bpm", "#cminor"]
    assert "#instrumental" in text["tags"]
    assert text["bpm"] == 99.4 and text["key"] == "C# minor"


def test_post_text_without_artist_or_key():
    text = post_text(_track(), {**BEATMAP, "key": None})
    assert text["title"] == "The Tip"
    assert text["description"] == "The Tip\n99 BPM"  # no dangling " ·" or "prod."
    assert text["key"] is None
    assert "#cminor" not in text["tags"]


def test_post_section_templates_and_tags():
    post = resolve_post({"title": "{title} [{bpm}]", "description": "{key}", "tags": ["Lo Fi"]})
    text = post_text(_track(post=post), BEATMAP)
    assert text["title"] == "The Tip [99]"
    assert text["description"] == "C# minor"
    assert text["tags"] == ["#thetip", "#99bpm", "#cminor", "#lofi"]
    assert format_post_txt(text) == "The Tip [99]\n\nC# minor\n\n#thetip #99bpm #cminor #lofi\n"


def test_resolve_post_rejects_bad_sections():
    with pytest.raises(ValueError, match="unknown post keys"):
        resolve_post({"hashtags": []})
    with pytest.raises(ValueError, match="post.tags"):
        resolve_post({"tags": "lofi"})
    with pytest.raises(ValueError, match="post.title"):
        resolve_post({"title": 3})
    assert resolve_post(None) == {}


def _plan(cuts: list[float], duration: float = 20.0, xfade: float = 0.5) -> Plan:
    times = [0.0, *cuts, duration]
    bounds = [Boundary(t, "cut") for t in times]
    segs = [Segment(t, 1.0, i) for i, t in enumerate(times[:-1])]
    return Plan((10.0, 10.0 + duration), duration, xfade, bounds, segs)


def test_thumbnail_time_picks_loudest_clean_beat():
    beats = [10.0 + i * 0.5 for i in range(40)]
    energy = [0.3] * 40
    energy[beats.index(15.0)] = 1.0  # loudest, but inside the crossfade into the 5 s cut
    energy[beats.index(22.0)] = 0.9
    beatmap = {"beats": beats, "beat_energy": energy}
    t = thumbnail_time(_plan([5.0, 15.0]), beatmap, {"fade_in": 0.4, "fade_out": 0.8})
    assert t == pytest.approx(12.0)


def test_thumbnail_time_skips_fades_and_falls_back():
    beatmap = {"beats": [10.0, 29.9], "beat_energy": [1.0, 1.0]}  # both inside the fades
    assert thumbnail_time(_plan([]), beatmap, {"fade_in": 0.4, "fade_out": 0.8}) == 10.0


@pytest.mark.usefixtures("small_exports")
def test_render_writes_post_kit(tmp_path, capsys):
    if not SHORT.is_dir():
        pytest.skip("fixtures missing; run scripts/make_fixtures.py")
    args = ["render", str(SHORT), "--aspect", "all", "--out", str(tmp_path)]
    assert main(args) == 0
    assert "post kit:" in capsys.readouterr().out

    out = tmp_path / "d_short"
    data = json.loads((out / "d_short_post.json").read_text())
    assert data["track"] == "d_short"
    assert [v["aspect"] for v in data["videos"]] == ["16x9", "9x16", "1x1"]
    sizes = {"16x9": (1280, 720), "9x16": (1080, 1920), "1x1": (1080, 1080)}
    for video in data["videos"]:
        assert (out / video["file"]).is_file()
        with Image.open(out / video["thumbnail"]) as img:
            assert img.format == "JPEG" and img.size == sizes[video["aspect"]]
            assert max(img.convert("L").getextrema()) > 40  # a real frame, not black
    txt = (out / "d_short_post.txt").read_text()
    assert txt.startswith(data["title"] + "\n\n") and " ".join(data["tags"]) in txt

    thumbs = {p: p.stat().st_mtime_ns for p in out.glob("*.jpg")}
    assert main(args) == 0  # all up to date: the kit is kept, not redone
    assert {p: p.stat().st_mtime_ns for p in out.glob("*.jpg")} == thumbs

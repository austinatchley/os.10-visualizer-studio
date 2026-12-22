"""Snapshot tests for the pure ffmpeg graph builder (issue #47). No ffmpeg needed.

A change to the filtergraph shows up as a readable diff of
tests/snapshots/render_graphs.json. If the change is intended, regenerate with:

    UPDATE_SNAPSHOTS=1 pytest tests/test_render_graph.py

and bump `status.RENDER_VERSION` so existing outputs re-render.
"""

import json
import os
import re
from pathlib import Path

import pytest

from vp.aspects import ASPECTS
from vp.config import resolve_style
from vp.reactive import ReactiveClip
from vp.render import RenderAssets, build_commands, build_graph, output_size, plan_for
from vp.track import ClipOptions, Track

SNAPSHOTS = Path(__file__).parent / "snapshots" / "render_graphs.json"

BEATS = [round(i * 0.5, 4) for i in range(120)]  # 60 s at 120 BPM
BEATMAP = {
    "duration": 60.0,
    "tempo": 120.0,
    "beats": BEATS,
    "downbeats": BEATS[::4],
    # Quiet intro, a drop at 16 s, a breakdown at 40 s: exercises every cut reason.
    "beat_energy": [0.3 if t < 16 else (0.9 if t < 40 else 0.5) for t in BEATS],
    "onset_novelty": [0.5] * len(BEATS),
}


CLIP_TIMELINE = [
    Path("/tracks/demo/images/01.jpg"),
    Path("/tracks/demo/clips/a.mp4"),
    Path("/tracks/demo/images/02.jpg"),
    Path("/tracks/demo/clips/b.mov"),
]


# In-point + constant slow-mo on one clip, a ramp from 0.5x to 2x on the other (#109).
CLIP_OPTIONS = {
    Path("/tracks/demo/clips/a.mp4"): ClipOptions(start=2.5, speed=0.5),
    Path("/tracks/demo/clips/b.mov"): ClipOptions(start=1.0, speed=0.5, ramp_to=2.0),
}


def _track(style: dict, clips: bool = False, clip_options: bool = False) -> Track:
    return Track(
        root=Path("/tracks/demo"),
        audio=Path("/tracks/demo/audio.wav"),
        title="Demo",
        images=[Path(f"/tracks/demo/images/{i:02d}.jpg") for i in range(1, 5)],
        style=resolve_style(style),
        hook={"mode": "auto", "target": 45.0, "start": None, "end": None},
        overrides={"cuts": None},
        clips=[p for p in CLIP_TIMELINE if "clips" in p.parts] if clips else [],
        timeline=list(CLIP_TIMELINE) if clips else [],
        clip_options=dict(CLIP_OPTIONS) if clip_options else {},
    )


def _cases():
    # Both looks draw the spectrum by default (#88), so their graphs carry the clip.
    for preset in ("datahud", "vgm"):
        for aspect in ("vertical", "horizontal", "square"):
            yield f"{preset}-{aspect}", {"preset": preset}, aspect, False, {"reactive": True}
    yield "preview-vertical", {}, "vertical", True, {}
    yield (
        "preview-spectrum",
        {"spectrum": True},
        "vertical",
        True,
        {"reactive": True},
    )
    yield (
        "texture",
        {"texture": "grain.png", "texture_blend": "overlay"},
        "vertical",
        False,
        {"texture": True},
    )
    yield (
        "color-punch",
        {"color_punch": 0.4, "saturation": 0.8},
        "vertical",
        False,
        {},
    )
    yield (
        "mono-graded",
        {"saturation": 0.0, "grade": "analog", "vignette": 0.5, "grain": 0.3},
        "square",
        False,
        {},
    )
    yield "no-fades", {"fade_in": 0, "fade_out": 0}, "vertical", False, {}
    # An explicit fade-in still fades picture and sound together (#150).
    yield "fade-in", {"fade_in": 0.4}, "vertical", False, {}
    yield (
        "spectrum",
        {"spectrum": True},
        "vertical",
        False,
        {"reactive": True},
    )
    # Readouts on (the default, #82): the spectrum and the readout strip clips.
    yield "readouts", {}, "horizontal", False, {"reactive": True, "readouts": True}
    # Everything the default look draws (#83): linework still + nodes, spectrum, readouts.
    yield (
        "schematic",
        {},
        "horizontal",
        False,
        {"reactive": True, "readouts": True, "schematic": True},
    )
    # Video clips as segments (#14): looped/trimmed inputs, fps-conformed chains.
    yield "clips", {}, "horizontal", False, {"clips": True}
    # In-points, speed and a speed ramp (#109).
    yield "clip-options", {}, "horizontal", False, {"clips": True, "clip_options": True}
    # Whole image over a blurred fill (#115), on stills and clips.
    yield "fit-contain", {"fit": "contain"}, "vertical", False, {}
    yield "fit-contain-clips", {"fit": "contain"}, "horizontal", False, {"clips": True}
    yield "preview-clips", {}, "vertical", True, {"clips": True}
    # The sampler look (#136): a still board replaces the footage, no HUD overlay.
    yield "sampler", {"preset": "sampler"}, "vertical", False, {"sampler": True}
    yield "preview-sampler", {"preset": "sampler"}, "square", True, {"sampler": True}


CASES = {name: rest for name, *rest in _cases()}


def _clips(extra: dict, size: tuple[int, int]) -> tuple[ReactiveClip, ...]:
    if extra.get("sampler"):
        names = ("header", "pitch", "log", "spectrum", "pads", "knobs", "footer")
        return tuple(
            ReactiveClip(Path(f"/tmp/vp/sampler_{n}.mkv"), 60, 50 + 120 * i)
            for i, n in enumerate(names)
        )
    if not extra.get("reactive"):
        return ()
    clips = [ReactiveClip(Path("/tmp/vp/spectrum.mkv"), 65, 749)]
    if extra.get("readouts"):
        clips.append(ReactiveClip(Path("/tmp/vp/readouts.mkv"), 0, 120))
    if extra.get("schematic"):  # nodes: half-res, scaled up, under the rest
        clips.insert(0, ReactiveClip(Path("/tmp/vp/schematic.mkv"), 0, 0, size))
    return tuple(clips)


def _commands(style, aspect_key, preview, extra) -> list[list[str]]:
    track = _track(
        style, clips=bool(extra.get("clips")), clip_options=bool(extra.get("clip_options"))
    )
    aspect = ASPECTS[aspect_key]
    window = (0.0, 60.0) if aspect.kind == "horizontal" else (8.0, 53.0)
    plan = plan_for(track, BEATMAP, window, preview)
    size = output_size(aspect, preview)
    if extra.get("sampler"):
        assets = RenderAssets(None, board=Path("/tmp/vp/board.png"), reactive=_clips(extra, size))
        graph = build_graph(track, plan, BEATMAP, size, assets, preview)
        return build_commands(
            graph, int(track.style["fps"]), plan.duration, Path("/out/x.mp4"), preview
        )
    assets = RenderAssets(
        hud=Path("/tmp/vp/hud.png"),
        texture=Path("/tmp/vp/texture.png") if extra.get("texture") else None,
        schematic=Path("/tmp/vp/schematic.png") if extra.get("schematic") else None,
        reactive=_clips(extra, size),
        # Real renders overlay the HUD as bands (title, bottom gradient; #108).
        hud_bands=(
            (Path("/tmp/vp/hud_band0.png"), size[1] // 8),
            (Path("/tmp/vp/hud_band1.png"), size[1] * 3 // 4),
        ),
    )
    graph = build_graph(track, plan, BEATMAP, size, assets, preview)
    return build_commands(
        graph, int(track.style["fps"]), plan.duration, Path("/out/x.mp4"), preview
    )


def _split(cmd: list[str]) -> tuple[list[str], list[str]]:
    """(args without the filtergraph, the filtergraph one chain per entry)."""
    graph = cmd[cmd.index("-filter_complex") + 1]
    # The cases use POSIX paths (/tmp/vp/...), which Windows prints with
    # backslashes; the engine never writes a backslash itself.
    args = [a.replace("\\", "/") for a in cmd if a != graph]
    return args, graph.replace("\\", "/").split(";")


def _load() -> dict:
    return json.loads(SNAPSHOTS.read_text()) if SNAPSHOTS.is_file() else {}


@pytest.fixture(scope="module")
def snapshots():
    data = _load()
    yield data
    if os.environ.get("UPDATE_SNAPSHOTS"):
        SNAPSHOTS.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")


@pytest.mark.parametrize("name", sorted(CASES))
def test_graph_matches_snapshot(name, snapshots):
    footage, composite = _commands(*CASES[name])
    # One filter per line keeps snapshot diffs readable.
    footage_args, footage_graph = _split(footage)
    args, graph = _split(composite)
    actual = {
        "footage_args": footage_args,
        "footage_graph": footage_graph,
        "args": args,
        "graph": graph,
    }
    if os.environ.get("UPDATE_SNAPSHOTS"):
        snapshots[name] = actual
        return
    assert name in snapshots, f"no snapshot for {name}; run with UPDATE_SNAPSHOTS=1"
    assert actual == snapshots[name]


def test_snapshot_file_has_no_stale_cases():
    if os.environ.get("UPDATE_SNAPSHOTS"):
        pytest.skip("regenerating")
    assert set(_load()) == set(CASES)


@pytest.mark.parametrize("name", sorted(CASES))
def test_graph_is_well_formed(name):
    """Structural checks that hold for any valid graph, independent of snapshots."""
    style, aspect_key, preview, extra = CASES[name]
    for cmd in _commands(style, aspect_key, preview, extra):
        graph = cmd[cmd.index("-filter_complex") + 1]
        referenced = {int(i) for i in re.findall(r"\[(\d+):[va]\]", graph)}
        assert referenced == set(range(cmd.count("-i")))  # every input used, none missing
    footage, composite = _commands(style, aspect_key, preview, extra)
    # The footage stage writes raw rgb24 frames to stdout; the compositor reads
    # them as input 0 at the output size and rate.
    assert footage[-5:] == ["-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"]
    assert footage[footage.index("-filter_complex") + 1].endswith("format=rgb24[footage]")
    size = output_size(ASPECTS[aspect_key], preview)
    head = ["-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{size[0]}x{size[1]}", "-r", "30"]
    i = composite.index("pipe:0")
    assert composite[i - 1 - len(head) : i - 1] == head
    graph = composite[composite.index("-filter_complex") + 1]
    assert graph.startswith("[0:v]format=gbrp,settb=AVTB,setpts=PTS-STARTPTS[footage]")
    assert "[vout]" in graph
    has_audio = "[aout]" in graph
    assert has_audio is (not preview)
    assert ("-c:a" in composite) is has_audio


def test_full_res_output_sizes():
    """E2E tests export at preview size (`small_exports`); deliverable sizes live here."""
    from vp.aspects import ASPECTS

    assert output_size(ASPECTS["vertical"]) == (1080, 1920)
    assert output_size(ASPECTS["square"]) == (1080, 1080)
    assert output_size(ASPECTS["horizontal"]) == (1920, 1080)


def test_clip_segments_loop_trim_and_conform():
    cmd = _commands({}, "horizontal", False, {"clips": True})[0]
    graph = cmd[cmd.index("-filter_complex") + 1].split(";")
    track = _track({}, clips=True)
    plan = plan_for(track, BEATMAP, (0.0, 60.0))
    assert {s.kind for s in plan.segments} == {"image", "video"}
    # Segment inputs come first and each one adds exactly one "-i".
    first = [i for i, a in enumerate(cmd) if a == "-i"][: len(plan.segments)]
    for seg, i, chain in zip(plan.segments, first, graph, strict=False):
        path = cmd[i + 1]
        assert path == str(CLIP_TIMELINE[seg.media_index])
        if seg.kind == "video":
            assert cmd[i - 4 : i] == ["-stream_loop", "-1", "-t", cmd[i - 1]]
            assert float(cmd[i - 1]) > seg.duration  # long enough to cover the segment
            assert chain.split("]", 1)[1].startswith("fps=30,")
            assert ":d=1:" in chain and "trim=end_frame=" in chain
        else:
            assert cmd[i - 1] != "-t" and "trim=" not in chain
            assert chain.split("]", 1)[1].startswith("scale=")


def test_constant_zoom_stills_render_one_frame_and_loop():
    """#97: a still whose zoom never changes runs zoompan once (d=1) and loops
    that frame; any segment with a punch keeps the per-frame zoompan."""
    footage = _commands({}, "horizontal", False, {})[0]
    chains = [c for c in _split(footage)[1] if "zoompan" in c]
    static = [c for c in chains if "zoompan=z='1':" in c]
    moving = [c for c in chains if "zoompan=z='1':" not in c]
    assert static and moving  # BEATMAP has big hits in some segments only
    for chain in static:
        frames = int(re.search(r"loop=loop=(\d+):size=1", chain).group(1)) + 1
        assert ":d=1:" in chain and frames > 1
    for chain in moving:
        assert "loop=" not in chain and ":d=1:" not in chain


def test_hud_bands_are_lossless(tmp_path):
    """Overlaying the bands at their rows rebuilds the HUD exactly (#108)."""
    from PIL import Image

    from vp.render import HUD_BAND_GAP, hud_bands

    hud = Image.new("RGBA", (320, 400), (0, 0, 0, 0))
    hud.paste((255, 255, 255, 200), (10, 20, 300, 60))  # title
    hud.paste((40, 40, 40, 90), (0, 60 + HUD_BAND_GAP - 1, 320, 120))  # joins the title band
    hud.paste((0, 0, 0, 160), (0, 300, 320, 400))  # bottom gradient
    hud.save(tmp_path / "hud.png")

    bands = hud_bands(tmp_path / "hud.png", tmp_path)
    assert [y for _, y in bands] == [20, 300]

    rebuilt = Image.new("RGBA", hud.size, (0, 0, 0, 0))
    for path, y in bands:
        rebuilt.paste(Image.open(path), (0, y))
    assert rebuilt.tobytes() == hud.tobytes()


def test_empty_hud_still_has_one_band(tmp_path):
    from PIL import Image

    from vp.render import hud_bands

    Image.new("RGBA", (64, 64), (0, 0, 0, 0)).save(tmp_path / "hud.png")
    bands = hud_bands(tmp_path / "hud.png", tmp_path)
    assert len(bands) == 1 and bands[0][1] == 0

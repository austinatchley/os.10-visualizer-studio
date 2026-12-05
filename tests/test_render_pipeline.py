"""The two-process render (#97) must not change a single pixel.

`build_graph` splits the filtergraph into a footage stage and a compositing
stage joined by a raw rgb24 pipe, and stills with a constant zoom render one
zoompan frame and loop it. Both are pure speedups: these tests run real ffmpeg
and compare per-frame hashes against the single-process, per-frame-zoompan
graph they replace."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
from PIL import Image

from vp.aspects import ASPECTS
from vp.config import resolve_style
from vp.render import (
    FOOTAGE,
    RenderAssets,
    _pipeline,
    build_commands,
    build_graph,
    output_size,
    plan_for,
    run_ffmpeg,
)
from vp.track import Track

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")

BEATS = [round(i * 0.5, 4) for i in range(16)]  # 8 s at 120 BPM
BEATMAP = {
    "duration": 8.0,
    "tempo": 120.0,
    "beats": BEATS,
    "downbeats": BEATS[::4],
    "beat_energy": [0.9 if 4 <= t < 5 else 0.4 for t in BEATS],  # one big hit near 4 s
    "onset_novelty": [0.9 if 4 <= t < 5 else 0.3 for t in BEATS],
}
RAW_INPUT = 10  # "-f rawvideo -pix_fmt rgb24 -s WxH -r N -i pipe:0"


@pytest.fixture
def setup(tmp_path):
    images = []
    for i, color in enumerate([(40, 120, 200), (200, 80, 40), (60, 180, 90)]):
        path = tmp_path / f"{i:02d}.png"
        img = Image.new("RGB", (320, 200), color)
        img.paste((255, 255, 255), (20 + 40 * i, 30, 90 + 40 * i, 120))  # detail to resample
        img.save(path)
        images.append(path)
    track = Track(
        root=tmp_path,
        audio=tmp_path / "audio.wav",
        title="Pipe",
        images=images,
        style=resolve_style({"color_punch": 0.3, "grain": 0.2, "vignette": 0.3}),
        hook={"mode": "full", "target": 45.0, "start": None, "end": None},
        overrides={"cuts": [2.0, 4.0, 6.0]},
    )
    aspect = ASPECTS["horizontal"]
    plan = plan_for(track, BEATMAP, (0.0, 8.0))  # all 8 s, so the hit segment is in
    size = output_size(aspect, preview=True)
    hud = Image.new("RGBA", size, (0, 0, 0, 0))
    hud.paste((250, 250, 250, 180), (10, 10, size[0] // 2, 40))
    hud.save(tmp_path / "hud.png")
    linework = Image.new("RGBA", size, (0, 0, 0, 0))
    linework.paste((0, 255, 160, 120), (0, size[1] // 2, size[0], size[1] // 2 + 3))
    linework.save(tmp_path / "schematic.png")
    assets = RenderAssets(hud=tmp_path / "hud.png", schematic=tmp_path / "schematic.png")
    graph = build_graph(track, plan, BEATMAP, size, assets, preview=True)
    return graph, plan, tmp_path


def _to_framemd5(cmd: list[str], out: Path) -> list[str]:
    """Swap the compositor's encoder and output for per-frame hashes of the raw frames."""
    return (
        cmd[: cmd.index("-c:v")]
        + ["-t", cmd[cmd.index("-t", cmd.index("-c:v")) + 1]]
        + [
            "-f",
            "framemd5",
            str(out),
        ]
    )


def _hashes(path: Path) -> list[str]:
    lines = [ln for ln in path.read_text().splitlines() if ln and not ln.startswith("#")]
    return [ln.rsplit(",", 1)[1].strip() for ln in lines]


def _single_process(footage: list[str], composite: list[str]) -> list[str]:
    """The pre-#97 shape: one ffmpeg, the compositor chains reading the footage
    label directly (no pipe), its inputs after the footage's."""
    f_graph = footage[footage.index("-filter_complex") + 1].split(";")
    c_graph = composite[composite.index("-filter_complex") + 1].split(";")
    assert re.fullmatch(rf"\[\w+\]format=rgb24\[{FOOTAGE}\]", f_graph[-1])
    # The compositor's bridge chain (format, timebase) now reads the footage
    # label instead of the pipe; everything after it reads its output.
    bridge = re.fullmatch(rf"\[0:v\](.*)\[{FOOTAGE}\]", c_graph[0]).group(1)
    src = "bridged"
    f_inputs = footage[footage.index("-y") + 1 : footage.index("-filter_complex")]
    c_inputs = composite[composite.index("-y") + 1 + RAW_INPUT : composite.index("-filter_complex")]
    shift = f_inputs.count("-i") - 1  # compositor input k (k >= 1) moves to shift + k

    def renumber(chain: str) -> str:
        return re.sub(r"\[(\d+):([va])\]", lambda m: f"[{int(m[1]) + shift}:{m[2]}]", chain)

    chains = [*f_graph, f"[{FOOTAGE}]{bridge}[{src}]"]
    chains += [renumber(c).replace(f"[{FOOTAGE}]", f"[{src}]") for c in c_graph[1:]]
    head = composite[: composite.index("-y") + 1]
    tail = composite[composite.index("-filter_complex") + 2 :]
    return [*head, *f_inputs, *c_inputs, "-filter_complex", ";".join(chains), *tail]


def test_pipeline_matches_a_single_process_graph(setup):
    graph, plan, tmp = setup
    footage, composite = build_commands(graph, 30, plan.duration, tmp / "x.mp4", preview=True)
    piped = tmp / "piped.md5"
    results = _pipeline([footage, _to_framemd5(composite, piped)], plan.duration, None, None)
    assert [code for code, _ in results] == [0, 0], results
    single = tmp / "single.md5"
    subprocess.run(_to_framemd5(_single_process(footage, composite), single), check=True)
    expected = _hashes(single)
    assert len(expected) == round(plan.duration * 30)
    assert _hashes(piped) == expected


def test_looped_constant_zoom_matches_per_frame_zoompan(setup):
    graph, plan, tmp = setup
    footage, composite = build_commands(graph, 30, plan.duration, tmp / "x.mp4", preview=True)
    chains = footage[footage.index("-filter_complex") + 1].split(";")
    looped = [c for c in chains if "loop=loop=" in c]
    assert looped and len(looped) < len(plan.segments)  # the hit segment keeps zoompan

    def per_frame(chain: str) -> str:
        m = re.search(r":d=1:(s=\d+x\d+:fps=\d+),loop=loop=(\d+):size=1", chain)
        return (
            chain
            if not m
            else (chain[: m.start()] + f":d={int(m[2]) + 1}:{m[1]}" + chain[m.end() :])
        )

    old = list(footage)
    old[old.index("-filter_complex") + 1] = ";".join(per_frame(c) for c in chains)
    hashes = []
    for name, stage in (("looped", footage), ("per_frame", old)):
        out = tmp / f"{name}.md5"
        stage = stage[: stage.index("-f", stage.index("-filter_complex"))] + [
            "-f",
            "framemd5",
            str(out),
        ]
        subprocess.run(stage, check=True)
        hashes.append(_hashes(out))
    assert hashes[0] == hashes[1] and len(hashes[0]) == round(plan.duration * 30)


def test_footage_stage_failure_is_reported(setup):
    graph, plan, tmp = setup
    footage, composite = build_commands(graph, 30, plan.duration, tmp / "x.mp4", preview=True)
    first_image = footage[footage.index("-i") + 1]
    Path(first_image).write_bytes(b"not an image")
    with pytest.raises(RuntimeError, match="footage stage"):
        run_ffmpeg([footage, composite], plan.duration)


def test_cancel_stops_both_stages(setup):
    from vp.render import RenderCancelled

    graph, plan, tmp = setup
    cmds = build_commands(graph, 30, plan.duration, tmp / "x.mp4", preview=True)
    calls = []

    def cancel() -> bool:
        calls.append(1)
        return len(calls) > 1  # let the pipeline start, then cancel

    with pytest.raises(RenderCancelled):
        run_ffmpeg(cmds, plan.duration, progress=lambda *_: None, cancel=cancel)
    if shutil.which("pgrep") is None:
        return  # Windows: the cancel itself is the check; no pgrep to list leftovers
    out = subprocess.run(["pgrep", "-f", str(tmp)], capture_output=True, text=True).stdout
    assert out.strip() == ""  # no ffmpeg left running on this render's files

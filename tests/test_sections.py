"""Section detection and section-paced planning (#11)."""

from __future__ import annotations

import numpy as np
import pytest

from vp.config import resolve_style
from vp.plan import full_window, plan_timeline, section_pace, window_sections
from vp.sections import LABELS, boundaries, detect, label, novelty

BEAT = 0.5  # 120 BPM


def _blocks(sizes: list[int], dims: int = 8, seed: int = 0) -> np.ndarray:
    """Beat-sync features: one orthogonal direction per block, plus a little noise."""
    rng = np.random.default_rng(seed)
    rows = [np.eye(dims)[i] + 0.05 * rng.normal(size=(n, dims)) for i, n in enumerate(sizes)]
    return np.vstack(rows)


# --- detection -----------------------------------------------------------------------


def test_novelty_peaks_at_block_changes():
    feats = _blocks([32, 32, 32])
    curve = novelty(feats, 16)
    assert curve.max() == pytest.approx(1.0)
    assert int(np.argmax(curve[:48])) == 32
    assert int(np.argmax(curve[48:])) + 48 == 64


def test_boundaries_land_on_the_change_beats():
    # Row i covers [beat i-1, beat i): blocks of 33 rows put changes on beats 32, 64.
    feats = _blocks([33, 32, 32])
    beats = [i * BEAT for i in range(96)]
    assert boundaries(feats, beats, 48.0) == [32 * BEAT, 64 * BEAT]


def test_no_boundaries_in_uniform_music():
    feats = np.ones((64, 8)) + 0.01 * np.random.default_rng(1).normal(size=(64, 8))
    beats = [i * BEAT for i in range(64)]
    found = boundaries(feats, beats, 32.0)
    # Noise only: anything found is noise-level, and never inside the min gap.
    assert all(b - a >= 6.0 for a, b in zip(found, found[1:], strict=False))


def test_too_few_beats_is_one_section():
    feats = _blocks([4])
    assert boundaries(feats, [0.0, 0.5, 1.0], 2.0) == []


@pytest.mark.parametrize(
    "energies, expected",
    [
        (
            [0.2, 0.7, 1.0, 0.25, 1.0, 0.45],
            ["intro", "build", "drop", "breakdown", "drop", "outro"],
        ),
        ([0.2, 0.6, 0.7, 1.0, 0.95], ["intro", "verse", "build", "drop", "drop"]),
        ([1.0, 0.98, 0.99], ["intro", "verse", "verse"]),  # loud throughout: no drop
        ([0.3, 1.0, 0.4, 0.5, 1.0], ["intro", "drop", "breakdown", "build", "drop"]),
        ([5.0], ["intro"]),
    ],
)
def test_labels(energies, expected):
    assert label(energies) == expected
    assert set(label(energies)) <= set(LABELS)


def test_detect_covers_the_track_and_is_deterministic():
    feats = _blocks([33, 32, 32])
    beats = [i * BEAT for i in range(96)]
    times = np.arange(0, 48, 0.05)
    energy = np.where((times >= 16) & (times < 32), 1.0, 0.3)
    secs = detect(feats, beats, 48.0, times, energy)
    assert [s["label"] for s in secs] == ["intro", "drop", "outro"]
    assert secs[0]["start"] == 0.0 and secs[-1]["end"] == 48.0
    assert all(a["end"] == b["start"] for a, b in zip(secs, secs[1:], strict=False))
    assert detect(feats, beats, 48.0, times, energy) == secs


# --- planning ------------------------------------------------------------------------


def _beatmap(sections: list[dict], duration: float = 64.0) -> dict:
    beats = [round(i * BEAT, 4) for i in range(int(duration / BEAT))]
    return {
        "duration": duration,
        "tempo": 120.0,
        "beats": beats,
        "downbeats": beats[::4],
        "beat_energy": [0.5] * len(beats),
        "sections": sections,
    }


SECTIONS = [
    {"start": 0.0, "end": 16.0, "label": "intro", "energy": 0.3},
    {"start": 16.0, "end": 32.0, "label": "drop", "energy": 1.0},
    {"start": 32.0, "end": 48.0, "label": "breakdown", "energy": 0.3},
    {"start": 48.0, "end": 64.0, "label": "drop", "energy": 1.0},
]


def test_every_section_start_is_a_cut_with_its_label():
    plan = plan_timeline(_beatmap(SECTIONS), full_window(64.0), 3, resolve_style())
    reasons = {b.time: b.reason for b in plan.boundaries}
    assert reasons[16.0] == "drop" and reasons[32.0] == "breakdown" and reasons[48.0] == "drop"


def test_pace_follows_the_section():
    style = resolve_style()
    base = int(style["beats_per_cut"])
    plan = plan_timeline(_beatmap(SECTIONS), full_window(64.0), 3, style)

    def gaps(a: float, b: float) -> set[float]:
        times = [t for t in plan.cut_times if a <= t <= b]
        return {round(y - x, 3) for x, y in zip(times, times[1:], strict=False)}

    assert gaps(16.0, 32.0) == {section_pace("drop", base) * BEAT}
    assert gaps(32.0, 48.0) == {section_pace("breakdown", base) * BEAT}
    assert (
        section_pace("breakdown", base) > section_pace("verse", base) > section_pace("drop", base)
    )


def test_loud_sections_cut_at_drop_pace():
    assert section_pace("verse", 8, energy=0.95) == section_pace("drop", 8)
    assert section_pace("verse", 8, energy=0.5) == 8


def test_window_sections_clip_to_the_window():
    secs = window_sections(_beatmap(SECTIONS), (20.0, 40.0))
    assert secs == [(0.0, 12.0, "drop", 1.0), (12.0, 20.0, "breakdown", 0.3)]


def test_override_cuts_beat_sections():
    plan = plan_timeline(
        _beatmap(SECTIONS), full_window(64.0), 3, resolve_style(), {"cuts": [10.0, 30.0]}
    )
    assert plan.cut_times == [0.0, 10.0, 30.0, 64.0]


def test_beatmaps_without_sections_keep_the_old_planner():
    old = _beatmap([])
    del old["sections"]
    plan = plan_timeline(old, full_window(64.0), 3, resolve_style())
    assert {b.reason for b in plan.boundaries[1:-1]} <= {
        "drop",
        "section",
        "energy",
        "hold",
        "interval",
    }

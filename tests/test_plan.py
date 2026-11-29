import pytest

from vp.plan import (
    HOOK_MAX_OVERLAP,
    full_window,
    plan_timeline,
    preview_slice,
    select_hook,
    select_hooks,
    slice_plan,
)

STYLE = {"beats_per_cut": 8, "crossfade": 0.35}


def make_beatmap(duration: float = 60.0, bpm: float = 120.0, energy=None):
    beat = 60.0 / bpm
    count = int(duration / beat)
    beats = [round(i * beat, 4) for i in range(count)]
    if energy is None:
        energy = [0.5] * count
    return {
        "duration": duration,
        "tempo": bpm,
        "beats": beats,
        "downbeats": beats[::4],
        "beat_energy": energy,
    }


def test_full_plan_invariants():
    plan = plan_timeline(make_beatmap(), full_window(60.0), 3, STYLE)

    assert plan.duration == pytest.approx(60.0)
    times = [b.time for b in plan.boundaries]
    assert times[0] == 0.0
    assert times[-1] == pytest.approx(60.0)
    assert times == sorted(times)
    assert len(times) == len(set(times))

    offsets = [s.offset for s in plan.segments]
    assert offsets[0] == 0.0
    assert offsets == sorted(offsets)
    assert plan.segments[-1].offset + plan.segments[-1].duration == pytest.approx(60.0)

    min_seg = min(times[i + 1] - times[i] for i in range(len(times) - 1))
    assert plan.xfade <= min_seg * 0.4 + 1e-9


def test_image_indices_cycle():
    plan = plan_timeline(make_beatmap(), full_window(60.0), 3, STYLE)
    assert len(plan.segments) > 3
    assert [s.media_index for s in plan.segments] == [i % 3 for i in range(len(plan.segments))]


def test_explicit_cuts_are_used():
    plan = plan_timeline(make_beatmap(), full_window(60.0), 3, STYLE, {"cuts": [15, 5, 10]})
    assert plan.cut_times == pytest.approx([0.0, 5.0, 10.0, 15.0, 60.0])
    assert [b.reason for b in plan.boundaries] == [
        "start",
        "override",
        "override",
        "override",
        "end",
    ]


def test_high_energy_cuts_more_than_low():
    high = make_beatmap(energy=[1.0] * 120)
    low = make_beatmap(energy=[0.0] * 120)
    high_plan = plan_timeline(high, full_window(60.0), 3, STYLE)
    low_plan = plan_timeline(low, full_window(60.0), 3, STYLE)
    assert len(high_plan.segments) > len(low_plan.segments)


def test_section_boundary_detected():
    beatmap = make_beatmap(energy=[0.2] * 60 + [0.9] * 60)
    plan = plan_timeline(beatmap, full_window(60.0), 3, STYLE)
    near = [b for b in plan.boundaries if abs(b.time - 30.0) < 1.0]
    assert near, [b.time for b in plan.boundaries]
    assert near[0].reason in {"drop", "section"}


def test_short_window_single_segment():
    plan = plan_timeline(make_beatmap(), (10.0, 14.0), 3, STYLE)
    assert len(plan.segments) == 1
    assert plan.duration == pytest.approx(4.0)
    assert plan.boundaries[0].time == 0.0


def test_crossfade_clamped_to_shortest_segment():
    style = {"beats_per_cut": 2, "crossfade": 5.0}
    plan = plan_timeline(make_beatmap(energy=[1.0] * 120), full_window(60.0), 3, style)
    times = [b.time for b in plan.boundaries]
    min_seg = min(times[i + 1] - times[i] for i in range(len(times) - 1))
    assert plan.xfade == pytest.approx(min(5.0, min_seg * 0.4))


def test_zero_crossfade_gives_hard_cuts():
    style = {"beats_per_cut": 2, "crossfade": 0.0}
    plan = plan_timeline(make_beatmap(energy=[1.0] * 120), full_window(60.0), 3, style)
    assert plan.xfade == 0.0
    for current, following in zip(plan.segments, plan.segments[1:], strict=False):
        assert current.offset + current.duration == pytest.approx(following.offset)


def test_window_rebases_times():
    plan = plan_timeline(make_beatmap(), (10.0, 20.0), 3, STYLE)
    assert plan.boundaries[0].time == 0.0
    assert plan.boundaries[-1].time == pytest.approx(10.0)
    assert plan.duration == pytest.approx(10.0)


def hook(mode="auto", target=45.0, start=None, end=None, count=1):
    return {"mode": mode, "target": target, "start": start, "end": end, "count": count}


def test_select_hook_full_mode():
    assert select_hook(make_beatmap(duration=90), hook(mode="full")) == (0.0, 90.0)


def test_select_hook_short_track_returns_full():
    assert select_hook(make_beatmap(duration=20), hook()) == (0.0, 20.0)


def test_select_hook_manual():
    assert select_hook(make_beatmap(duration=90), hook(mode="manual", start=20, end=65)) == (
        20.0,
        65.0,
    )


def test_select_hook_manual_past_end_raises():
    with pytest.raises(ValueError, match="past the track"):
        select_hook(make_beatmap(duration=40), hook(mode="manual", start=10, end=50))


def test_select_hook_length_in_range():
    start, end = select_hook(make_beatmap(duration=120), hook())
    assert 30 <= end - start <= 60
    assert 0 <= start < end <= 120


def test_select_hook_prefers_high_energy():
    beatmap = make_beatmap(duration=80, energy=[0.1] * 80 + [0.9] * 80)
    start, end = select_hook(beatmap, hook(target=30))
    assert start >= 35
    assert end > 40


def test_select_hook_is_deterministic():
    beatmap = make_beatmap(duration=120)
    assert select_hook(beatmap, hook()) == select_hook(beatmap, hook())


def test_select_hook_end_snaps_to_downbeat():
    beatmap = make_beatmap(duration=120)
    _, end = select_hook(beatmap, hook(target=45))
    assert any(abs(d - end) < 1e-6 for d in beatmap["downbeats"])


def _overlap(a, b):
    shared = min(a.end, b.end) - max(a.start, b.start)
    return max(0.0, shared) / min(a.end - a.start, b.end - b.start)


def test_select_hooks_returns_count_without_heavy_overlap():
    beatmap = make_beatmap(duration=180, energy=[(i % 37) / 37 for i in range(360)])
    windows = select_hooks(beatmap, hook(count=3))
    assert len(windows) == 3
    for i, a in enumerate(windows):
        assert 30 <= a.end - a.start <= 60
        for b in windows[i + 1 :]:
            assert _overlap(a, b) <= HOOK_MAX_OVERLAP + 1e-9
    scores = [w.score for w in windows]
    assert scores == sorted(scores, reverse=True)


def test_select_hooks_first_window_ignores_count():
    """Asking for more hooks never moves hook 1 (existing `_hook` renders stay valid)."""
    beatmap = make_beatmap(duration=150, energy=[0.1] * 120 + [0.9] * 60 + [0.4] * 120)
    best = select_hook(beatmap, hook())
    for count in (1, 2, 3):
        assert select_hooks(beatmap, hook(count=count))[0].window == best


def test_select_hooks_short_track_yields_fewer():
    windows = select_hooks(make_beatmap(duration=70), hook(target=45, count=3))
    assert len(windows) == 1


def test_select_hooks_manual_and_full_are_single_and_unscored():
    beatmap = make_beatmap(duration=120)
    manual = select_hooks(beatmap, hook(mode="manual", start=10, end=50, count=3))
    assert [(w.window, w.score) for w in manual] == [((10.0, 50.0), None)]
    full = select_hooks(beatmap, hook(mode="full", count=3))
    assert [(w.window, w.score) for w in full] == [((0.0, 120.0), None)]


def test_slice_plan_preserves_cuts_and_images():
    plan = plan_timeline(
        make_beatmap(duration=10.0),
        full_window(10.0),
        3,
        STYLE,
        {"cuts": [2.0, 4.0, 6.0]},
    )
    sliced = slice_plan(plan, 1.0, 5.0, 3)
    assert sliced.duration == pytest.approx(4.0)
    assert [b.time for b in sliced.boundaries] == pytest.approx([0.0, 1.0, 3.0, 4.0])
    assert [s.media_index for s in sliced.segments] == [0, 1, 2]


def test_slice_plan_keeps_image_phase_mid_segment():
    plan = plan_timeline(
        make_beatmap(duration=10.0),
        full_window(10.0),
        3,
        STYLE,
        {"cuts": [2.0, 4.0, 6.0]},
    )
    sliced = slice_plan(plan, 3.0, 7.0, 3)
    assert [b.time for b in sliced.boundaries] == pytest.approx([0.0, 1.0, 3.0, 4.0])
    assert [s.media_index for s in sliced.segments] == [1, 2, 0]


def test_slice_plan_rejects_empty_slice():
    plan = plan_timeline(make_beatmap(duration=10.0), full_window(10.0), 3, STYLE)
    with pytest.raises(ValueError):
        slice_plan(plan, 5.0, 5.0, 3)


def test_preview_slice_starts_at_zero_when_cut_is_early():
    plan = plan_timeline(
        make_beatmap(duration=10.0),
        full_window(10.0),
        3,
        STYLE,
        {"cuts": [2.0]},
    )
    sliced = preview_slice(plan, 3, seconds=4.0)
    assert sliced.window[0] == 0.0
    assert sliced.window[1] == pytest.approx(4.0)
    assert any(0 < b.time < sliced.duration for b in sliced.boundaries)


def test_preview_slice_moves_before_late_cut():
    plan = plan_timeline(make_beatmap(duration=60.0, bpm=60.0), full_window(60.0), 3, STYLE)
    sliced = preview_slice(plan, 3, seconds=4.0, lead=1.5)
    assert sliced.window[0] == pytest.approx(6.5)
    assert sliced.window[1] == pytest.approx(10.5)
    assert any(0 < b.time < sliced.duration for b in sliced.boundaries)
    assert len(sliced.segments) >= 2


def test_preview_slice_handles_short_window():
    plan = plan_timeline(make_beatmap(duration=3.0), full_window(3.0), 3, STYLE)
    sliced = preview_slice(plan, 3, seconds=4.0)
    assert sliced.window[0] == 0.0
    assert sliced.window[1] == pytest.approx(3.0)


def _hit_beatmap():
    # 40 beats at 0.5 s; three stand out by energy x sharpness, two of them
    # 0.5 s apart so the gap rule must drop the weaker.
    beats = [i * 0.5 for i in range(40)]
    energy = [0.3] * 40
    novelty = [0.1] * 40
    for i, (e, n) in {8: (0.9, 0.9), 9: (0.8, 0.8), 30: (1.0, 1.0)}.items():
        energy[i], novelty[i] = e, n
    energy[20], novelty[20] = 0.6, 0.7
    return {"beats": beats, "beat_energy": energy, "onset_novelty": novelty, "duration": 20.0}


def test_big_hits_pick_loud_sharp_beats_spaced_apart():
    from vp.plan import big_hits

    hits = big_hits(_hit_beatmap(), 0.0, 20.0)
    assert hits == [4.0, 10.0, 15.0]  # beat 9 (4.5 s) loses to the stronger beat 8


def test_big_hits_cutoff_is_track_wide_so_windows_agree():
    from vp.plan import big_hits

    bm = _hit_beatmap()
    assert big_hits(bm, 9.0, 16.0) == [10.0, 15.0]
    assert big_hits(bm, 0.0, 4.0) == []  # half-open window


def test_big_hits_without_onset_data_is_empty():
    from vp.plan import big_hits

    assert big_hits({"beats": [0.0, 1.0], "beat_energy": [0.5, 0.9]}, 0.0, 2.0) == []
    assert (
        big_hits({"beats": [0.0, 1.0], "beat_energy": [0, 0], "onset_novelty": [0, 0]}, 0, 2) == []
    )


# --- Mixed image/video segments (#14) ---------------------------------------

MIXED = ["image", "video", "image", "image", "video"]


def test_count_and_all_image_kinds_plan_identically():
    beatmap = make_beatmap()
    by_count = plan_timeline(beatmap, full_window(60.0), 3, STYLE)
    by_kinds = plan_timeline(beatmap, full_window(60.0), ["image"] * 3, STYLE)
    assert by_count == by_kinds
    assert {s.kind for s in by_count.segments} == {"image"}


def test_mixed_segments_follow_the_media_sequence():
    plan = plan_timeline(make_beatmap(), full_window(60.0), MIXED, STYLE)
    assert len(plan.segments) > len(MIXED)  # wraps around the sequence
    for i, seg in enumerate(plan.segments):
        assert seg.media_index == i % len(MIXED)
        assert seg.kind == MIXED[seg.media_index]
    assert {s.kind for s in plan.segments} == {"image", "video"}


def test_mixed_media_does_not_change_cuts_or_crossfade():
    beatmap = make_beatmap()
    stills = plan_timeline(beatmap, full_window(60.0), len(MIXED), STYLE)
    mixed = plan_timeline(beatmap, full_window(60.0), MIXED, STYLE)
    assert mixed.boundaries == stills.boundaries
    assert mixed.xfade == stills.xfade
    assert [(s.offset, s.duration) for s in mixed.segments] == [
        (s.offset, s.duration) for s in stills.segments
    ]


def test_single_segment_takes_the_first_media_kind():
    plan = plan_timeline(make_beatmap(duration=1.0), full_window(1.0), ["video", "image"], STYLE)
    assert [(s.media_index, s.kind) for s in plan.segments] == [(0, "video")]


def test_slices_keep_the_media_phase_and_kinds():
    plan = plan_timeline(
        make_beatmap(duration=10.0),
        full_window(10.0),
        ["image", "video", "image"],
        STYLE,
        {"cuts": [2.0, 4.0, 6.0]},
    )
    sliced = slice_plan(plan, 3.0, 7.0, ["image", "video", "image"])
    assert [(s.media_index, s.kind) for s in sliced.segments] == [
        (1, "video"),
        (2, "image"),
        (0, "image"),
    ]
    preview = preview_slice(plan, ["image", "video", "image"], seconds=4.0)
    assert all(s.kind == ["image", "video", "image"][s.media_index] for s in preview.segments)


@pytest.mark.parametrize("media", [0, [], ["image", "gif"]])
def test_invalid_media_is_rejected(media):
    with pytest.raises(ValueError):
        plan_timeline(make_beatmap(), full_window(60.0), media, STYLE)

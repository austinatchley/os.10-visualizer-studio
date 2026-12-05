"""Pure timeline planning: section-paced cuts, hook windows, crossfade timing.

With `beatmap["sections"]` (#11, `vp/sections.py`) every section start is a cut
and the pace inside a section follows its label (`SECTION_PACE`). Without them
the older energy-threshold planner runs."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

IMAGE = "image"
VIDEO = "video"
MEDIA_KINDS = (IMAGE, VIDEO)


@dataclass(frozen=True)
class Boundary:
    time: float
    reason: str


@dataclass(frozen=True)
class Segment:
    """One visual on the timeline. `media_index` points into the track's media
    sequence (`Track.media`); `kind` says whether that source is a still or a
    video clip (#14)."""

    offset: float
    duration: float
    media_index: int
    kind: str = IMAGE
    transition: str = "fade"


Media = int | Sequence[str]


def media_kinds(media: Media) -> list[str]:
    """Normalize the planner's media argument: a count means that many stills,
    otherwise a sequence of kinds (`"image"` / `"video"`) in timeline order."""
    if isinstance(media, int):
        if media < 1:
            raise ValueError("image_count must be >= 1")
        return [IMAGE] * media
    kinds = list(media)
    if not kinds:
        raise ValueError("media must not be empty")
    bad = sorted({k for k in kinds if k not in MEDIA_KINDS})
    if bad:
        raise ValueError(f"unknown media kind(s): {', '.join(bad)}")
    return kinds


@dataclass(frozen=True)
class Plan:
    window: tuple[float, float]
    duration: float
    xfade: float
    boundaries: list[Boundary]
    segments: list[Segment]

    @property
    def cut_times(self) -> list[float]:
        return [b.time for b in self.boundaries]


HIT_QUANTILE = 0.9  # big hits: the top 10% of beats by energy x onset sharpness
HIT_MIN_GAP = 1.0  # seconds between punches; the stronger hit wins


def big_hits(beatmap: dict, start: float, end: float) -> list[float]:
    """Absolute times of the track's big hits in [start, end): beats that are
    both loud (`beat_energy`) and sharp (`onset_novelty`). The cutoff is taken
    over the whole track, so a hook window punches on the same hits as the full
    render. Stronger hits claim their spot first; none are closer than
    HIT_MIN_GAP."""
    beats = [float(b) for b in beatmap.get("beats") or []]
    energy_raw = beatmap.get("beat_energy") or []
    novelty_raw = beatmap.get("onset_novelty") or []
    n = min(len(beats), len(energy_raw), len(novelty_raw))
    if n == 0:
        return []
    energy = np.asarray(energy_raw[:n], float)
    novelty = np.asarray(novelty_raw[:n], float)
    strength = energy * novelty
    cutoff = float(np.quantile(strength, HIT_QUANTILE))
    if cutoff <= 0:
        return []
    kept: list[float] = []
    for i in sorted(range(n), key=lambda k: (-strength[k], beats[k])):
        if strength[i] < cutoff:
            break
        if all(abs(beats[i] - t) >= HIT_MIN_GAP for t in kept):
            kept.append(beats[i])
    return sorted(t for t in kept if start <= t < end)


def full_window(duration: float) -> tuple[float, float]:
    return (0.0, float(duration))


def _slice_window(beatmap: dict, window: tuple[float, float]):
    start, end = window
    beats = beatmap.get("beats") or []
    energy = beatmap.get("beat_energy") or []
    rel_beats: list[float] = []
    rel_energy: list[float] = []
    for i, b in enumerate(beats):
        if b < start or b > end:
            continue
        rel_beats.append(float(b) - start)
        rel_energy.append(float(energy[i]) if i < len(energy) else 0.5)
    return rel_beats, rel_energy


def _downbeats(beatmap: dict, window: tuple[float, float], rel_beats: list[float]) -> list[float]:
    start, end = window
    raw = beatmap.get("downbeats") or []
    if raw:
        return [float(b) - start for b in raw if start <= b <= end]
    return rel_beats[::4]


def _section_cuts(
    rel_beats: list[float], rel_energy: list[float], threshold: float = 0.2
) -> list[tuple[float, str]]:
    n = len(rel_beats)
    if n < 8:
        return []

    bars = [sum(rel_energy[i : i + 4]) / len(rel_energy[i : i + 4]) for i in range(0, n - 3, 4)]
    cuts: list[tuple[float, str]] = []
    for bar in range(1, len(bars)):
        delta = bars[bar] - bars[bar - 1]
        if abs(delta) >= threshold:
            reason = "drop" if delta > 0 else "section"
            cuts.append((rel_beats[bar * 4], reason))
    return cuts


# Cut pace per section label, as a multiple of `beats_per_cut` (#11).
SECTION_PACE = {
    "intro": 2.0,
    "verse": 1.0,
    "build": 1.0,
    "drop": 0.5,
    "breakdown": 2.0,
    "outro": 2.0,
}


LOUD_PACE = 0.8  # section energy at which any label cuts at drop pace


def section_pace(label: str, base: int, energy: float = 0.0) -> int:
    """Beats between cuts inside a section: by label, and at drop pace for any
    section near the track's peak loudness (a beat that is loud throughout has
    no drop, but still wants drop-speed cuts)."""
    factor = SECTION_PACE["drop"] if energy >= LOUD_PACE else SECTION_PACE.get(label, 1.0)
    return max(2, round(base * factor))


def window_sections(
    beatmap: dict, window: tuple[float, float]
) -> list[tuple[float, float, str, float]]:
    """The beatmap's sections that overlap `window`, clipped, window-relative:
    (start, end, label, energy)."""
    start, end = window
    out = []
    for sec in beatmap.get("sections") or []:
        a, b = max(float(sec["start"]), start), min(float(sec["end"]), end)
        if b > a:
            out.append((a - start, b - start, str(sec["label"]), float(sec.get("energy", 0))))
    return out


def _sectioned_cuts(
    rel_beats: list[float], sections: list[tuple[float, float, str, float]], base: int
) -> list[tuple[float, int, str]]:
    """A cut on every section start (priority 0, reason = its label), then cuts
    every `section_pace` beats counted from it (priority 1, "pace")."""
    cuts: list[tuple[float, int, str]] = []
    for a, b, name, energy in sections:
        if a > 0:
            cuts.append((a, 0, name))
        inside = [t for t in rel_beats if a - 0.05 <= t < b - 0.05]
        step = section_pace(name, base, energy)
        # Leave room before the next section's cut, which must win.
        cuts += [(t, 1, "pace") for t in inside[step::step] if t <= b - 1.0]
    return cuts


def _adaptive_cuts(
    rel_beats: list[float], rel_energy: list[float], base: int
) -> list[tuple[float, str]]:
    n = len(rel_beats)
    if n < 2:
        return []

    cuts: list[tuple[float, str]] = []
    current = 0
    while current < n - 1:
        energy = rel_energy[current] if current < len(rel_energy) else 0.5
        if energy >= 0.70:
            step, reason = max(2, base // 2), "energy"
        elif energy <= 0.35:
            step, reason = base * 2, "hold"
        else:
            step, reason = base, "interval"
        nxt = current + step
        if nxt >= n:
            break
        cuts.append((rel_beats[nxt], reason))
        current = nxt
    return cuts


def _snap(time: float, candidates: list[float], tolerance: float) -> float:
    if not candidates:
        return time
    nearest = min(candidates, key=lambda c: abs(c - time))
    return nearest if abs(nearest - time) <= tolerance else time


def _finalize(
    candidates: list[tuple[float, int, str]],
    duration: float,
    min_first: float = 1.2,
    min_last: float = 1.5,
    min_gap: float = 1.0,
) -> list[Boundary]:
    accepted: list[tuple[float, str]] = []
    for time, _, reason in sorted(candidates):
        if time <= 0 or time >= duration:
            continue
        if not accepted and time < min_first:
            continue
        if time > duration - min_last:
            continue
        if accepted and time - accepted[-1][0] < min_gap:
            continue
        accepted.append((time, reason))

    return (
        [Boundary(0.0, "start")]
        + [Boundary(time, reason) for time, reason in accepted]
        + [Boundary(duration, "end")]
    )


def _build_segments(
    boundaries: list[Boundary],
    xfade: float,
    kinds: list[str],
    duration: float,
    image_offset: int = 0,
) -> tuple[list[Segment], float]:
    times = [b.time for b in boundaries]
    n = len(times) - 1

    def seg(offset: float, length: float, i: int) -> Segment:
        index = (i + image_offset) % len(kinds)
        return Segment(offset, length, index, kinds[index])

    if n <= 1:
        return [seg(0.0, duration, 0)], 0.0

    if xfade <= 0:
        segments = [seg(times[i], times[i + 1] - times[i], i) for i in range(n)]
        return segments, 0.0

    min_seg = min(times[i + 1] - times[i] for i in range(n))
    xfade = min(xfade, min_seg * 0.4)
    if xfade < 0.01:
        return _build_segments(boundaries, 0.0, kinds, duration, image_offset)

    slack = 0.10
    segments: list[Segment] = []
    for i in range(n):
        offset = 0.0 if i == 0 else times[i] - xfade
        if i == n - 1:
            seg_duration = duration - offset
        else:
            seg_duration = (times[i + 1] - times[i]) + xfade + slack
        segments.append(seg(offset, max(seg_duration, xfade + slack), i))
    return segments, xfade


def plan_timeline(
    beatmap: dict,
    window: tuple[float, float],
    media: Media,
    style: dict,
    overrides: dict | None = None,
) -> Plan:
    """Plan cuts for `window` and assign media to the segments in order.

    `media` is a still count, or the track's media kinds in timeline order
    (`media_kinds`); segment `i` gets entry `i % len(media)`."""
    start, end = window
    duration = float(end) - float(start)
    if duration <= 0:
        raise ValueError(f"invalid window: {window}")
    kinds = media_kinds(media)

    base = int(style["beats_per_cut"])
    overrides = overrides or {}
    explicit = overrides.get("cuts")

    if explicit:
        times = sorted(float(t) - start for t in explicit if start < float(t) < end)
        candidates = [(t, 0, "override") for t in times]
        boundaries = _finalize(candidates, duration, min_first=0.0, min_last=0.0, min_gap=0.1)
    else:
        rel_beats, rel_energy = _slice_window(beatmap, window)
        if len(rel_beats) >= 2:
            downbeats = _downbeats(beatmap, window, rel_beats)
            intervals = np.diff(rel_beats)
            tolerance = 0.25 * float(np.median(intervals))
            sections = window_sections(beatmap, window)
            if sections:
                candidates = [
                    (t if prio == 0 else _snap(t, downbeats, tolerance), prio, reason)
                    for t, prio, reason in _sectioned_cuts(rel_beats, sections, base)
                ]
            else:  # a beatmap from before section detection (or a hand-made one)
                candidates = [
                    (time, 0, reason) for time, reason in _section_cuts(rel_beats, rel_energy)
                ]
                candidates += [
                    (_snap(time, downbeats, tolerance), 1, reason)
                    for time, reason in _adaptive_cuts(rel_beats, rel_energy, base)
                ]
        else:
            tempo = float(beatmap.get("tempo") or 0.0)
            interval = base * 60.0 / tempo if tempo > 0 else 4.0
            candidates = [
                (float(t), 1, "interval") for t in np.arange(interval, duration, interval)
            ]
        boundaries = _finalize(candidates, duration)

    segments, xfade = _build_segments(boundaries, float(style["crossfade"]), kinds, duration)
    return Plan(
        window=(float(start), float(end)),
        duration=duration,
        xfade=xfade,
        boundaries=boundaries,
        segments=segments,
    )


def _mean_in(values: list, times: list, start: float, end: float) -> float:
    samples = [float(v) for t, v in zip(times, values, strict=False) if start <= t < end]
    return sum(samples) / len(samples) if samples else 0.0


def _index_of(values: list[float], target: float) -> int | None:
    for i, value in enumerate(values):
        if abs(value - target) < 1e-6:
            return i
    return None


HOOK_MAX_OVERLAP = 0.25  # extra hooks may share at most this fraction of the shorter window


@dataclass(frozen=True)
class HookWindow:
    start: float
    end: float
    score: float | None = None  # None for manual/full windows (nothing was scored)

    @property
    def window(self) -> tuple[float, float]:
        return (self.start, self.end)


def _overlap_fraction(a: tuple[float, float], b: tuple[float, float]) -> float:
    shared = min(a[1], b[1]) - max(a[0], b[0])
    shorter = min(a[1] - a[0], b[1] - b[0])
    return max(0.0, shared) / shorter if shorter > 0 else 1.0


def select_hooks(beatmap: dict, hook: dict) -> list[HookWindow]:
    """Choose up to `hook["count"]` short-form windows, best first (#52).

    Auto mode scores every downbeat-aligned candidate and keeps the best ones
    greedily, skipping any that overlap an already chosen window by more than
    HOOK_MAX_OVERLAP. The first window is always the single best one, whatever
    the count, so asking for more hooks never moves hook 1. Manual and full
    windows are single by definition; a short track may yield fewer windows
    than asked for."""
    duration = float(beatmap.get("duration") or 0.0)
    mode = hook.get("mode", "auto")

    if mode == "full":
        return [HookWindow(0.0, duration)]

    if mode == "manual":
        start = float(hook["start"])
        end = float(hook["end"])
        if start < 0 or end <= start:
            raise ValueError("hook must satisfy 0 <= start < end")
        if end > duration + 1e-6:
            raise ValueError(f"hook end {end:.2f}s is past the track ({duration:.2f}s)")
        return [HookWindow(start, end)]

    target = min(float(hook.get("target", 45.0)), duration)
    if duration <= 0 or target >= duration - 1e-6:
        return [HookWindow(0.0, duration)]

    beats = [float(b) for b in beatmap.get("beats") or []]
    if not beats:
        return [HookWindow(0.0, target)]

    count = max(1, int(hook.get("count", 1)))
    downbeats = [float(b) for b in beatmap.get("downbeats") or beats[::4]]
    intervals = np.diff(beats)
    tolerance = 2.0 * float(np.median(intervals)) if len(intervals) else 1.0

    chosen: list[HookWindow] = []
    for score, start in _score_hook_starts(beatmap, beats, downbeats, duration, target):
        window = _hook_end(start, target, duration, downbeats, tolerance)
        if any(_overlap_fraction(window, c.window) > HOOK_MAX_OVERLAP + 1e-9 for c in chosen):
            continue
        chosen.append(HookWindow(window[0], window[1], round(score, 4)))
        if len(chosen) == count:
            break
    return chosen


def _score_hook_starts(
    beatmap: dict, beats: list[float], downbeats: list[float], duration: float, target: float
) -> list[tuple[float, float]]:
    """(score, start) for every candidate start, best first; ties go to the
    earlier start."""
    energy = list(beatmap.get("beat_energy") or [])
    novelty = list(beatmap.get("onset_novelty") or [])
    bar_energy = list(beatmap.get("bar_energy") or [])

    starts = [d for d in downbeats if d + target <= duration + 1e-6]
    if not starts:
        starts = [0.0]

    max_energy_time = None
    if energy:
        limit = min(len(energy), len(beats))
        index = max(range(limit), key=lambda i: energy[i])
        max_energy_time = beats[index]

    scored: list[tuple[float, float]] = []
    for start in starts:
        end = start + target
        score = _mean_in(energy, beats, start, end)
        score += 0.5 * _mean_in(novelty, beats, start, end)

        bar_index = _index_of(downbeats, start)
        if bar_index is not None:
            if 0 < bar_index < len(bar_energy):
                score += 0.5 * max(0.0, bar_energy[bar_index] - bar_energy[bar_index - 1])
            if bar_index % 4 == 0:
                score += 0.1

        if max_energy_time is not None and start <= max_energy_time < end:
            score += 0.3
        if start < 0.08 * duration:
            score -= 0.15
        scored.append((score, float(start)))

    # Best first; near-equal scores (float noise) go to the earlier start, as the
    # single-hook selector always did.
    return sorted(scored, key=lambda item: (-round(item[0], 9), item[1]))


def _hook_end(
    start: float, target: float, duration: float, downbeats: list[float], tolerance: float
) -> tuple[float, float]:
    """End the window on the downbeat nearest `start + target` when that keeps
    it inside 30-60 s."""
    ideal_end = start + target
    end = min(duration, ideal_end)
    near = min(downbeats, key=lambda d: abs(d - ideal_end))
    if abs(near - ideal_end) <= tolerance and 30.0 - 1e-6 <= near - start <= 60.0 + 1e-6:
        end = min(duration, near)
    return (start, float(end))


def select_hook(beatmap: dict, hook: dict) -> tuple[float, float]:
    """The best short-form window for vertical/square exports."""
    return select_hooks(beatmap, hook)[0].window


PREVIEW_LEAD = 1.5


def _segment_index_at(plan: Plan, rel_time: float) -> int:
    for i in range(len(plan.boundaries) - 1):
        if plan.boundaries[i].time <= rel_time < plan.boundaries[i + 1].time:
            return i
    return max(0, len(plan.boundaries) - 2)


def slice_plan(plan: Plan, start: float, end: float, media: Media) -> Plan:
    """Cut a sub-window out of an existing plan without re-planning cuts."""
    start = max(plan.window[0], float(start))
    end = min(plan.window[1], float(end))
    if end <= start:
        raise ValueError(f"invalid slice: {(start, end)}")
    kinds = media_kinds(media)

    rel_start = start - plan.window[0]
    rel_end = end - plan.window[0]
    duration = end - start

    image_offset = _segment_index_at(plan, rel_start)
    inside = [boundary for boundary in plan.boundaries if rel_start < boundary.time < rel_end]
    boundaries = (
        [Boundary(0.0, "start")]
        + [Boundary(b.time - rel_start, b.reason) for b in inside]
        + [Boundary(duration, "end")]
    )
    segments, xfade = _build_segments(boundaries, plan.xfade, kinds, duration, image_offset)
    return Plan(
        window=(start, end),
        duration=duration,
        xfade=xfade,
        boundaries=boundaries,
        segments=segments,
    )


def preview_slice(
    plan: Plan,
    media: Media,
    seconds: float = 4.0,
    lead: float = PREVIEW_LEAD,
) -> Plan:
    """Pick a short slice that contains at least one cut when possible.

    Starts at the beginning if the first cut is already inside the preview;
    otherwise starts shortly before the first cut so a transition is visible.
    """
    window_start, window_end = plan.window
    total = window_end - window_start
    cuts = [b.time for b in plan.boundaries[1:-1]]

    if not cuts:
        start_rel = 0.0
    else:
        first_cut = cuts[0]
        if first_cut <= seconds - 0.5:
            start_rel = 0.0
        else:
            start_rel = max(0.0, first_cut - min(lead, seconds / 2))
        start_rel = max(0.0, min(start_rel, max(0.0, total - seconds)))

    end_rel = min(total, start_rel + seconds)
    return slice_plan(
        plan,
        window_start + start_rel,
        window_start + end_rel,
        media,
    )

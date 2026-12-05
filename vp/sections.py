"""Section detection (#11): where a beat changes, and what each part is.

Pure numpy over beat-synchronous features (`analyze.py` computes them):

1. Self-similarity of per-beat timbre + harmony + loudness, and Foote novelty
   (a checkerboard kernel slid along its diagonal). Peaks are the beats where
   the music before and after differ most.
2. Boundaries: novelty peaks at least `MIN_GAP` seconds apart, away from the
   track's edges. Kernel and gap are in seconds, so a 2x tempo reading gives
   the same sections.
3. Labels from loudness relative to the loudest section: a `drop` is loud and
   entered by a jump (or continues one), a `breakdown` falls away after a drop,
   a `build` sits right before a jump into a drop, plus `intro`, `outro` and
   `verse` for the rest. Phrase-length sections stay separate even when their
   labels repeat, because each boundary is a good cut point.

Deterministic: no clustering, no randomness.
"""

from __future__ import annotations

import numpy as np

KERNEL_SECONDS = 8.0  # half-width of the novelty kernel: about 4 bars at 120 BPM
MIN_GAP = 6.0  # seconds between boundaries; a 4-bar breakdown at 140 BPM is 6.9 s
PEAK_THRESHOLD = 0.25  # of the strongest interior novelty peak
LOUD = 0.8  # of the loudest section's energy: drop territory
JUMP = 0.12  # energy step that makes a change a drop, build or breakdown
LABELS = ("intro", "verse", "build", "drop", "breakdown", "outro")


def novelty(features: np.ndarray, half: int) -> np.ndarray:
    """Foote novelty per row of `features` (beats x dims), scaled to 0..1.

    Scaled by the interior maximum: the silence-to-music change at the very
    start (and the fade at the end) would otherwise dwarf every real boundary."""
    n = len(features)
    if n < 4:
        return np.zeros(n)
    half = max(2, min(half, n // 2))
    x = features / (np.linalg.norm(features, axis=1, keepdims=True) + 1e-9)
    sim = x @ x.T
    taper = np.exp(-0.5 * np.linspace(-2.0, 2.0, 2 * half) ** 2)
    kernel = np.outer(taper, taper) * np.kron([[1, -1], [-1, 1]], np.ones((half, half)))
    padded = np.pad(sim, half, mode="edge")
    curve = np.array(
        [np.sum(padded[i : i + 2 * half, i : i + 2 * half] * kernel) for i in range(n)]
    )
    curve = np.maximum(curve, 0.0)
    inner = curve[half:-half] if n > 2 * half + 4 else curve
    return np.clip(curve / (inner.max() or 1.0), 0.0, 1.0)


def _peaks(curve: np.ndarray, gap: int, threshold: float) -> list[int]:
    picked: list[int] = []
    for i in range(1, len(curve) - 1):
        lo, hi = max(0, i - gap // 2), min(len(curve), i + gap // 2 + 1)
        if curve[i] >= threshold and curve[i] == curve[lo:hi].max():
            if not picked or i - picked[-1] >= gap:
                picked.append(i)
    return picked


def boundaries(features: np.ndarray, beats: list[float], duration: float) -> list[float]:
    """Section start times (seconds), excluding 0.

    `features` row `i` covers the beat interval [beats[i-1], beats[i]) (librosa's
    beat-sync layout: row 0 is before the first beat), so a change at row `i`
    starts on beat `i-1`."""
    if len(beats) < 8:
        return []
    period = float(np.median(np.diff(beats)))
    curve = novelty(features, max(4, round(KERNEL_SECONDS / period)))
    rows = _peaks(curve, max(4, round(MIN_GAP / period)), PEAK_THRESHOLD)
    times = [float(beats[i - 1]) for i in rows if 1 <= i <= len(beats)]
    return [t for t in times if MIN_GAP / 2 <= t <= duration - MIN_GAP / 2]


def label(energies: list[float]) -> list[str]:
    """One label per section from its mean energy (any scale)."""
    top = max(energies, default=0.0) or 1.0
    e = [x / top for x in energies]
    n = len(e)
    out: list[str] = []
    for i, level in enumerate(e):
        loud = level >= LOUD
        prev = e[i - 1] if i else None
        if loud and prev is not None and (level - prev >= JUMP or out[-1] == "drop"):
            name = "drop"
        elif i == 0:
            name = "intro"
        elif i == n - 1 and not loud:
            name = "outro"
        elif "drop" in out and prev is not None and level <= prev - JUMP:
            name = "breakdown"
        elif i + 1 < n and e[i + 1] >= LOUD and e[i + 1] - level >= JUMP:
            name = "build"
        elif out and out[-1] == "breakdown" and not loud:
            name = "breakdown"
        else:
            name = "verse"
        out.append(name)
    return out


def detect(
    features: np.ndarray,
    beats: list[float],
    duration: float,
    energy_times: np.ndarray,
    energy: np.ndarray,
) -> list[dict]:
    """Sections covering 0..duration: [{start, end, label, energy}], energy 0..1
    relative to the loudest section."""
    starts = [0.0, *boundaries(features, beats, duration)]
    ends = [*starts[1:], duration]
    levels = []
    for a, b in zip(starts, ends, strict=True):
        inside = energy[(energy_times >= a) & (energy_times < b)]
        levels.append(float(inside.mean()) if inside.size else 0.0)
    top = max(levels, default=0.0) or 1.0
    return [
        {"start": round(a, 4), "end": round(b, 4), "label": name, "energy": round(lv / top, 3)}
        for a, b, name, lv in zip(starts, ends, label(levels), levels, strict=True)
    ]

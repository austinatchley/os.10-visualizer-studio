"""Video clip checks: decode-probe clips and drop the broken ones (#14).

A clip that ffmpeg cannot decode must not fail the whole render. `playable`
returns the track with such clips removed from its timeline, so the stills
around them take their segments, and warns once per broken file.
"""

from __future__ import annotations

import subprocess
import threading
import warnings
from dataclasses import replace
from pathlib import Path

from .plan import VIDEO

PROBE_TIMEOUT = 30.0

# (resolved path, size, mtime_ns) -> error message, or None when the clip is fine.
# Batch and studio renders check the same clips for every aspect; probe once.
_cache: dict[tuple, str | None] = {}
_warned: set[tuple] = set()  # one warning per broken file per process
_lock = threading.Lock()


def _identity(path: Path) -> tuple:
    stat = path.stat()
    return (str(path.resolve()), stat.st_size, stat.st_mtime_ns)


def _decode_error(path: Path) -> str | None:
    """Decode the first video frame; return ffmpeg's complaint, or None if it worked."""
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-nostdin",
        "-v",
        "error",
        "-i",
        str(path),
        "-map",
        "0:v:0",
        "-frames:v",
        "1",
        "-f",
        "null",
        "-",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=PROBE_TIMEOUT)
    except subprocess.TimeoutExpired:
        return "timed out decoding the first frame"
    if proc.returncode != 0:
        lines = (proc.stderr or "").strip().splitlines()
        return lines[-1] if lines else f"ffmpeg exit {proc.returncode}"
    return None


def clip_error(path: Path) -> str | None:
    """Why `path` cannot be used as a clip, or None when it decodes."""
    path = Path(path)
    try:
        key = _identity(path)
    except FileNotFoundError:
        return "file not found"
    with _lock:
        if key in _cache:
            return _cache[key]
    error = _decode_error(path)
    with _lock:
        _cache[key] = error
    return error


def _warn_once(path: Path, error: str) -> None:
    try:
        key = _identity(path)
    except FileNotFoundError:
        key = (str(path), None, None)
    with _lock:
        if key in _warned:
            return
        _warned.add(key)
    warnings.warn(
        f"skipping clip {path.name} (cannot decode: {error}); using images instead",
        UserWarning,
        stacklevel=3,
    )


def playable(track):
    """The track with every undecodable clip removed from its timeline.

    Returns `track` itself when nothing is dropped. If every timeline entry was a
    broken clip, the timeline is cleared so the render falls back to the stills."""
    timeline = list(track.timeline)
    if not timeline:
        return track
    kinds = track.media_kinds
    bad: set[Path] = set()
    for path, kind in zip(timeline, kinds, strict=True):
        if kind == VIDEO and path not in bad:
            error = clip_error(path)
            if error:
                bad.add(path)
                _warn_once(path, error)
    if not bad:
        return track
    kept = [p for p in timeline if p not in bad]
    return replace(track, clips=[c for c in track.clips if c not in bad], timeline=kept)

"""Posting kit (#53): what you need to post a render, written beside it.

For every rendered variant, a thumbnail grabbed from the video itself (so it shows
the full look: footage, spectrum, readouts, title), and per track a `post.json`
(machine-readable) and `post.txt` (copy-paste) with the title, description, and
hashtags. The text comes from the beatmap (BPM, key) and the track's metadata,
shaped by an optional `post` section in `track.json`.

Thumbnails are JPEG: YouTube caps custom thumbnails at 2 MB, and a busy, grainy
1280x720 frame can exceed that as PNG.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

from .clips import playable
from .plan import Plan
from .render import plan_for

DEFAULT_TAGS = ("newmusic", "instrumental", "beats")  # sharing, not selling
DEFAULT_TITLE = "{artist} - {title}"  # the " - " drops with no artist
DEFAULT_DESCRIPTION = "{title}\nprod. {artist}\n{handle}"
THUMB_SIZES = {
    "horizontal": (1280, 720),  # YouTube custom thumbnail
    "vertical": (1080, 1920),  # Reels / Shorts cover
    "square": (1080, 1080),  # feed cover
}
THUMB_QUALITY = 3  # ffmpeg mjpeg -q:v (2 is best, 31 worst)
EDGE_GUARD = 0.5  # seconds kept clear of the start/end fades
PLACEHOLDER = re.compile(r"\{(\w+)\}")
DANGLING = re.compile(r"^\s*[·|•,/–—-]\s*|\s*[·|•,/–—-]\s*$")  # separator at a line end


def fill(template: str, values: dict) -> str:
    """Substitute `{name}` placeholders. A line whose placeholders are all empty
    is dropped (no dangling `prod. ` when there is no artist), and a separator
    left hanging by an empty value is trimmed (`99 BPM · ` → `99 BPM`). Lines
    that were blank in the template stay, so paragraphs survive. Unknown names
    are left as typed."""
    lines = []
    for line in template.split("\n"):
        names = PLACEHOLDER.findall(line)
        empty = [n for n in names if n in values and not values[n]]
        if names and len(empty) == len(names):
            continue
        line = PLACEHOLDER.sub(lambda m: str(values.get(m[1], m[0]) or ""), line)
        if empty:
            line = DANGLING.sub("", line)
        lines.append(line.rstrip())
    return "\n".join(lines).strip()


def hashtag(text: str | None) -> str | None:
    """`#` plus the text's letters and digits, lowercased (`So Be It` → `#sobeit`)."""
    word = re.sub(r"[^0-9a-z]", "", (text or "").lower())
    return f"#{word}" if word else None


def post_values(track, beatmap: dict) -> dict:
    tempo = float(beatmap.get("tempo") or 0.0)
    key = beatmap.get("key") or {}
    return {
        "title": track.title,
        "artist": track.artist or "",
        "handle": track.handle or "",
        "bpm": f"{tempo:.0f}" if tempo > 0 else "",
        "key": key.get("name", ""),
    }


def post_text(track, beatmap: dict) -> dict:
    """Title, description, and hashtags for a track."""
    post = getattr(track, "post", None) or {}
    values = post_values(track, beatmap)
    title = fill(post.get("title") or DEFAULT_TITLE, values)
    description = fill(post.get("description") or DEFAULT_DESCRIPTION, values)

    generic = post.get("tags")
    candidates = [
        hashtag(track.title),
        hashtag(track.artist),
        *(hashtag(t) for t in (DEFAULT_TAGS if generic is None else generic)),
    ]
    tags = list(dict.fromkeys(t for t in candidates if t))
    return {
        "title": title,
        "artist": track.artist,
        "handle": track.handle,
        "bpm": round(float(beatmap.get("tempo") or 0.0), 1) or None,
        "key": values["key"] or None,
        "description": description,
        "tags": tags,
    }


def thumbnail_time(plan: Plan, beatmap: dict, style: dict) -> float:
    """Window-relative time of the thumbnail frame: the loudest beat that sits
    clear of every crossfade and of the start/end fades, so the frame is one
    image at full brightness with the spectrum up. Falls back to mid-clip."""
    start = plan.window[0]
    lo = float(style["fade_in"]) + EDGE_GUARD
    hi = plan.duration - float(style["fade_out"]) - EDGE_GUARD
    cuts = [b.time for b in plan.boundaries[1:-1]]
    best: tuple[float, float] | None = None
    energy = beatmap.get("beat_energy") or []
    for beat, level in zip(beatmap.get("beats") or [], energy, strict=False):
        t = float(beat) - start
        if not lo <= t <= hi:
            continue
        if any(cut - plan.xfade - 0.05 <= t <= cut + 0.05 for cut in cuts):
            continue
        if best is None or level > best[1]:
            best = (t, float(level))
    if best is None:
        return max(0.0, plan.duration / 2)
    return best[0]


def thumbnail_path(video: Path) -> Path:
    return video.with_suffix(".jpg")


def write_thumbnail(video: Path, at: float, size: tuple[int, int]) -> Path:
    """Grab one frame of `video` at `at` seconds, scaled to `size`. Skipped when
    the thumbnail is already newer than the video."""
    out = thumbnail_path(video)
    if out.exists() and out.stat().st_mtime >= video.stat().st_mtime:
        return out
    tmp = out.with_name(out.stem + ".tmp.jpg")
    width, height = size
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-ss",
        f"{at:.3f}",
        "-i",
        str(video),
        "-frames:v",
        "1",
        "-vf",
        f"scale={width}:{height}:flags=lanczos",
        "-q:v",
        str(THUMB_QUALITY),
        str(tmp),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0 or not tmp.exists():
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"thumbnail failed for {video.name}: {result.stderr.strip()}")
    os.replace(tmp, out)
    return out


def _write_if_changed(path: Path, text: str) -> None:
    if path.exists() and path.read_text() == text:
        return
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text)
    os.replace(tmp, path)


def kit_videos(variants) -> list[dict]:
    """The rendered videos among `variants` (file exists) and their thumbnails
    (None until the kit has made one), for listing without writing anything."""
    videos = []
    for variant in variants:
        if not variant.path.exists():
            continue
        thumb = thumbnail_path(variant.path)
        videos.append(
            {
                "aspect": variant.aspect.label,
                "file": variant.path.name,
                "thumbnail": thumb.name if thumb.exists() else None,
                "hook": variant.hook_index if variant.is_hook else None,
            }
        )
    return videos


def format_post_txt(text: dict) -> str:
    parts = [text["title"], text["description"], " ".join(text["tags"])]
    return "\n\n".join(p for p in parts if p) + "\n"


def write_post_kit(track, beatmap: dict, variants) -> list[Path]:
    """Write thumbnails for the variants whose video exists, then the track's
    `post.json` and `post.txt` beside them. Returns the files written or kept,
    thumbnails first; nothing when no variant has been rendered."""
    track = playable(track)  # the timeline the render used, so the cuts match
    videos = []
    files: list[Path] = []
    out_dir: Path | None = None
    for variant in variants:
        if not variant.path.exists():
            continue
        out_dir = variant.path.parent
        plan = plan_for(track, beatmap, variant.window)
        at = thumbnail_time(plan, beatmap, track.style)
        thumb = write_thumbnail(variant.path, at, THUMB_SIZES[variant.aspect.key])
        files.append(thumb)
        videos.append(
            {
                "aspect": variant.aspect.label,
                "file": variant.path.name,
                "thumbnail": thumb.name,
                "thumbnail_at": round(plan.window[0] + at, 3),
                "start": round(variant.window[0], 3),
                "end": round(variant.window[1], 3),
                "hook": variant.hook_index if variant.is_hook else None,
            }
        )
    if out_dir is None:
        return files

    text = post_text(track, beatmap)
    data = {"track": track.id, **text, "videos": videos}
    json_path = out_dir / f"{track.id}_post.json"
    txt_path = out_dir / f"{track.id}_post.txt"
    _write_if_changed(json_path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    _write_if_changed(txt_path, format_post_txt(text))
    return [*files, json_path, txt_path]

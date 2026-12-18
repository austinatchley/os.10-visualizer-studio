"""Idempotency helpers shared by the CLI and the web UI (issue #40).

A render is skipped only when its *fingerprint* matches the one recorded in the
sidecar written next to the output after the last successful render. The
fingerprint covers everything that determines the output bytes: the resolved
style (after preset resolution), HUD text, aspect, window, preview
flag, cut overrides, the beatmap, the identity of every input file (audio,
images, texture, fonts), and the renderer version.

Bump `RENDER_VERSION` whenever a code change alters rendered output for the same
inputs (filter graph, encoder settings, HUD layout, planner behavior) so stale
outputs are re-rendered.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from . import __version__
from .artcolor import apply_art_accent
from .config import DEFAULT_STYLE
from .fonts import READOUT_FONT, resolve_face, style_faces
from .readouts import wants_readouts
from .textures import DEFAULT_TEXTURES_DIR, resolve_texture

RENDER_VERSION = 10  # 10: #140 sampler player layout, eased knobs; 9: #108 planar-RGB overlays
SIDECAR_SUFFIX = ".vp.json"


def sidecar_path(output: Path) -> Path:
    output = Path(output)
    return output.with_name(output.name + SIDECAR_SUFFIX)


def _file_identity(path: Path | None) -> list | None:
    """Cheap identity for an input file: resolved path, size, and mtime (ns)."""
    if path is None:
        return None
    path = Path(path)
    try:
        stat = path.stat()
    except FileNotFoundError:
        return [str(path), None, None]
    return [str(path.resolve()), stat.st_size, stat.st_mtime_ns]


def _font_files(style: dict) -> list[Path | None]:
    if style.get("look") == "sampler":
        from .sampler import LABEL_FONT, SEGMENT_FONT, TEXT_FONT

        return [SEGMENT_FONT.path, LABEL_FONT.path, TEXT_FONT.path]
    title, meta = style_faces(style)
    faces = [title.path, meta.path]
    if style["watermark"]:
        faces.append(resolve_face(style["watermark_font"]).path)
    if wants_readouts(style) or (style["spectrum"] and style["show_notes"]):
        faces.append(resolve_face(READOUT_FONT).path)
    return faces


def render_fingerprint(
    track,
    aspect,
    beatmap: dict,
    window: tuple[float, float],
    preview: bool = False,
    textures_dir: str | Path = DEFAULT_TEXTURES_DIR,
) -> str:
    """Stable sha256 of everything that determines a render's output."""
    style = apply_art_accent(track).style
    # `fit` (#115), `look` (#136) and `accent_from_art` (#148) arrived after renders
    # existed; leaving their defaults out keeps every existing render's fingerprint
    # (and sidecar) valid. With `accent_from_art` on, the art's color is in
    # `accent_color` (as `render` draws it), so the fingerprint follows the art.
    late = ("fit", "look", "accent_from_art")
    style = {k: v for k, v in style.items() if k not in late or v != DEFAULT_STYLE[k]}
    payload = {
        "render_version": RENDER_VERSION,
        "vp_version": __version__,
        "aspect": [aspect.key, aspect.width, aspect.height],
        "window": [round(float(window[0]), 4), round(float(window[1]), 4)],
        "preview": bool(preview),
        "style": style,
        # `album` (#140) joins only when set, so older fingerprints stay valid.
        "hud": [track.title, track.artist, track.handle]
        + ([track.album] if getattr(track, "album", None) else []),
        "cuts": (track.overrides or {}).get("cuts"),
        "beatmap": beatmap,
        "inputs": {
            "audio": _file_identity(track.audio),
            "images": [_file_identity(p) for p in track.images],
            "texture": _file_identity(resolve_texture(style["texture"], textures_dir)),
            "fonts": [_file_identity(p) for p in _font_files(style)],
        },
    }
    if track.timeline:
        # Only tracks that use clips or an explicit timeline carry these keys, so
        # image-only fingerprints (and their sidecars) are unchanged by #14.
        payload["inputs"]["timeline"] = [_file_identity(p) for p in track.timeline]
    if track.clip_options:
        # Same rule for clip in-points and speeds (#109): only set when used.
        payload["clip_options"] = sorted(
            [p.relative_to(track.root).as_posix(), *opts.as_list()]
            for p, opts in track.clip_options.items()
        )
    blob = json.dumps(payload, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()


def is_current(output: Path, fingerprint: str) -> bool:
    """True when `output` exists and was rendered with exactly `fingerprint`."""
    output = Path(output)
    sidecar = sidecar_path(output)
    if not output.is_file() or not sidecar.is_file():
        return False
    try:
        recorded = json.loads(sidecar.read_text()).get("fingerprint")
    except (OSError, ValueError, AttributeError):
        return False
    return recorded == fingerprint


def invalidate(output: Path) -> None:
    """Drop the sidecar before (re)rendering so a failed or partial render is
    never mistaken for a current one."""
    sidecar_path(Path(output)).unlink(missing_ok=True)


def record(output: Path, fingerprint: str) -> None:
    """Write the sidecar atomically after a successful render."""
    sidecar = sidecar_path(Path(output))
    tmp = sidecar.with_name(sidecar.name + ".tmp")
    tmp.write_text(
        json.dumps({"fingerprint": fingerprint, "render_version": RENDER_VERSION}, indent=2) + "\n"
    )
    os.replace(tmp, sidecar)

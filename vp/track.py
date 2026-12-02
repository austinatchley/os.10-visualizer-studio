"""Track discovery: locate audio, title, images, and resolved options."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .config import resolve_hook, resolve_overrides, resolve_post, resolve_style
from .manifest import (
    AUDIO_EXTS,
    CLIP_EXTS,
    IMAGE_EXTS,
    image_dir,
    read_manifest,
    scan_clips,
    scan_images,
)
from .plan import IMAGE, VIDEO


@dataclass
class Track:
    root: Path
    audio: Path
    title: str
    images: list[Path]
    artist: str | None = None
    handle: str | None = None
    style: dict = field(default_factory=dict)
    hook: dict = field(default_factory=dict)
    overrides: dict = field(default_factory=dict)
    clips: list[Path] = field(default_factory=list)
    # Timeline order of the visuals (images and clips); empty means `images`.
    # Segment `i` shows `media[i % len(media)]` (#14).
    timeline: list[Path] = field(default_factory=list)
    post: dict = field(default_factory=dict)  # posting-kit text templates (#53)

    @property
    def media(self) -> list[Path]:
        return self.timeline or self.images

    @property
    def media_kinds(self) -> list[str]:
        return [media_kind(p) for p in self.media]

    @property
    def id(self) -> str:
        """Stable track identity: the folder name (issue #42).

        Used for the output directory, output filenames, studio routes, and jobs.
        Unlike the title it never changes on rename and is unique per tracks root.
        """
        return self.root.name

    @property
    def cache_dir(self) -> Path:
        return self.root / ".vp"

    @property
    def beatmap_path(self) -> Path:
        return self.cache_dir / "beatmap.json"


def media_kind(path: Path) -> str:
    """`"video"` for a clip file, `"image"` for anything else."""
    return VIDEO if Path(path).suffix.lower() in CLIP_EXTS else IMAGE


def mix_media(images: list[Path], clips: list[Path]) -> list[Path]:
    """The auto mix: clips spread evenly through the stills, each used once.

    With `n` images and `k` clips, clip `j` goes after image `ceil((j+1)*n/(k+1))`,
    so clips never sit next to each other while there are stills to separate
    them and the edit opens on a still. No clips → the images unchanged."""
    if not clips:
        return list(images)
    n, k = len(images), len(clips)
    out: list[Path] = []
    slots = [-(-(j + 1) * n // (k + 1)) for j in range(k)]  # ceil
    j = 0
    for i, image in enumerate(images, start=1):
        out.append(image)
        while j < k and slots[j] <= i:
            out.append(clips[j])
            j += 1
    out += clips[j:]
    return out


def slugify(text: str | None, default: str = "untitled") -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return slug or default


def _clean_title(name: str) -> str:
    name = re.sub(r"^\s*\d+[\s._-]+", "", name)
    name = name.replace("_", " ").replace("-", " ")
    return re.sub(r"\s+", " ", name).strip()


def _find_audio(root: Path, manifest: dict) -> Path:
    if manifest.get("audio"):
        p = root / manifest["audio"]
        if not p.is_file():
            raise FileNotFoundError(f"manifest audio not found: {p}")
        return p
    found = sorted(p for p in root.iterdir() if p.is_file() and p.suffix.lower() in AUDIO_EXTS)
    if not found:
        raise FileNotFoundError(f"no audio file found in {root}")
    if len(found) > 1:
        raise ValueError(
            f'multiple audio files in {root}; set "audio" in track.json: '
            + ", ".join(p.name for p in found)
        )
    return found[0]


def _find_images(root: Path, manifest: dict) -> list[Path]:
    if manifest.get("images"):
        imgs = [root / p for p in manifest["images"]]
        missing = [str(p) for p in imgs if not p.is_file()]
        if missing:
            raise FileNotFoundError("manifest images not found: " + ", ".join(missing))
        return imgs

    imgs = scan_images(root)
    if not imgs:
        raise FileNotFoundError(f"no images found in {image_dir(root)}")
    return imgs


def _find_clips(root: Path, manifest: dict) -> list[Path]:
    if manifest.get("clips") is not None:
        clips = [root / p for p in manifest["clips"]]
        missing = [str(p) for p in clips if not p.is_file()]
        if missing:
            raise FileNotFoundError("manifest clips not found: " + ", ".join(missing))
        bad = [str(p) for p in clips if p.suffix.lower() not in CLIP_EXTS]
        if bad:
            raise ValueError("manifest clips must be video files: " + ", ".join(bad))
        return clips
    return scan_clips(root)


def _find_timeline(root: Path, manifest: dict, images: list[Path], clips: list[Path]) -> list[Path]:
    raw = manifest.get("timeline")
    if raw is None:
        return mix_media(images, clips) if clips else []
    if not isinstance(raw, list) or not raw:
        raise ValueError("timeline must be a non-empty list of image/clip paths")
    items = [root / p for p in raw]
    missing = [str(p) for p in items if not p.is_file()]
    if missing:
        raise FileNotFoundError("timeline files not found: " + ", ".join(missing))
    bad = [str(p) for p in items if p.suffix.lower() not in IMAGE_EXTS | CLIP_EXTS]
    if bad:
        raise ValueError("timeline entries must be images or video clips: " + ", ".join(bad))
    return items


def load_track(root: Path, overrides: dict | None = None) -> Track:
    root = root.resolve()
    if not root.is_dir():
        raise NotADirectoryError(f"not a directory: {root}")

    manifest = read_manifest(root)

    audio = _find_audio(root, manifest)
    images = _find_images(root, manifest)
    clips = _find_clips(root, manifest)
    timeline = _find_timeline(root, manifest, images, clips)

    title = manifest.get("title")
    if not title:
        title_file = root / "title.txt"
        if title_file.is_file():
            title = title_file.read_text().strip()
        else:
            title = _clean_title(root.name)
    if not title:
        raise ValueError(f"could not determine a title for {root}")

    flags = overrides or {}
    style = resolve_style(manifest.get("style"), preset=flags.get("preset"), flags=flags)
    hook = resolve_hook(manifest.get("hook"), manifest.get("overrides"), flags=flags)
    resolved_overrides = resolve_overrides(manifest.get("overrides"), flags)

    return Track(
        root=root,
        audio=audio,
        title=title,
        images=images,
        artist=manifest.get("artist"),
        handle=manifest.get("handle"),
        style=style,
        hook=hook,
        overrides=resolved_overrides,
        clips=clips,
        timeline=timeline,
        post=resolve_post(manifest.get("post")),
    )

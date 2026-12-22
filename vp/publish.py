"""Publish a track's renders (#119): YouTube, YouTube Shorts, Instagram Reels.

Works from the posting kit (#53) in the track's output folder: the kit names
the videos, their thumbnails, and the post text, so `vp publish` posts exactly
what `vp render` made. Private first: YouTube uploads are `private` unless
`--public`, and Instagram (no private posts) is skipped unless `--public`.

`<id>_published.json` beside the outputs records every post with the render's
fingerprint, so a rerun never posts the same render twice (`--force` does).
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from . import creds as creds_store
from . import instagram, youtube
from .status import sidecar_path

TARGETS = ("youtube", "shorts", "instagram")
TARGET_ASPECT = {"youtube": "16x9", "shorts": "9x16", "instagram": "9x16"}
RENDER_HINT = {
    "16x9": "vp render TRACK --aspect horizontal",
    "9x16": "vp render TRACK --aspect vertical",
}
# What each platform accepts, in seconds and bytes. Past 3 minutes YouTube posts an
# ordinary video, not a Short; Instagram's API rejects the Reel.
MAX_SECONDS = {"shorts": 180.0, "instagram": 900.0}
MAX_BYTES = {"instagram": 300_000_000}


@dataclass(frozen=True)
class Job:
    target: str
    video: Path
    thumbnail: Path | None
    thumb_offset_ms: int | None
    fingerprint: str
    seconds: float


def kit_path(out_dir: Path, track_id: str) -> Path:
    return out_dir / f"{track_id}_post.json"


def ledger_path(out_dir: Path, track_id: str) -> Path:
    return out_dir / f"{track_id}_published.json"


def load_kit(out_dir: Path, track_id: str) -> dict:
    path = kit_path(out_dir, track_id)
    if not path.is_file():
        raise FileNotFoundError(f"no posting kit at {path}: render the track first (vp render)")
    return json.loads(path.read_text())


def _fingerprint(video: Path) -> str:
    """The render's fingerprint (its sidecar), else the file's identity."""
    sidecar = sidecar_path(video)
    if sidecar.is_file():
        recorded = json.loads(sidecar.read_text()).get("fingerprint")
        if recorded:
            return recorded
    stat = video.stat()
    return f"file:{stat.st_size}:{int(stat.st_mtime)}"


def _pick(kit: dict, aspect: str) -> dict | None:
    """The aspect's full-length video if the kit has one, else hook 1."""
    videos = [v for v in kit["videos"] if v["aspect"] == aspect]
    return min(videos, key=lambda v: v["hook"] or 0, default=None)


def plan_jobs(kit: dict, out_dir: Path, targets: list[str]) -> list[Job]:
    jobs = []
    for target in targets:
        aspect = TARGET_ASPECT[target]
        video = _pick(kit, aspect)
        if video is None or not (out_dir / video["file"]).is_file():
            hint = RENDER_HINT[aspect].replace("TRACK", kit["track"])
            raise FileNotFoundError(f"{target}: no {aspect} render in {out_dir} (run: {hint})")
        path = out_dir / video["file"]
        thumb = out_dir / video["thumbnail"] if video.get("thumbnail") else None
        offset = None
        if video.get("thumbnail_at") is not None:
            offset = max(0, round((video["thumbnail_at"] - video["start"]) * 1000))
        jobs.append(
            Job(
                target=target,
                video=path,
                thumbnail=thumb if thumb and thumb.is_file() else None,
                thumb_offset_ms=offset,
                fingerprint=_fingerprint(path),
                seconds=float(video["end"]) - float(video["start"]),
            )
        )
    return jobs


def check_limits(jobs: list[Job], track_id: str) -> None:
    """Refuse a video its platform won't take, before anything is uploaded (#151)."""
    for job in jobs:
        problem = None
        limit = MAX_SECONDS.get(job.target)
        if limit is not None and job.seconds > limit + 0.05:  # a rounded window is fine
            problem = f"is {job.seconds:.0f} s long; the limit is {limit:.0f} s"
        cap = MAX_BYTES.get(job.target)
        size = job.video.stat().st_size
        if problem is None and cap is not None and size > cap:
            problem = f"is {size / 1e6:.0f} MB; the limit is {cap / 1e6:.0f} MB"
        if problem:
            raise ValueError(
                f"{job.target}: {job.video.name} {problem}. Nothing was posted. Render a short "
                f"window (vp render {track_id} --aspect vertical --hook auto), or leave "
                f"{job.target} out with --to"
            )


def load_ledger(out_dir: Path, track_id: str) -> list[dict]:
    path = ledger_path(out_dir, track_id)
    return json.loads(path.read_text())["posts"] if path.is_file() else []


def _save_ledger(out_dir: Path, track_id: str, posts: list[dict]) -> None:
    path = ledger_path(out_dir, track_id)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps({"track": track_id, "posts": posts}, indent=2) + "\n")
    os.replace(tmp, path)


def already_posted(posts: list[dict], job: Job) -> dict | None:
    for post in posts:
        if post["target"] == job.target and post["fingerprint"] == job.fingerprint:
            return post
    return None


def _http():
    try:
        import httpx
    except ModuleNotFoundError as exc:  # pragma: no cover - env-dependent
        raise ValueError("publishing needs optional deps: pip install -e '.[publish]'") from exc
    return httpx.Client(timeout=httpx.Timeout(60.0, read=600.0, write=600.0))


def run(
    out_dir: Path,
    track_id: str,
    targets: list[str],
    public: bool = False,
    dry_run: bool = False,
    force: bool = False,
    http=None,
    sleep: Callable[[float], object] = time.sleep,
    log: Callable[[str], object] = print,
) -> list[dict]:
    """Publish; returns the posts made this run (what would be made, on a dry run)."""
    kit = load_kit(out_dir, track_id)
    jobs = plan_jobs(kit, out_dir, targets)
    posts = load_ledger(out_dir, track_id)
    privacy = "public" if public else "private"
    pending: list[Job] = []
    for job in jobs:
        prior = already_posted(posts, job)
        if prior and not force:
            log(f"  skip {job.target}: already posted from this render ({prior['url']})")
        elif job.target == "instagram" and not public:
            log("  skip instagram: Instagram has no private posts; pass --public to post")
        else:
            pending.append(job)
    check_limits(pending, track_id)

    if dry_run:
        made = []
        for job in pending:
            log(f"  would post {job.target}: {job.video.name}")
            if job.target == "instagram":
                text = instagram.caption(kit)
                log(f"    caption: {text!r}")
                log(f"    cover frame at {job.thumb_offset_ms} ms")
            else:
                body = youtube.metadata(kit, privacy)
                log(f"    title: {body['snippet']['title']!r} ({privacy})")
                log(f"    description: {body['snippet']['description']!r}")
                if job.target == "youtube":  # Shorts take no custom thumbnail via the API
                    log(f"    thumbnail: {job.thumbnail.name if job.thumbnail else 'none'}")
            made.append({"target": job.target, "file": job.video.name})
        return made
    if not pending:
        return []

    needs_youtube = any(j.target in ("youtube", "shorts") for j in pending)
    yt_creds = (
        creds_store.require("youtube", "vp auth youtube --client-secret FILE")
        if needs_youtube
        else None
    )
    ig_creds = (
        creds_store.require("instagram", "vp auth instagram")
        if any(j.target == "instagram" for j in pending)
        else None
    )
    client = http or _http()
    made = []
    try:
        token = youtube.access_token(yt_creds, client) if yt_creds else None
        for job in pending:
            log(f"  posting {job.target}: {job.video.name}")
            if job.target == "instagram":
                result = instagram.publish_reel(
                    client,
                    ig_creds,
                    job.video,
                    instagram.caption(kit),
                    job.thumb_offset_ms,
                    sleep=sleep,
                    log=log,
                )
            else:
                video_id = youtube.upload(client, token, job.video, youtube.metadata(kit, privacy))
                if job.thumbnail and job.target == "youtube":
                    # Shorts take no custom thumbnail through the API.
                    try:
                        youtube.set_thumbnail(client, token, video_id, job.thumbnail)
                    except RuntimeError as exc:
                        # Custom thumbnails need a phone-verified channel.
                        log(f"  warning: thumbnail not set: {exc}")
                url = youtube.video_url(video_id, short=job.target == "shorts")
                result = {"id": video_id, "url": url}
            post = {
                "target": job.target,
                "file": job.video.name,
                "fingerprint": job.fingerprint,
                "id": result["id"],
                "url": result["url"],
                "privacy": "public" if job.target == "instagram" else privacy,
                "at": datetime.now(UTC).isoformat(timespec="seconds"),
            }
            posts.append(post)
            _save_ledger(out_dir, track_id, posts)  # after each post: a later failure keeps it
            made.append(post)
            log(f"  posted {job.target}: {result['url']}")
    except Exception as exc:
        if type(exc).__module__.split(".")[0] == "httpx":  # network trouble, not a bug
            raise RuntimeError(f"network error while publishing: {exc}") from exc
        raise
    finally:
        if http is None:
            client.close()
    return made

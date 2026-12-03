"""Instagram Reels (#119): the Instagram API with Facebook Login.

Only that setup takes a local file (the resumable upload to rupload.facebook.com);
Instagram Login needs the video at a public URL. So the account must be a
Business or Creator account linked to a Facebook Page.

`vp auth instagram` trades a short-lived user token (from the Graph API
Explorer) for a long-lived one, then reads the Page's token, which then doesn't
expire, and the linked Instagram account id. Publishing is: create a resumable
REELS container, upload the file, wait for `FINISHED`, then `media_publish`.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from pathlib import Path

API_VERSION = "v27.0"
GRAPH = f"https://graph.facebook.com/{API_VERSION}"
RUPLOAD = f"https://rupload.facebook.com/ig-api-upload/{API_VERSION}"
CAPTION_MAX = 2200
HASHTAGS_MAX = 30
POLL_SECONDS = 15
POLL_TIMEOUT = 15 * 60
CHUNK = 8 * 1024 * 1024


def authorize(http, app_id: str, app_secret: str, user_token: str, page: str | None) -> dict:
    """Credentials to store: the Page token and its linked Instagram account."""
    res = http.get(
        f"{GRAPH}/oauth/access_token",
        params={
            "grant_type": "fb_exchange_token",
            "client_id": app_id,
            "client_secret": app_secret,
            "fb_exchange_token": user_token,
        },
    )
    long_lived = _json(res, "Facebook token exchange")["access_token"]
    res = http.get(
        f"{GRAPH}/me/accounts",
        params={
            "fields": "id,name,access_token,instagram_business_account{id,username}",
            "access_token": long_lived,
        },
    )
    pages = [p for p in _json(res, "Facebook Pages lookup").get("data", [])]
    linked = [p for p in pages if p.get("instagram_business_account")]
    if page:
        linked = [p for p in linked if page in (p["id"], p["name"])]
    if not linked:
        names = ", ".join(p["name"] for p in pages) or "none"
        raise RuntimeError(
            "no Facebook Page with a linked Instagram professional account "
            f"(Pages this token can see: {names}). Grant pages_show_list, "
            "pages_read_engagement, instagram_basic and instagram_content_publish."
        )
    if len(linked) > 1:
        names = ", ".join(p["name"] for p in linked)
        raise ValueError(f"several Pages have Instagram accounts ({names}); pick one with --page")
    chosen = linked[0]
    account = chosen["instagram_business_account"]
    return {
        "page_id": chosen["id"],
        "page_name": chosen["name"],
        "page_token": chosen["access_token"],
        "ig_user_id": account["id"],
        "username": account.get("username"),
    }


def caption(kit: dict) -> str:
    """Title, description, hashtags; at most 30 hashtags and 2200 characters."""
    tags = " ".join(kit["tags"][:HASHTAGS_MAX])
    description = kit["description"]
    # The default description opens with the title; don't say it twice.
    title = "" if description.split("\n")[0] == kit["title"] else kit["title"]
    head = "\n\n".join(p for p in (title, description) if p)
    room = CAPTION_MAX - len(tags) - 2
    return "\n\n".join(p for p in (head[: max(room, 0)].rstrip(), tags) if p)[:CAPTION_MAX]


def _chunks(path: Path) -> Iterator[bytes]:
    with open(path, "rb") as f:
        while chunk := f.read(CHUNK):
            yield chunk


def publish_reel(
    http,
    creds: dict,
    video: Path,
    text: str,
    thumb_offset_ms: int | None,
    sleep: Callable[[float], object] = time.sleep,
    log: Callable[[str], object] = print,
) -> dict:
    """Post a Reel (shared to feed); returns {"id", "url"}."""
    token = creds["page_token"]
    params = {
        "media_type": "REELS",
        "upload_type": "resumable",
        "caption": text,
        "share_to_feed": "true",
        "access_token": token,
    }
    if thumb_offset_ms is not None:
        params["thumb_offset"] = str(thumb_offset_ms)
    res = http.post(f"{GRAPH}/{creds['ig_user_id']}/media", params=params)
    container = _json(res, "Instagram container")["id"]

    size = video.stat().st_size
    res = http.post(
        f"{RUPLOAD}/{container}",
        headers={
            "Authorization": f"OAuth {token}",
            "offset": "0",
            "file_size": str(size),
            "Content-Length": str(size),
        },
        content=_chunks(video),
    )
    _json(res, "Instagram upload")

    deadline = time.monotonic() + POLL_TIMEOUT
    while True:
        res = http.get(
            f"{GRAPH}/{container}",
            params={"fields": "status_code,status", "access_token": token},
        )
        state = _json(res, "Instagram status")
        code = state.get("status_code")
        if code == "FINISHED":
            break
        if code in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Instagram couldn't process the video: {state.get('status')}")
        if time.monotonic() > deadline:
            raise RuntimeError("Instagram is still processing the video; try again later")
        log(f"  instagram: processing ({code or 'pending'})")
        sleep(POLL_SECONDS)

    res = http.post(
        f"{GRAPH}/{creds['ig_user_id']}/media_publish",
        params={"creation_id": container, "access_token": token},
    )
    media_id = _json(res, "Instagram publish")["id"]
    res = http.get(f"{GRAPH}/{media_id}", params={"fields": "permalink", "access_token": token})
    url = _json(res, "Instagram permalink").get("permalink") if res.status_code < 400 else None
    return {"id": media_id, "url": url}


def _json(res, what: str) -> dict:
    if res.status_code >= 400:
        try:
            error = res.json().get("error", {})
            message = error.get("error_user_msg") or error.get("message") or res.text[:300]
        except ValueError:
            message = res.text[:300]
        raise RuntimeError(f"{what} failed ({res.status_code}): {message}")
    return res.json()

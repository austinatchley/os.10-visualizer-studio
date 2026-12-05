"""YouTube uploads (#119): Data API v3 over plain HTTP.

Auth is Google's installed-app flow: a loopback redirect with PKCE, one
browser sign-in, and a stored refresh token (`vp auth youtube`). Uploads use
the resumable protocol (one session request, then the file), then
`thumbnails.set` with the posting kit's JPEG.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import threading
import time
import urllib.parse
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
THUMBNAIL_URL = "https://www.googleapis.com/upload/youtube/v3/thumbnails/set"
SCOPE = "https://www.googleapis.com/auth/youtube.upload"  # also covers thumbnails.set
MUSIC_CATEGORY = "10"
TITLE_MAX = 100
DESCRIPTION_MAX = 5000
TAGS_MAX_CHARS = 500
CHUNK = 8 * 1024 * 1024


def read_client_secret(path: Path) -> dict:
    """The OAuth client JSON downloaded from Google Cloud (a *Desktop app* client)."""
    data = json.loads(Path(path).read_text())
    client = data.get("installed")
    if not client:
        raise ValueError(
            f"{path} is not a Desktop app OAuth client (expected an 'installed' key); "
            "create one under Google Cloud > APIs & Services > Credentials"
        )
    return {"client_id": client["client_id"], "client_secret": client["client_secret"]}


def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode()).digest()
    return verifier, base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def _wait_for_code(server: HTTPServer, state: str, timeout: float) -> str:
    result: dict = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - http.server API
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if "code" not in query and "error" not in query:
                self.send_response(404)
                self.end_headers()
                return
            result.update({k: v[0] for k, v in query.items()})
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"os.10.vs is signed in to YouTube. You can close this tab.")

        def log_message(self, *args):  # keep the terminal quiet
            pass

    server.RequestHandlerClass = Handler
    server.timeout = 1
    deadline = time.monotonic() + timeout
    while not result and time.monotonic() < deadline:
        server.handle_request()
    if not result:
        raise RuntimeError("timed out waiting for the Google sign-in")
    if "error" in result:
        raise RuntimeError(f"Google sign-in failed: {result['error']}")
    if result.get("state") != state:
        raise RuntimeError("Google sign-in returned a mismatched state; try again")
    return result["code"]


def authorize(
    client: dict,
    http,
    open_browser: Callable[[str], object],
    timeout: float = 300,
) -> dict:
    """Run the loopback sign-in and return the credentials to store."""
    verifier, challenge = _pkce()
    state = secrets.token_urlsafe(16)
    server = HTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
    redirect = f"http://127.0.0.1:{server.server_address[1]}"
    params = {
        "client_id": client["client_id"],
        "redirect_uri": redirect,
        "response_type": "code",
        "scope": SCOPE,
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "access_type": "offline",
        "prompt": "consent",  # always return a refresh token
    }
    url = f"{AUTH_URL}?{urllib.parse.urlencode(params)}"
    print(f"opening the Google sign-in; if no browser opens, visit:\n  {url}")
    threading.Thread(target=open_browser, args=(url,), daemon=True).start()
    try:
        code = _wait_for_code(server, state, timeout)
    finally:
        server.server_close()
    res = http.post(
        TOKEN_URL,
        data={
            "code": code,
            "client_id": client["client_id"],
            "client_secret": client["client_secret"],
            "redirect_uri": redirect,
            "grant_type": "authorization_code",
            "code_verifier": verifier,
        },
    )
    token = _json(res, "Google token exchange")
    if "refresh_token" not in token:
        raise RuntimeError("Google returned no refresh token; run `vp auth youtube` again")
    return {**client, "refresh_token": token["refresh_token"]}


def access_token(creds: dict, http) -> str:
    res = http.post(
        TOKEN_URL,
        data={
            "client_id": creds["client_id"],
            "client_secret": creds["client_secret"],
            "refresh_token": creds["refresh_token"],
            "grant_type": "refresh_token",
        },
    )
    if res.status_code in (400, 401):
        raise RuntimeError(
            "YouTube sign-in expired or was revoked: run `vp auth youtube` again "
            "(an OAuth consent screen left in 'Testing' expires it after 7 days)"
        )
    return _json(res, "Google token refresh")["access_token"]


def _clean(text: str) -> str:
    # YouTube rejects angle brackets in titles and descriptions.
    return text.replace("<", "‹").replace(">", "›")


def metadata(kit: dict, privacy: str) -> dict:
    """The `videos.insert` body: kit title, description + hashtags, Music."""
    tags = [t.lstrip("#") for t in kit["tags"]]
    description = "\n\n".join(p for p in (kit["description"], " ".join(kit["tags"])) if p)
    keep: list[str] = []
    for tag in tags:  # YouTube caps the tag list at 500 characters
        if sum(len(t) + 1 for t in [*keep, tag]) > TAGS_MAX_CHARS:
            break
        keep.append(tag)
    return {
        "snippet": {
            "title": _clean(kit["title"])[:TITLE_MAX],
            "description": _clean(description)[:DESCRIPTION_MAX],
            "tags": keep,
            "categoryId": MUSIC_CATEGORY,
        },
        "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False},
    }


def _chunks(path: Path) -> Iterator[bytes]:
    with open(path, "rb") as f:
        while chunk := f.read(CHUNK):
            yield chunk


def upload(http, token: str, video: Path, body: dict) -> str:
    """Resumable upload; returns the new video id."""
    size = video.stat().st_size
    session = http.post(
        UPLOAD_URL,
        params={"uploadType": "resumable", "part": "snippet,status"},
        headers={
            "Authorization": f"Bearer {token}",
            "X-Upload-Content-Type": "video/mp4",
            "X-Upload-Content-Length": str(size),
        },
        json=body,
    )
    _json(session, "YouTube upload session", allow_empty=True)
    location = session.headers.get("location")
    if not location:
        raise RuntimeError("YouTube returned no upload URL")
    res = http.put(
        location,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "video/mp4",
            "Content-Length": str(size),
        },
        content=_chunks(video),
    )
    return _json(res, "YouTube upload")["id"]


def set_thumbnail(http, token: str, video_id: str, image: Path) -> None:
    res = http.post(
        THUMBNAIL_URL,
        params={"videoId": video_id},
        headers={"Authorization": f"Bearer {token}", "Content-Type": "image/jpeg"},
        content=image.read_bytes(),
    )
    _json(res, "YouTube thumbnail")


def video_url(video_id: str, short: bool) -> str:
    return f"https://youtube.com/shorts/{video_id}" if short else f"https://youtu.be/{video_id}"


def _json(res, what: str, allow_empty: bool = False) -> dict:
    if res.status_code >= 400:
        try:
            detail = res.json().get("error", {})
            message = detail.get("message") if isinstance(detail, dict) else detail
        except ValueError:
            message = res.text[:300]
        raise RuntimeError(f"{what} failed ({res.status_code}): {message}")
    if allow_empty and not res.content:
        return {}
    return res.json()

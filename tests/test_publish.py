"""Publishing (#119): planning, the ledger, and both platforms over a mock transport."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from vp import creds, instagram, publish, youtube
from vp.cli import main

httpx = pytest.importorskip("httpx")

KIT = {
    "track": "demo",
    "title": "os.10 - Demo",
    "artist": "os.10",
    "handle": "@os10",
    "description": "Demo\nprod. os.10\n@os10",
    "tags": ["#demo", "#os10", "#newmusic"],
    "videos": [
        {"aspect": "16x9", "file": "demo_16x9.mp4", "thumbnail": "demo_16x9.jpg",
         "thumbnail_at": 61.2, "start": 0.0, "end": 180.0, "hook": None},
        {"aspect": "9x16", "file": "demo_9x16_hook.mp4", "thumbnail": "demo_9x16_hook.jpg",
         "thumbnail_at": 42.5, "start": 30.0, "end": 75.0, "hook": 1},
    ],
}  # fmt: skip


@pytest.fixture()
def out_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("VP_CONFIG_DIR", str(tmp_path / "config"))
    out = tmp_path / "out" / "demo"
    out.mkdir(parents=True)
    (out / "demo_post.json").write_text(json.dumps(KIT))
    for video in KIT["videos"]:
        (out / video["file"]).write_bytes(b"video-" + video["aspect"].encode())
        (out / video["thumbnail"]).write_bytes(b"\xff\xd8jpeg")
        (out / (video["file"] + ".vp.json")).write_text(
            json.dumps({"fingerprint": "fp-" + video["aspect"]})
        )
    return out


class FakeApis:
    """Just enough of Google and Meta to run an upload end to end."""

    def __init__(self):
        self.calls: list[httpx.Request] = []
        self.ig_polls = ["IN_PROGRESS", "FINISHED"]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        request.read()
        url = request.url
        if url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "yt-access"})
        if url.path == "/upload/youtube/v3/videos":
            return httpx.Response(200, headers={"location": "https://upload.test/session"})
        if url.host == "upload.test":
            return httpx.Response(200, json={"id": f"yt{len(self.calls)}"})
        if url.path == "/upload/youtube/v3/thumbnails/set":
            return httpx.Response(200, json={"items": []})
        if url.path.endswith("/ig1/media"):
            return httpx.Response(200, json={"id": "c1"})
        if url.host == "rupload.facebook.com":
            return httpx.Response(200, json={"success": True})
        if url.path.endswith("/c1"):
            return httpx.Response(200, json={"status_code": self.ig_polls.pop(0)})
        if url.path.endswith("/media_publish"):
            return httpx.Response(200, json={"id": "m1"})
        if url.path.endswith("/m1"):
            return httpx.Response(200, json={"permalink": "https://instagram.com/reel/x"})
        return httpx.Response(404, json={"error": {"message": f"unexpected {url}"}})


def _signed_in():
    creds.save("youtube", {"client_id": "id", "client_secret": "s", "refresh_token": "r"})
    creds.save("instagram", {"page_token": "pt", "ig_user_id": "ig1", "page_name": "P"})


def _run(out_dir, fake, **kw):
    client = httpx.Client(transport=httpx.MockTransport(fake))
    return publish.run(out_dir, "demo", kw.pop("targets", list(publish.TARGETS)),
                       http=client, sleep=lambda s: None, log=lambda m: None, **kw)  # fmt: skip


def test_plan_picks_videos_thumbnails_and_cover_offset(out_dir):
    jobs = publish.plan_jobs(KIT, out_dir, ["youtube", "shorts", "instagram"])
    assert [(j.target, j.video.name) for j in jobs] == [
        ("youtube", "demo_16x9.mp4"),
        ("shorts", "demo_9x16_hook.mp4"),
        ("instagram", "demo_9x16_hook.mp4"),
    ]
    assert jobs[2].thumb_offset_ms == 12500  # thumbnail_at - start, in ms
    assert jobs[0].fingerprint == "fp-16x9"


def test_plan_names_the_missing_render(out_dir):
    (out_dir / "demo_16x9.mp4").unlink()
    with pytest.raises(FileNotFoundError, match="--aspect horizontal"):
        publish.plan_jobs(KIT, out_dir, ["youtube"])


def test_missing_kit_says_render_first(tmp_path):
    with pytest.raises(FileNotFoundError, match="render the track first"):
        publish.load_kit(tmp_path, "demo")


def test_private_by_default_and_instagram_skipped(out_dir):
    _signed_in()
    fake = FakeApis()
    made = _run(out_dir, fake)
    assert [p["target"] for p in made] == ["youtube", "shorts"]
    assert {p["privacy"] for p in made} == {"private"}
    assert not any(c.url.host.endswith("facebook.com") for c in fake.calls)
    session = next(c for c in fake.calls if c.url.path == "/upload/youtube/v3/videos")
    body = json.loads(session.content)
    assert body["status"]["privacyStatus"] == "private"
    assert body["snippet"]["categoryId"] == "10"
    assert body["snippet"]["description"].endswith("#demo #os10 #newmusic")
    assert body["snippet"]["tags"] == ["demo", "os10", "newmusic"]
    uploads = [c for c in fake.calls if c.url.host == "upload.test"]
    assert [u.content for u in uploads] == [b"video-16x9", b"video-9x16"]
    # The thumbnail goes on the full video only.
    assert sum(c.url.path.endswith("thumbnails/set") for c in fake.calls) == 1


def test_ledger_prevents_double_posts(out_dir):
    _signed_in()
    _run(out_dir, FakeApis(), targets=["youtube"])
    ledger = json.loads((out_dir / "demo_published.json").read_text())["posts"]
    assert [(p["target"], p["fingerprint"]) for p in ledger] == [("youtube", "fp-16x9")]

    fake = FakeApis()
    assert _run(out_dir, fake, targets=["youtube"]) == []
    assert fake.calls == []
    assert len(_run(out_dir, FakeApis(), targets=["youtube"], force=True)) == 1

    # A re-render (new fingerprint) is a new video.
    (out_dir / "demo_16x9.mp4.vp.json").write_text(json.dumps({"fingerprint": "fp-new"}))
    assert len(_run(out_dir, FakeApis(), targets=["youtube"])) == 1


def test_instagram_reel_flow(out_dir):
    _signed_in()
    fake = FakeApis()
    [post] = _run(out_dir, fake, targets=["instagram"], public=True)
    assert post["url"] == "https://instagram.com/reel/x" and post["id"] == "m1"
    create = next(c for c in fake.calls if c.url.path.endswith("/ig1/media"))
    params = create.url.params
    assert params["media_type"] == "REELS" and params["upload_type"] == "resumable"
    assert params["share_to_feed"] == "true" and params["thumb_offset"] == "12500"
    assert params["caption"].endswith("#demo #os10 #newmusic")
    upload = next(c for c in fake.calls if c.url.host == "rupload.facebook.com")
    assert upload.headers["authorization"] == "OAuth pt"
    assert upload.headers["offset"] == "0" and upload.headers["file_size"] == "10"
    assert upload.content == b"video-9x16"
    assert fake.ig_polls == []  # polled until FINISHED


def test_instagram_processing_error_is_reported(out_dir):
    _signed_in()
    fake = FakeApis()
    fake.ig_polls = ["ERROR"]
    with pytest.raises(RuntimeError, match="couldn't process"):
        _run(out_dir, fake, targets=["instagram"], public=True)
    assert not (out_dir / "demo_published.json").exists()


def test_dry_run_makes_no_calls_and_needs_no_login(out_dir):
    fake = FakeApis()
    made = _run(out_dir, fake, public=True, dry_run=True)
    assert [m["target"] for m in made] == ["youtube", "shorts", "instagram"]
    assert fake.calls == []


def test_not_signed_in(out_dir):
    with pytest.raises(ValueError, match="vp auth youtube"):
        _run(out_dir, FakeApis(), targets=["youtube"])


def test_youtube_metadata_limits():
    kit = {**KIT, "title": "<b>" + "x" * 200, "tags": [f"#t{i:03d}" for i in range(200)]}
    body = youtube.metadata(kit, "public")
    assert len(body["snippet"]["title"]) == youtube.TITLE_MAX
    assert "<" not in body["snippet"]["title"]
    assert sum(len(t) + 1 for t in body["snippet"]["tags"]) <= youtube.TAGS_MAX_CHARS


def test_instagram_caption_limits():
    kit = {**KIT, "description": "y" * 5000, "tags": [f"#t{i}" for i in range(40)]}
    text = instagram.caption(kit)
    assert len(text) <= instagram.CAPTION_MAX
    assert text.count("#") == instagram.HASHTAGS_MAX
    assert text.startswith(KIT["title"])


def test_instagram_authorize_finds_linked_account():
    def api(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/oauth/access_token"):
            assert request.url.params["fb_exchange_token"] == "short"
            return httpx.Response(200, json={"access_token": "long"})
        assert request.url.params["access_token"] == "long"
        pages = [
            {"id": "1", "name": "Other", "access_token": "x"},
            {"id": "2", "name": "os.10", "access_token": "page-tok",
             "instagram_business_account": {"id": "ig9", "username": "os.10"}},
        ]  # fmt: skip
        return httpx.Response(200, json={"data": pages})

    client = httpx.Client(transport=httpx.MockTransport(api))
    data = instagram.authorize(client, "app", "secret", "short", None)
    assert data == {
        "page_id": "2",
        "page_name": "os.10",
        "page_token": "page-tok",
        "ig_user_id": "ig9",
        "username": "os.10",
    }


def test_youtube_client_secret_must_be_desktop_app(tmp_path):
    path = tmp_path / "web.json"
    path.write_text(json.dumps({"web": {"client_id": "a", "client_secret": "b"}}))
    with pytest.raises(ValueError, match="Desktop app"):
        youtube.read_client_secret(path)


def test_youtube_expired_refresh_token_message():
    client = httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(400, json={"error": "x"}))
    )
    with pytest.raises(RuntimeError, match="vp auth youtube"):
        youtube.access_token({"client_id": "a", "client_secret": "b", "refresh_token": "c"}, client)


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no Unix file modes")
def test_creds_are_private(tmp_path, monkeypatch):
    monkeypatch.setenv("VP_CONFIG_DIR", str(tmp_path / "cfg"))
    path = creds.save("youtube", {"refresh_token": "r"})
    assert path.stat().st_mode & 0o777 == 0o600
    assert creds.load("youtube") == {"refresh_token": "r"}


def test_cli_dry_run(out_dir, capsys):
    track = Path(out_dir.parent.parent) / "tracks" / "demo"
    code = main(["publish", str(track), "--out", str(out_dir.parent), "--dry-run"])
    assert code == 0
    printed = capsys.readouterr().out
    assert "would post youtube: demo_16x9.mp4" in printed
    assert "skip instagram" in printed


def test_cli_rejects_unknown_target(capsys):
    with pytest.raises(SystemExit):
        main(["publish", "x", "--to", "tiktok"])


def test_youtube_loopback_sign_in():
    """The browser lands on the loopback server with a code; PKCE and state check out."""
    import base64
    import hashlib
    import urllib.parse
    import urllib.request

    seen = {}

    def browser(url: str) -> None:
        query = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(url).query))
        seen["auth"] = query
        back = f"{query['redirect_uri']}/?code=abc&state={query['state']}"
        urllib.request.urlopen(back, timeout=5).read()

    def google(request: httpx.Request) -> httpx.Response:
        form = dict(urllib.parse.parse_qsl(request.read().decode()))
        seen["token"] = form
        return httpx.Response(200, json={"access_token": "a", "refresh_token": "refresh"})

    client = httpx.Client(transport=httpx.MockTransport(google))
    data = youtube.authorize({"client_id": "cid", "client_secret": "cs"}, client, browser, 10)
    assert data == {"client_id": "cid", "client_secret": "cs", "refresh_token": "refresh"}
    auth, token = seen["auth"], seen["token"]
    assert auth["scope"] == youtube.SCOPE and auth["access_type"] == "offline"
    assert token["code"] == "abc" and token["redirect_uri"] == auth["redirect_uri"]
    digest = hashlib.sha256(token["code_verifier"].encode()).digest()
    assert base64.urlsafe_b64encode(digest).rstrip(b"=").decode() == auth["code_challenge"]


def test_instagram_caption_does_not_repeat_the_title():
    kit = {**KIT, "title": "Demo", "description": "Demo\nprod. os.10"}
    assert instagram.caption(kit) == "Demo\nprod. os.10\n\n#demo #os10 #newmusic"


def _full_vertical(out_dir, seconds):
    """The kit as a default render writes it: a full-length 9:16 (#151)."""
    video = {**KIT["videos"][1], "file": "demo_9x16.mp4", "start": 0.0, "end": seconds,
             "hook": None}  # fmt: skip
    (out_dir / video["file"]).write_bytes(b"video-full")
    (out_dir / "demo_post.json").write_text(
        json.dumps({**KIT, "videos": [KIT["videos"][0], video]})
    )


@pytest.mark.parametrize("target, limit", [("shorts", 180), ("instagram", 900)])
def test_video_past_the_platform_limit_is_refused_before_any_upload(out_dir, target, limit):
    _signed_in()
    _full_vertical(out_dir, limit + 1.0)
    fake = FakeApis()
    with pytest.raises(ValueError, match=f"{target}: demo_9x16.mp4 is {limit + 1} s.*--hook auto"):
        _run(out_dir, fake, targets=["youtube", target], public=True)
    assert fake.calls == []  # not even the 16:9 that would have gone first
    _full_vertical(out_dir, float(limit))
    assert len(_run(out_dir, fake, targets=[target], public=True)) == 1


def test_reel_past_the_size_limit_is_refused(out_dir, monkeypatch):
    _signed_in()
    monkeypatch.setitem(publish.MAX_BYTES, "instagram", 5)
    fake = FakeApis()
    with pytest.raises(ValueError, match="instagram: .* MB"):
        _run(out_dir, fake, targets=["instagram"], public=True)
    assert fake.calls == []


def test_skipped_target_is_not_checked(out_dir):
    """A private run skips Instagram, so its limit can't block the other posts."""
    _signed_in()
    _full_vertical(out_dir, 1000.0)
    made = _run(out_dir, FakeApis(), targets=["youtube", "instagram"])
    assert [p["target"] for p in made] == ["youtube"]

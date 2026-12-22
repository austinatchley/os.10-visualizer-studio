import json
import os
import shutil
import threading
import time
import wave
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient

from vp.analyze import audio_source, load_beatmap
from vp.aspects import VERTICAL
from vp.config import ANALYSIS_VERSION, STYLE_FIELDS, resolve_style
from vp.render import RenderCancelled, render
from vp.track import load_track
from vp.ui.server import Job, _export_lock, _job_summary, _preview_lock, create_app


def _has_asyncio_backend() -> bool:
    try:
        import anyio._backends._asyncio  # noqa: F401, PLC0415

        return True
    except Exception:
        return False


pytestmark = [
    pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed"),
    pytest.mark.skipif(
        not _has_asyncio_backend(),
        reason="asyncio backend unavailable (TestClient needs ssl/networking)",
    ),
    pytest.mark.usefixtures("small_exports"),
]


def _write_wav(path: Path, duration: float = 6.0, bpm: float = 120.0, sr: int = 22050):
    n = int(sr * duration)
    rng = np.random.default_rng(3)
    t = np.arange(n) / sr
    data = (0.3 * np.sin(2 * np.pi * (110 + 20 * t) * t)).astype(np.float32)
    data += 0.1 * rng.normal(0, 1, n)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((data / (np.abs(data).max() or 1) * 32000).astype(np.int16).tobytes())


def _beatmap(path: Path, duration: float, bpm: float):
    beat = 60.0 / bpm
    beats = [round(b, 4) for b in np.arange(0, duration, beat)]
    return {
        "analysis_version": ANALYSIS_VERSION,
        "source": audio_source(path),
        "bpm_hint": None,
        "sr": 22050,
        "duration": round(duration, 4),
        "tempo": bpm,
        "beats": beats,
        "downbeats": beats[::4],
        "beat_energy": [0.5] * len(beats),
        "onset_novelty": [0.5] * len(beats),
        "bar_energy": [],
        "phrase_energy": [],
    }


def _make_track(root: Path, name: str):
    from PIL import Image

    track = root / name
    (track / "images").mkdir(parents=True)
    track.joinpath("audio.wav").parent.mkdir(exist_ok=True)
    _write_wav(track / "audio.wav")
    for i in range(2):
        Image.fromarray(np.zeros((64, 64, 3), dtype=np.uint8)).save(
            track / "images" / f"{i + 1:02d}.jpg"
        )
    (track / "track.json").write_text(
        json.dumps({"title": name.replace("_", " ").title(), "hook": {"mode": "full"}}) + "\n"
    )
    (track / ".vp").mkdir(exist_ok=True)
    (track / ".vp" / "beatmap.json").write_text(
        json.dumps(_beatmap(track / "audio.wav", 6.0, 120.0))
    )
    return track


@pytest.fixture()
def client(tmp_path):
    from PIL import Image

    root = tmp_path / "tracks"
    root.mkdir()
    _make_track(root, "demo_track")
    textures = tmp_path / "textures"
    textures.mkdir()
    Image.new("L", (8, 8), 128).save(textures / "grain.png")
    app = create_app(root=root, out=tmp_path / "out", textures=textures)
    return TestClient(app)


@pytest.fixture()
def demo_track(tmp_path):
    root = tmp_path / "lib"
    root.mkdir()
    return load_track(_make_track(root, "demo_track"))


def test_style_fields_cover_defaults():
    from vp.config import DEFAULT_STYLE

    assert set(STYLE_FIELDS) == set(DEFAULT_STYLE)


def test_boot_endpoint(client):
    data = client.get("/api/boot").json()
    assert set(data["fields"]) == set(data["defaults"])
    assert data["presets"][0] == "datahud"
    assert "vertical" in data["aspects"]
    assert data["textures"] == [{"path": "grain.png", "label": "Grain"}]
    assert data["fields"]["texture"]["type"] == "texture"


def test_boot_fields_include_vgm(client):
    data = client.get("/api/boot").json()
    assert "vgm" in data["presets"]
    assert data["fields"]["grade"]["type"] == "choice"
    assert data["fields"]["watermark_text"]["type"] == "text"
    assert data["fields"]["show_title"]["type"] == "bool"


def test_studio_layout_places_every_style_key_once():
    from vp.config import STUDIO_HIDDEN, STUDIO_LAYOUT

    placed = [key for section in STUDIO_LAYOUT for key, _ in section["fields"]]
    assert len(placed) == len(set(placed))
    assert not set(placed) & STUDIO_HIDDEN
    assert set(placed) | STUDIO_HIDDEN == set(STYLE_FIELDS)


def test_boot_layout_marks_each_control_with_its_looks(client):
    """Controls the sampler doesn't read are photo-only, so the studio hides them (#143)."""
    fields = {
        f["key"]: f["looks"]
        for section in client.get("/api/boot").json()["layout"]
        for f in section["fields"]
    }
    assert fields["accent_color"] == ["photo", "sampler"]
    assert fields["look"] == ["photo", "sampler"]
    assert fields["grain"] == ["photo"]
    assert fields["beats_per_cut"] == ["photo"]
    assert all("photo" in looks for looks in fields.values())


def test_boot_layout(client):
    layout = client.get("/api/boot").json()["layout"]
    core = [f["key"] for s in layout if not s["advanced"] for f in s["fields"]]
    assert core[:3] == ["preset", "beats_per_cut", "crossfade"]
    assert "watermark_x" not in {f["key"] for s in layout for f in s["fields"]}
    assert all(f["label"] for s in layout for f in s["fields"])
    assert any(s["advanced"] for s in layout)


def test_studio_save_keeps_hidden_keys(client):
    """A key with no studio control (#113) survives a studio edit: the editor
    posts the whole resolved style it loaded."""
    manifest_path = Path(client.app.state.root) / "demo_track" / "track.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["style"] = {"zoom": 0.3, "watermark_x": 0.4}
    manifest_path.write_text(json.dumps(manifest))

    style = client.get("/api/tracks/demo_track").json()["style"]
    style["beats_per_cut"] = 4  # a visible control changes
    res = client.post("/api/tracks/demo_track/style", json={"style": style})
    assert res.status_code == 200, res.text
    saved = json.loads(manifest_path.read_text())["style"]
    assert saved == {"zoom": 0.3, "watermark_x": 0.4, "beats_per_cut": 4}


def test_list_and_detail(client):
    tracks = client.get("/api/tracks").json()
    assert len(tracks) == 1
    assert tracks[0]["id"] == "demo_track"
    detail = client.get("/api/tracks/demo_track").json()
    assert detail["title"] == "Demo Track"
    assert detail["image_count"] == 2


def test_save_style_writes_minimal_diff(client):
    res = client.post(
        "/api/tracks/demo_track/style",
        json={"style": resolve_style({"zoom": 0.2, "preset": "datahud"})},
    )
    assert res.status_code == 200
    saved = res.json()["saved"]
    assert saved.get("zoom") == 0.2
    assert "fps" not in saved  # equals preset default -> not persisted

    manifest = json.loads((Path(client.app.state.root) / "demo_track" / "track.json").read_text())
    assert manifest["style"] == saved


def test_save_style_rejects_invalid(client):
    res = client.post(
        "/api/tracks/demo_track/style",
        json={"style": {"contrast": 5.0, "preset": "datahud"}},
    )
    assert res.status_code == 400


def test_save_style_accepts_library_texture(client):
    style = resolve_style({"preset": "datahud", "texture": "grain.png"})
    res = client.post("/api/tracks/demo_track/style", json={"style": style})
    assert res.status_code == 200, res.text
    assert res.json()["saved"].get("texture") == "grain.png"


def test_unknown_texture_is_rejected(client):
    style = {"preset": "datahud", "texture": "missing.png"}
    res = client.post("/api/tracks/demo_track/style", json={"style": style})
    assert res.status_code == 400
    assert "unknown texture" in res.json()["detail"]

    res = client.post(
        "/api/tracks/demo_track/preview",
        json={"aspect": "vertical", "style": style},
    )
    assert res.status_code == 400
    assert "unknown texture" in res.json()["detail"]

    res = client.post(
        "/api/tracks/demo_track/render",
        json={"aspect": "vertical", "style": style, "preview": True},
    )
    assert res.status_code == 400
    assert "unknown texture" in res.json()["detail"]


def test_preview_with_spectrum_does_not_break(client):
    style = {"preset": "vgm", "spectrum": True, "contrast": 1.1}
    res = client.post(
        "/api/tracks/demo_track/preview",
        json={"aspect": "horizontal", "style": style},
    )
    assert res.status_code == 200
    dest = Path(client.app.state.out) / "preview" / "demo_track_horizontal.mp4"
    assert dest.exists()


def test_preview_with_library_texture(client):
    res = client.post(
        "/api/tracks/demo_track/preview",
        json={
            "aspect": "vertical",
            "style": {"preset": "datahud", "texture": "grain.png"},
        },
    )
    assert res.status_code == 200, res.text
    dest = Path(client.app.state.out) / "preview" / "demo_track_vertical.mp4"
    assert dest.exists()


def test_preview_renders_short_no_audio(client):
    res = client.post(
        "/api/tracks/demo_track/preview",
        json={"aspect": "vertical", "style": resolve_style({"preset": "vgm"})},
    )
    assert res.status_code == 200
    url = res.json()["url"]
    dest = Path(client.app.state.out) / url.removeprefix("/api/files/")
    assert dest.exists()

    import subprocess

    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type,width,height",
            "-of",
            "csv=p=0",
            str(dest),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    streams = probe.stdout.strip().splitlines()
    assert "video,270,480" in streams  # quarter of 1080x1920
    assert len(streams) == 1  # no audio stream


def test_preview_renders_all_aspects(client):
    res = client.post(
        "/api/tracks/demo_track/preview",
        json={
            "aspects": ["vertical", "square", "horizontal"],
            "style": {"preset": "datahud"},
        },
    )
    assert res.status_code == 200
    urls = res.json()["urls"]
    assert set(urls) == {"vertical", "square", "horizontal"}
    for url in urls.values():
        dest = Path(client.app.state.out) / url.removeprefix("/api/files/")
        assert dest.exists()


def test_queued_preview_renders_current_media(client, monkeypatch):
    """A preview waiting behind another reads the track when its turn comes, so
    an image removed meanwhile is not an input (#133)."""
    import vp.ui.server as server

    seen: list[list[str]] = []

    def fake_render(track, aspect, beatmap, dest, **kwargs):
        seen.append([p.name for p in track.media])
        return dest

    monkeypatch.setattr(server, "render", fake_render)
    body = {"aspects": ["vertical"], "style": {"preset": "datahud"}}
    result: dict = {}
    _preview_lock.acquire()
    try:
        worker = threading.Thread(
            target=lambda: result.update(
                res=client.post("/api/tracks/demo_track/preview", json=body)
            )
        )
        worker.start()
        res = client.request("DELETE", "/api/tracks/demo_track/images", json={"names": ["01.jpg"]})
        assert res.status_code == 200
    finally:
        _preview_lock.release()
    worker.join(timeout=30)
    assert result["res"].status_code == 200, result["res"].text
    assert seen == [["02.jpg"]]


def test_preview_whose_media_vanishes_is_stale(client, monkeypatch):
    """Media removed while a preview renders fails it with 409 (stale), not 500;
    the preview the removal schedules replaces it (#133)."""
    import vp.ui.server as server

    def fake_render(track, aspect, beatmap, dest, **kwargs):
        track.images[0].unlink()
        raise RuntimeError("ffmpeg failed in the footage stage (exit 1)")

    monkeypatch.setattr(server, "render", fake_render)
    body = {"aspects": ["vertical"], "style": {"preset": "datahud"}}
    res = client.post("/api/tracks/demo_track/preview", json=body)
    assert res.status_code == 409
    assert "media changed" in res.json()["detail"]


def test_preview_failure_with_media_intact_still_raises(client, monkeypatch):
    import vp.ui.server as server

    def fake_render(track, aspect, beatmap, dest, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(server, "render", fake_render)
    body = {"aspects": ["vertical"], "style": {"preset": "datahud"}}
    with pytest.raises(RuntimeError, match="boom"):
        client.post("/api/tracks/demo_track/preview", json=body)


def _wait_until(cond, timeout=10.0):
    end = time.time() + timeout
    while not cond():
        assert time.time() < end, "timed out"
        time.sleep(0.01)


def test_newer_preview_supersedes_a_queued_one(client, monkeypatch):
    """A preview still waiting for the lock stops when a newer one arrives (#138)."""
    import vp.ui.server as server

    rendered: list[str] = []

    def fake_render(track, aspect, beatmap, dest, **kwargs):
        rendered.append(track.style["preset"])
        return dest

    monkeypatch.setattr(server, "render", fake_render)
    results: dict = {}

    def post(name, preset):
        body = {"aspects": ["vertical"], "style": {"preset": preset}, "client": "tab"}
        results[name] = client.post("/api/tracks/demo_track/preview", json=body)

    _preview_lock.acquire()
    try:
        old = threading.Thread(target=post, args=("old", "datahud"))
        old.start()
        _wait_until(lambda: client.app.state.preview_gen == 1)
        new = threading.Thread(target=post, args=("new", "vgm"))
        new.start()
        _wait_until(lambda: client.app.state.preview_gen == 2)
    finally:
        _preview_lock.release()
    old.join(timeout=30)
    new.join(timeout=30)
    assert results["old"].status_code == 409
    assert results["new"].status_code == 200
    assert rendered == ["vgm"]


def test_newer_preview_cancels_a_running_one(client, monkeypatch):
    import vp.ui.server as server
    from vp.render import RenderCancelled

    def fake_render(track, aspect, beatmap, dest, cancel=None, **kwargs):
        client.app.state.preview_latest["tab"] += 1  # a newer request arrives mid-render
        assert cancel is not None and cancel()
        raise RenderCancelled("render cancelled")

    monkeypatch.setattr(server, "render", fake_render)
    body = {"aspects": ["vertical"], "style": {"preset": "datahud"}, "client": "tab"}
    res = client.post("/api/tracks/demo_track/preview", json=body)
    assert res.status_code == 409
    assert "newer preview" in res.json()["detail"]


def test_previews_from_other_clients_never_cancel_each_other(client, monkeypatch):
    """Another tab, the desktop smoke test, or a script must not cancel ours."""
    import vp.ui.server as server

    seen: list = []

    def fake_render(track, aspect, beatmap, dest, cancel=None, **kwargs):
        client.app.state.preview_gen += 1
        client.app.state.preview_latest["other-tab"] = client.app.state.preview_gen
        seen.append(cancel())
        return dest

    monkeypatch.setattr(server, "render", fake_render)
    for extra in ({"client": "tab"}, {}):
        body = {"aspects": ["vertical"], "style": {"preset": "datahud"}, **extra}
        assert client.post("/api/tracks/demo_track/preview", json=body).status_code == 200
    assert seen == [False, False]


def test_preview_rejects_unknown_aspect_in_list(client):
    res = client.post(
        "/api/tracks/demo_track/preview",
        json={"aspects": ["vertical", "bogus"], "style": {"preset": "datahud"}},
    )
    assert res.status_code == 400


def test_render_progress_is_monotonic_and_done(demo_track, tmp_path):
    beatmap = load_beatmap(demo_track)
    seen = []
    render(
        demo_track,
        VERTICAL,
        beatmap,
        tmp_path / "p.mp4",
        preview=True,
        progress=lambda p, s: seen.append(p),
    )
    assert seen, "progress callback never called"
    assert seen[0] == 0.0
    assert seen[-1] == 100.0
    assert seen == sorted(seen)


def test_render_cancel_hook(demo_track, tmp_path):
    beatmap = load_beatmap(demo_track)
    out = tmp_path / "c.mp4"
    with pytest.raises(RenderCancelled):
        render(demo_track, VERTICAL, beatmap, out, preview=True, cancel=lambda: True)
    assert not out.exists()


def _wait_job(client, job_id, timeout=40.0):
    deadline = time.time() + timeout
    job = None
    while time.time() < deadline:
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] in ("done", "failed", "skipped", "cancelled"):
            return job
        time.sleep(0.1)
    raise AssertionError(f"job {job_id} stuck at {job and job['status']}")


def test_render_job_lifecycle_and_skip(client):
    body = {"aspect": "vertical", "style": {"preset": "datahud"}, "preview": True}
    job1 = _wait_job(client, client.post("/api/tracks/demo_track/render", json=body).json()["id"])
    assert job1["status"] == "done", job1.get("error")
    assert job1["url"]
    assert (Path(client.app.state.out) / job1["url"].removeprefix("/api/files/")).exists()

    job2 = _wait_job(client, client.post("/api/tracks/demo_track/render", json=body).json()["id"])
    assert job2["status"] == "skipped"  # unchanged inputs -> idempotent skip


def test_render_job_rerenders_when_style_changes(client):
    """Issue #40: a job with an unsaved style change must not be skipped."""
    body = {"aspect": "vertical", "style": {"preset": "datahud"}, "preview": True}
    job1 = _wait_job(client, client.post("/api/tracks/demo_track/render", json=body).json()["id"])
    assert job1["status"] == "done", job1.get("error")

    body["style"] = {"preset": "datahud", "zoom": 0.2}
    job2 = _wait_job(client, client.post("/api/tracks/demo_track/render", json=body).json()["id"])
    assert job2["status"] == "done", job2.get("error")


def test_job_url_hidden_until_complete(client):
    """A running render must not publish a URL: the browser would latch onto a
    partially written mp4 and never recover when the render completes."""
    dest = Path(client.app.state.out) / "pending.mp4"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(b"\x00\x00\x00\x18ftypmp42")
    job = Job(id="j1", track="demo_track", aspect="vertical", style={}, path=str(dest))
    job.status = "running"
    assert _job_summary(job, Path(client.app.state.out))["url"] is None
    job.status = "done"
    assert _job_summary(job, Path(client.app.state.out))["url"] == "/api/files/pending.mp4"


def test_render_job_accepts_library_texture(client):
    body = {
        "aspect": "vertical",
        "style": {"preset": "datahud", "texture": "grain.png"},
        "preview": True,
    }
    job = _wait_job(
        client,
        client.post("/api/tracks/demo_track/render", json=body).json()["id"],
    )
    assert job["status"] == "done", job.get("error")
    assert job["url"]


def test_render_job_failed_reports_error(client):
    body = {"aspect": "vertical", "style": {"contrast": 9}, "preview": True}
    job = _wait_job(client, client.post("/api/tracks/demo_track/render", json=body).json()["id"])
    assert job["status"] == "failed"
    assert "contrast" in job["error"]


def test_cancel_job_endpoint(client):
    body = {"aspect": "vertical", "style": {"preset": "datahud"}, "preview": True}
    job_id = client.post("/api/tracks/demo_track/render", json=body).json()["id"]
    res = client.post(f"/api/jobs/{job_id}/cancel")
    assert res.status_code == 200
    job = _wait_job(client, job_id)
    assert job["status"] in ("done", "cancelled")


def test_cancel_pending_job_is_immediate(client):
    body = {"aspect": "vertical", "style": {"preset": "datahud"}, "preview": True}
    _preview_lock.acquire()
    try:
        job_id = client.post("/api/tracks/demo_track/render", json=body).json()["id"]
        job = client.get(f"/api/jobs/{job_id}").json()
        assert job["status"] == "pending"
        assert job["started"] is None

        res = client.post(f"/api/jobs/{job_id}/cancel")
        assert res.status_code == 200
        job = client.get(f"/api/jobs/{job_id}").json()
        assert job["status"] == "cancelled"
    finally:
        _preview_lock.release()


def test_create_track_with_uploads(client):
    from PIL import Image

    audio_bytes = (np.sin(np.linspace(0, 200, 8000)) * 32000).astype(np.int16).tobytes()
    img_bytes = b""
    import io

    buf = io.BytesIO()
    Image.fromarray(np.zeros((32, 32, 3), dtype=np.uint8)).save(buf, format="PNG")
    img_bytes = buf.getvalue()

    res = client.post(
        "/api/tracks",
        data={"title": "New Beat"},
        files=[
            ("audio", ("audio.wav", audio_bytes, "audio/wav")),
            ("images", ("01.png", img_bytes, "image/png")),
            ("images", ("02.png", img_bytes, "image/png")),
        ],
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["id"] == "new-beat"

    assert (Path(client.app.state.root) / "new-beat" / "audio.wav").is_file()
    detail = client.get("/api/tracks/new-beat").json()
    assert detail["title"] == "New Beat"
    assert detail["image_count"] == 2


def test_create_track_rejects_bad_extension(client):
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.fromarray(np.zeros((16, 16, 3), dtype=np.uint8)).save(buf, format="PNG")
    img_bytes = buf.getvalue()
    res = client.post(
        "/api/tracks",
        data={"title": "Bad"},
        files=[
            ("audio", ("a.txt", b"nope", "text/plain")),
            ("images", ("01.png", img_bytes, "image/png")),
        ],
    )
    assert res.status_code == 400
    assert "audio" in res.json()["detail"]

    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.fromarray(np.zeros((16, 16, 3), dtype=np.uint8)).save(buf, format="PNG")
    res = client.post(
        "/api/tracks",
        data={"title": "No audio"},
        files=[("images", ("01.png", buf.getvalue(), "image/png"))],
    )
    assert res.status_code == 400
    assert "audio" in res.json()["detail"]

    res = client.post(
        "/api/tracks",
        data={"title": "Bad images"},
        files=[("audio", ("a.wav", b"x", "audio/wav")), ("images", ("b.txt", b"x", "text/plain"))],
    )
    assert res.status_code == 400
    assert "images" in res.json()["detail"]


def test_delete_track(client):
    res = client.delete("/api/tracks/demo_track")
    assert res.status_code == 200
    assert res.json() == {"deleted": "demo_track"}
    folder = Path(client.app.state.root) / "demo_track"
    assert not folder.exists()
    assert client.delete("/api/tracks/demo_track").status_code == 404


def test_delete_track_unknown_404(client):
    assert client.delete("/api/tracks/bogus").status_code == 404


def test_serve_image(client):
    res = client.get("/api/tracks/demo_track/images/01.jpg")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("image/")
    assert res.content
    assert client.get("/api/tracks/demo_track/images/nope.jpg").status_code == 404


def test_add_images(client):
    import io

    import numpy as np
    from PIL import Image

    buf = io.BytesIO()
    Image.fromarray(np.zeros((32, 32, 3), dtype=np.uint8)).save(buf, format="PNG")
    res = client.post(
        "/api/tracks/demo_track/images",
        files=[("images", ("03.png", buf.getvalue(), "image/png"))],
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert "03.png" in data["images"]
    manifest = json.loads((Path(client.app.state.root) / "demo_track" / "track.json").read_text())
    assert "images/03.png" in manifest["images"]


def test_add_images_rejects_bad_extension(client):
    res = client.post(
        "/api/tracks/demo_track/images",
        files=[("images", ("a.txt", b"x", "text/plain"))],
    )
    assert res.status_code == 400
    assert "images must be" in res.json()["detail"]


def test_remove_images(client):
    res = client.request("DELETE", "/api/tracks/demo_track/images", json={"names": ["01.jpg"]})
    assert res.status_code == 200
    assert "01.jpg" not in res.json()["images"]
    folder = Path(client.app.state.root) / "demo_track"
    assert not (folder / "images" / "01.jpg").exists()


def test_reorder_images(client):
    res = client.put("/api/tracks/demo_track/images", json={"order": ["02.jpg", "01.jpg"]})
    assert res.status_code == 200
    assert res.json()["images"] == ["02.jpg", "01.jpg"]
    manifest = json.loads((Path(client.app.state.root) / "demo_track" / "track.json").read_text())
    assert manifest["images"] == ["images/02.jpg", "images/01.jpg"]


def test_reorder_images_rejects_non_permutation(client):
    res = client.put("/api/tracks/demo_track/images", json={"order": ["02.jpg"]})
    assert res.status_code == 400
    assert "permutation" in res.json()["detail"]


def test_update_metadata_round_trips(client):
    res = client.put(
        "/api/tracks/demo_track/metadata",
        json={"title": "Renamed Beat", "artist": "AUSTIN", "handle": "@austin"},
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["title"] == "Renamed Beat"
    assert data["id"] == "demo_track"  # id is the folder; renames keep it (#42)
    assert data["artist"] == "AUSTIN"
    assert data["handle"] == "@austin"

    folder = Path(client.app.state.root) / "demo_track"
    manifest = json.loads((folder / "track.json").read_text())
    assert manifest["title"] == "Renamed Beat"
    assert manifest["artist"] == "AUSTIN"
    assert manifest["handle"] == "@austin"

    # The id is stable across renames, so the open editor keeps working.
    assert client.get("/api/tracks/demo_track").json()["title"] == "Renamed Beat"
    assert client.get("/api/tracks/renamed-beat").status_code == 404


def test_hook_mode_saves_and_drives_the_export(client):
    res = client.put("/api/tracks/demo_track/hook", json={"mode": "auto"})
    assert res.status_code == 200 and res.json()["mode"] == "auto"
    assert client.get("/api/tracks/demo_track").json()["hook"]["mode"] == "auto"
    res = client.put("/api/tracks/demo_track/hook", json={"mode": "full"})
    assert res.json()["mode"] == "full"
    assert client.put("/api/tracks/demo_track/hook", json={"mode": "x"}).status_code == 422


def test_hook_mode_keeps_an_exact_window(client, tmp_path):
    manifest_file = next(tmp_path.rglob("demo_track/track.json"))
    manifest = json.loads(manifest_file.read_text())
    manifest["hook"] = {"start": 1.0, "end": 4.0}
    manifest_file.write_text(json.dumps(manifest))
    res = client.put("/api/tracks/demo_track/hook", json={"mode": "full"})
    assert res.status_code == 400
    assert json.loads(manifest_file.read_text())["hook"] == {"start": 1.0, "end": 4.0}


def test_update_metadata_rejects_empty_title(client):
    res = client.put("/api/tracks/demo_track/metadata", json={"title": "   "})
    assert res.status_code == 400
    assert "title" in res.json()["detail"]


def test_update_metadata_clears_optional_fields(client):
    client.put(
        "/api/tracks/demo_track/metadata",
        json={"artist": "AUSTIN", "album": "os.trumentals", "handle": "@austin"},
    )
    res = client.put(
        "/api/tracks/demo_track/metadata", json={"artist": "", "album": " ", "handle": ""}
    )
    assert res.status_code == 200
    assert res.json()["artist"] is None
    assert res.json()["album"] is None
    assert res.json()["handle"] is None
    # Cleared fields leave track.json rather than being saved as "" or null.
    manifest = json.loads((Path(client.app.state.root) / "demo_track" / "track.json").read_text())
    assert not {"artist", "album", "handle"} & set(manifest)


def test_update_metadata_sets_album(client):
    res = client.put("/api/tracks/demo_track/metadata", json={"album": "  os.trumentals "})
    assert res.status_code == 200, res.text
    assert res.json()["album"] == "os.trumentals"
    assert client.get("/api/tracks/demo_track").json()["album"] == "os.trumentals"
    manifest = json.loads((Path(client.app.state.root) / "demo_track" / "track.json").read_text())
    assert manifest["album"] == "os.trumentals"
    # Fields left out of the payload are untouched.
    res = client.put("/api/tracks/demo_track/metadata", json={"artist": "AUSTIN"})
    assert res.json()["album"] == "os.trumentals"


def test_ab_preview_jobs_render_distinct_files(client):
    """Issue #41: A and B with different looks must not share an output file,
    and preview jobs must never touch the real exports in out/<id>/."""
    out = Path(client.app.state.out)
    exports = out / "demo_track"
    before = sorted(exports.rglob("*")) if exports.exists() else []

    def run(style):
        body = {"aspect": "vertical", "style": style, "preview": True}
        job = _wait_job(
            client, client.post("/api/tracks/demo_track/render", json=body).json()["id"]
        )
        assert job["status"] in ("done", "skipped"), job.get("error")
        return job["url"]

    url_a = run({"preset": "datahud"})
    url_b = run({"preset": "vgm"})
    assert url_a != url_b
    for url in (url_a, url_b):
        assert (out / url.removeprefix("/api/files/")).is_file()

    assert run({"preset": "datahud"}) == url_a  # same look reuses its clip
    after = sorted(exports.rglob("*")) if exports.exists() else []
    assert after == before


def test_preview_job_clips_are_pruned(tmp_path):
    from vp.ui.server import PREVIEW_JOB_KEEP, _preview_job_path, _prune_preview_jobs

    (tmp_path / "preview").mkdir()
    clips = []
    for i in range(PREVIEW_JOB_KEEP + 3):
        clip = _preview_job_path(tmp_path, "demo", "vertical", f"{i:012x}")
        clip.write_bytes(b"x")
        os.utime(clip, (1000 + i, 1000 + i))
        clips.append(clip)
    other = _preview_job_path(tmp_path, "demo", "square", "f" * 12)
    other.write_bytes(b"x")
    grid = tmp_path / "preview" / "demo_vertical.mp4"  # grid preview, not a job clip
    grid.write_bytes(b"x")

    keep = clips[0]  # oldest, but the one being rendered now
    _prune_preview_jobs(tmp_path, "demo", "vertical", keep=keep)

    remaining = sorted(p for p in clips if p.exists())
    assert keep in remaining
    assert len(remaining) == PREVIEW_JOB_KEEP
    assert clips[-1].exists()  # newest kept
    assert other.exists() and grid.exists()


def test_duplicate_titles_are_distinct_tracks(client):
    """Issue #42: two folders with the same title are separate tracks."""
    root = Path(client.app.state.root)
    twin = _make_track(root, "demo_track_2")
    (twin / "track.json").write_text(json.dumps({"title": "Demo Track"}))

    ids = sorted(t["id"] for t in client.get("/api/tracks").json())
    assert ids == ["demo_track", "demo_track_2"]
    assert client.get("/api/tracks/demo_track_2").json()["path"] == str(twin)


@pytest.mark.parametrize("bad", ["..%2Fdemo_track", "nope"])
def test_track_lookup_rejects_unknown_and_traversal(client, bad):
    assert client.get(f"/api/tracks/{bad}").status_code == 404


@pytest.mark.parametrize("bad", ["", ".", "..", "../demo_track", "a/b"])
def test_find_track_folder_rejects_non_names(tmp_path, bad):
    from fastapi import HTTPException

    from vp.ui.server import _find_track_folder

    root = tmp_path / "tracks"
    root.mkdir()
    _make_track(root, "demo_track")
    with pytest.raises(HTTPException) as exc:
        _find_track_folder(root / "demo_track", bad)
    assert exc.value.status_code == 404


def test_track_id_with_spaces_resolves(client):
    root = Path(client.app.state.root)
    _make_track(root, "My Beat #2")
    res = client.get("/api/tracks/My%20Beat%20%232")
    assert res.status_code == 200, res.text
    assert res.json()["id"] == "My Beat #2"


def _run_with_timeout(fn, timeout=30.0):
    import threading

    result = {}
    thread = threading.Thread(target=lambda: result.setdefault("value", fn()), daemon=True)
    thread.start()
    thread.join(timeout)
    assert not thread.is_alive(), "blocked: preview waited behind the export lane"
    return result["value"]


def test_preview_not_blocked_by_running_export(client):
    """Issue #44: a grid preview and a preview job complete while an export
    holds the export lane."""
    _export_lock.acquire()  # simulate a long full-track export in progress
    try:
        res = _run_with_timeout(
            lambda: client.post(
                "/api/tracks/demo_track/preview",
                json={"aspect": "vertical", "style": {"preset": "datahud"}},
            )
        )
        assert res.status_code == 200, res.text

        body = {"aspect": "vertical", "style": {"preset": "datahud", "zoom": 0.3}, "preview": True}
        job_id = client.post("/api/tracks/demo_track/render", json=body).json()["id"]
        job = _run_with_timeout(lambda: _wait_job(client, job_id))
        assert job["status"] == "done", job.get("error")
    finally:
        _export_lock.release()


def test_export_job_waits_for_export_lane(client):
    """Exports still run one at a time."""
    body = {"aspect": "vertical", "style": {"preset": "datahud"}, "preview": False}
    _export_lock.acquire()
    try:
        job_id = client.post("/api/tracks/demo_track/render", json=body).json()["id"]
        time.sleep(0.5)
        assert client.get(f"/api/jobs/{job_id}").json()["status"] == "pending"
    finally:
        _export_lock.release()
    assert _wait_job(client, job_id)["status"] == "done"


def test_openapi_every_api_route_has_a_response_schema(client):
    """Issue #61: every `/api/*` JSON route declares a response model."""
    spec = client.get("/openapi.json").json()
    untyped = []
    for path, methods in spec["paths"].items():
        if not path.startswith("/api/"):
            continue
        for method, op in methods.items():
            content = op["responses"]["200"].get("content", {})
            if "application/json" not in content:
                continue  # file responses (images)
            if content["application/json"]["schema"] in ({}, {"type": "object"}):
                untyped.append(f"{method.upper()} {path}")
    assert untyped == []
    assert "Style" in spec["components"]["schemas"]
    assert set(spec["components"]["schemas"]["Style"]["properties"]) == set(STYLE_FIELDS)


def test_response_models_do_not_add_keys(client, tmp_path):
    """Models mirror the old dict payloads: no null-filled extra keys."""
    (tmp_path / "tracks" / "broken").mkdir()
    (tmp_path / "tracks" / "broken" / "audio.wav").write_bytes(b"")  # no images
    by_id = {t["id"]: t for t in client.get("/api/tracks").json()}
    assert set(by_id["broken"]) == {"id", "title", "path", "error"}
    assert set(by_id["demo_track"]) == {
        "id",
        "title",
        "artist",
        "path",
        "audio",
        "image_count",
        "clip_count",
        "preset",
    }
    fields = client.get("/api/boot").json()["fields"]
    assert fields == json.loads(json.dumps(STYLE_FIELDS))


def test_committed_openapi_schema_is_current():
    """Issue #63: the frontend's generated API types come from this file, so a
    response-model change must be followed by `python scripts/gen_api_types.py`."""
    import importlib.util

    script = Path(__file__).resolve().parent.parent / "scripts" / "gen_api_types.py"
    spec = importlib.util.spec_from_file_location("gen_api_types", script)
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    committed = gen.OPENAPI_JSON.read_text()
    assert committed == gen.openapi_text(), (
        "vp/ui/types/openapi.json is stale; run `python scripts/gen_api_types.py` "
        "and commit openapi.json + api.d.ts"
    )


def test_export_job_writes_post_kit(client):
    """An export refreshes the track's posting kit (#53); previews don't."""
    out = Path(client.app.state.out) / "demo_track"
    body = {"aspect": "vertical", "style": {"preset": "datahud"}, "preview": True}
    _wait_job(client, client.post("/api/tracks/demo_track/render", json=body).json()["id"])
    assert not (out / "demo_track_post.json").exists()

    body["preview"] = False
    job = _wait_job(client, client.post("/api/tracks/demo_track/render", json=body).json()["id"])
    assert job["status"] == "done", job.get("error")
    data = json.loads((out / "demo_track_post.json").read_text())
    assert [v["aspect"] for v in data["videos"]] == ["9x16"]
    assert (out / data["videos"][0]["thumbnail"]).is_file()


def test_post_kit_view_and_save(client):
    """The studio's Post panel (#53): defaults, saved templates, filled text."""
    kit = client.get("/api/tracks/demo_track/post").json()
    assert kit["templates"] == {"title": None, "description": None, "tags": None}
    assert kit["defaults"]["tags"] == ["newmusic", "instrumental", "beats"]
    assert kit["videos"] == []  # nothing exported yet
    assert kit["text"].startswith(kit["title"] + "\n\n")

    body = {"title": "{title} (prod. {artist})", "description": "", "tags": ["#Lo Fi", "chill"]}
    res = client.put("/api/tracks/demo_track/post", json=body)
    assert res.status_code == 200, res.text
    kit = res.json()
    assert kit["templates"] == {
        "title": body["title"],
        "description": None,
        "tags": ["Lo Fi", "chill"],
    }
    assert kit["tags"][-2:] == ["#lofi", "#chill"]
    folder = Path(client.app.state.root) / "demo_track"
    assert json.loads((folder / "track.json").read_text())["post"] == {
        "title": body["title"],
        "tags": ["Lo Fi", "chill"],
    }

    # Clearing every field drops the section: back to the defaults.
    res = client.put("/api/tracks/demo_track/post", json={"title": " ", "tags": None})
    assert res.json()["templates"]["title"] is None
    assert "post" not in json.loads((folder / "track.json").read_text())


def test_post_kit_lists_exported_videos(client):
    body = {"aspect": "square", "style": {"preset": "datahud"}, "preview": False}
    job = _wait_job(client, client.post("/api/tracks/demo_track/render", json=body).json()["id"])
    assert job["status"] == "done", job.get("error")
    kit = client.get("/api/tracks/demo_track/post").json()
    [video] = kit["videos"]
    assert video["aspect"] == "1x1" and video["url"] == f"/api/files/demo_track/{video['file']}"
    assert client.get(video["thumbnail_url"]).headers["content-type"] == "image/jpeg"


# --- Media: clips and the timeline (#105) ---------------------------------------


def _clip_bytes(tmp_path: Path, name: str = "c.mp4", seconds: float = 1.0) -> bytes:
    import subprocess

    path = tmp_path / name
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=24"]
        + ["-t", str(seconds), "-pix_fmt", "yuv420p", str(path)],
        check=True,
    )
    return path.read_bytes()


def _manifest(client) -> dict:
    return json.loads((Path(client.app.state.root) / "demo_track" / "track.json").read_text())


@pytest.fixture()
def clip_bytes(tmp_path):
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg not installed")
    return _clip_bytes(tmp_path)


def test_clips_upload_show_in_summary_detail_and_timeline(client, clip_bytes):
    files = [("clips", ("My Clip.mp4", clip_bytes, "video/mp4"))]
    res = client.post("/api/tracks/demo_track/clips", files=files)
    assert res.status_code == 200, res.text
    media = res.json()
    assert media["clips"] == ["My-Clip.mp4"]
    assert media["timeline_mode"] == "auto"
    # The auto mix spreads the clip between the two stills.
    assert [(m["name"], m["kind"]) for m in media["timeline"]] == [
        ("01.jpg", "image"),
        ("My-Clip.mp4", "video"),
        ("02.jpg", "image"),
    ]
    assert media["timeline"][1]["error"] is None
    assert (Path(client.app.state.root) / "demo_track" / "clips" / "My-Clip.mp4").is_file()

    summary = next(t for t in client.get("/api/tracks").json() if t["id"] == "demo_track")
    assert summary["clip_count"] == 1 and summary["image_count"] == 2
    detail = client.get("/api/tracks/demo_track").json()
    assert detail["clip_count"] == 1 and detail["media"] == media
    served = client.get("/api/tracks/demo_track/clips/My-Clip.mp4")
    assert served.status_code == 200 and served.content == clip_bytes


def test_clip_upload_rejects_non_video(client):
    files = [("clips", ("notes.txt", b"hi", "text/plain"))]
    res = client.post("/api/tracks/demo_track/clips", files=files)
    assert res.status_code == 400 and "clips must be one of" in res.json()["detail"]


def test_undecodable_clip_is_flagged(client):
    files = [("clips", ("broken.mp4", b"not a video", "video/mp4"))]
    media = client.post("/api/tracks/demo_track/clips", files=files).json()
    [clip] = [m for m in media["timeline"] if m["kind"] == "video"]
    assert clip["name"] == "broken.mp4" and clip["error"]


def test_timeline_reorder_persists_and_resets(client, clip_bytes):
    client.post(
        "/api/tracks/demo_track/clips", files=[("clips", ("c.mp4", clip_bytes, "video/mp4"))]
    )
    order = ["c.mp4", "02.jpg", "01.jpg"]
    media = client.put("/api/tracks/demo_track/timeline", json={"order": order}).json()
    assert [m["name"] for m in media["timeline"]] == order
    assert media["timeline_mode"] == "manual"
    assert _manifest(client)["timeline"] == ["clips/c.mp4", "images/02.jpg", "images/01.jpg"]

    bad = client.put("/api/tracks/demo_track/timeline", json={"order": ["c.mp4", "01.jpg"]})
    assert bad.status_code == 400  # 02.jpg missing
    bad = client.put("/api/tracks/demo_track/timeline", json={"order": [*order, "x.jpg"]})
    assert bad.status_code == 400  # unknown file
    repeat = ["01.jpg", "c.mp4", "02.jpg", "c.mp4"]  # repeats are allowed, as in track.json
    media = client.put("/api/tracks/demo_track/timeline", json={"order": repeat}).json()
    assert [m["name"] for m in media["timeline"]] == repeat

    media = client.put("/api/tracks/demo_track/timeline", json={"order": None}).json()
    assert media["timeline_mode"] == "auto" and "timeline" not in _manifest(client)


def test_timeline_stays_valid_when_media_change(client, clip_bytes, tmp_path):
    """Removing or adding files keeps a manual timeline loadable (#105)."""
    client.post(
        "/api/tracks/demo_track/clips", files=[("clips", ("c.mp4", clip_bytes, "video/mp4"))]
    )
    client.put("/api/tracks/demo_track/timeline", json={"order": ["c.mp4", "02.jpg", "01.jpg"]})

    res = client.request("DELETE", "/api/tracks/demo_track/images", json={"names": ["02.jpg"]})
    assert res.status_code == 200
    assert _manifest(client)["timeline"] == ["clips/c.mp4", "images/01.jpg"]

    files = [("clips", ("d.mp4", clip_bytes, "video/mp4"))]
    media = client.post("/api/tracks/demo_track/clips", files=files).json()
    assert [m["name"] for m in media["timeline"]] == ["c.mp4", "01.jpg", "d.mp4"]

    media = client.request(
        "DELETE", "/api/tracks/demo_track/clips", json={"names": ["c.mp4", "d.mp4"]}
    ).json()
    assert media["clips"] == [] and [m["name"] for m in media["timeline"]] == ["01.jpg"]
    assert not (Path(client.app.state.root) / "demo_track" / "clips" / "c.mp4").exists()
    assert client.get("/api/tracks/demo_track").status_code == 200


def test_deleting_a_clip_drops_its_options(client, clip_bytes):
    """A deleted clip's in-point and speed leave track.json with it (#109)."""
    for name in ("c.mp4", "d.mp4"):
        client.post(
            "/api/tracks/demo_track/clips", files=[("clips", (name, clip_bytes, "video/mp4"))]
        )
    path = Path(client.app.state.root) / "demo_track" / "track.json"
    manifest = json.loads(path.read_text())
    manifest["clip_options"] = {"clips/c.mp4": {"start": 1}, "clips/d.mp4": {"speed": 2}}
    path.write_text(json.dumps(manifest))

    client.request("DELETE", "/api/tracks/demo_track/clips", json={"names": ["c.mp4"]})
    assert _manifest(client)["clip_options"] == {"clips/d.mp4": {"speed": 2}}
    client.request("DELETE", "/api/tracks/demo_track/clips", json={"names": ["d.mp4"]})
    assert "clip_options" not in _manifest(client)


def test_media_state_carries_the_art_accent(client):
    """The studio's picker shows the color Match art color takes (#148): null for
    neutral art, the first image's accent otherwise, and it follows the art."""
    from PIL import Image

    from vp.artcolor import art_accent

    assert client.get("/api/tracks/demo_track").json()["media"]["art_accent"] is None  # black
    first = Path(client.app.state.root) / "demo_track" / "images" / "01.jpg"
    Image.new("RGB", (64, 64), (30, 90, 220)).save(first)
    st = first.stat()
    os.utime(first, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
    media = client.get("/api/tracks/demo_track/media").json()
    assert media["art_accent"] == art_accent(first) is not None
    assert client.get("/api/tracks/demo_track").json()["media"] == media

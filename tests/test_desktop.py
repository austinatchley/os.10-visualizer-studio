"""`vp desktop` (#121): everything but the native window, which needs pywebview."""

import json
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

from vp import desktop

pytest.importorskip("fastapi")
pytest.importorskip("uvicorn")

from test_ui import _make_track  # noqa: E402

from vp.ui.server import Job  # noqa: E402

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    monkeypatch.setenv("VP_DESKTOP_HOME", str(tmp_path / "app-data"))


def _get(url: str):
    with urllib.request.urlopen(url, timeout=10) as res:
        return json.loads(res.read())


# --- settings ----------------------------------------------------------------------


def test_first_run_uses_defaults(tmp_path):
    settings = desktop.load_settings()
    assert settings["saved"] is False
    assert settings["tracks"] == desktop.default_folders()["tracks"]
    assert desktop.config_dir() == tmp_path / "app-data"


def test_settings_round_trip(tmp_path):
    desktop.save_settings({"tracks": "/a/tracks", "out": "/a/out", "saved": False})
    data = json.loads((tmp_path / "app-data" / "settings.json").read_text())
    assert data == {"tracks": "/a/tracks", "out": "/a/out"}
    settings = desktop.load_settings()
    assert (settings["tracks"], settings["out"], settings["saved"]) == ("/a/tracks", "/a/out", True)


@pytest.mark.parametrize("text", ["{not json", "[]", '{"tracks": 3}'])
def test_bad_settings_are_a_first_run_or_ignored(tmp_path, text):
    path = tmp_path / "settings.json"
    path.write_text(text)
    settings = desktop.load_settings(path)
    assert settings["tracks"] == desktop.default_folders()["tracks"]


# --- ffmpeg ------------------------------------------------------------------------


def _fake_ffmpeg(folder: Path, names=("ffmpeg", "ffprobe")) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    for name in names:
        (folder / desktop._exe(name)).write_text("")
    return folder


def test_find_ffmpeg_needs_both_tools(tmp_path, monkeypatch):
    monkeypatch.setitem(desktop.FFMPEG_DIRS, sys.platform, [])
    half = _fake_ffmpeg(tmp_path / "half", names=("ffmpeg",))
    full = _fake_ffmpeg(tmp_path / "full")
    env = {"PATH": f"{half}{desktop.os.pathsep}{full}"}
    assert desktop.find_ffmpeg(env) == full
    assert desktop.find_ffmpeg({"PATH": str(half)}) is None


def test_env_override_wins_and_goes_first_on_path(tmp_path, monkeypatch):
    monkeypatch.setitem(desktop.FFMPEG_DIRS, sys.platform, [])
    on_path = _fake_ffmpeg(tmp_path / "path")
    pinned = _fake_ffmpeg(tmp_path / "pinned")
    env = {"PATH": str(on_path), "VP_FFMPEG_DIR": str(pinned)}
    assert desktop.ensure_ffmpeg(env) == pinned
    assert env["PATH"].split(desktop.os.pathsep) == [str(pinned), str(on_path)]


def test_finder_launch_finds_homebrew(tmp_path, monkeypatch):
    """A Dock/Finder launch has no shell PATH; the well-known dirs still count."""
    brew = _fake_ffmpeg(tmp_path / "homebrew-bin")
    monkeypatch.setitem(desktop.FFMPEG_DIRS, sys.platform, [str(brew)])
    shell_less = tmp_path / "launchd-bin"  # stands in for /usr/bin:/bin without ffmpeg
    shell_less.mkdir()
    env = {"PATH": str(shell_less)}
    assert desktop.ensure_ffmpeg(env) == brew
    assert env["PATH"].startswith(str(brew))


def test_missing_ffmpeg_page_says_how_to_install():
    html = desktop.missing_ffmpeg_html()
    assert "needs ffmpeg" in html and "<code>" in html


def test_smoke_logger_writes_a_file(tmp_path, capsys):
    log = desktop.smoke_logger(tmp_path / "logs" / "smoke.log")
    log("smoke: one")
    log("smoke: two")
    assert (tmp_path / "logs" / "smoke.log").read_text() == "smoke: one\nsmoke: two\n"
    assert "smoke: two" in capsys.readouterr().out


# --- webview quirks ---------------------------------------------------------------


def test_wsl_turns_off_qt_gpu_compositing(monkeypatch):
    monkeypatch.setattr(desktop, "is_wsl", lambda: True)
    env: dict[str, str] = {}
    desktop.webview_env(env)
    assert env == {"QTWEBENGINE_CHROMIUM_FLAGS": "--disable-gpu"}
    own = {"QTWEBENGINE_CHROMIUM_FLAGS": "--foo"}
    desktop.webview_env(own)
    assert own == {"QTWEBENGINE_CHROMIUM_FLAGS": "--foo"}
    monkeypatch.setattr(desktop, "is_wsl", lambda: False)
    native: dict[str, str] = {}
    desktop.webview_env(native)
    assert native == {}


# --- reveal ------------------------------------------------------------------------


def test_resolve_reveal_accepts_file_urls_and_track_ids(tmp_path):
    out = tmp_path / "out"
    (out / "demo").mkdir(parents=True)
    video = out / "demo" / "demo track_vertical.mp4"
    video.write_bytes(b"")
    url = "/api/files/demo/demo%20track_vertical.mp4?t=123"
    assert desktop.resolve_reveal(out, url) == video.resolve()
    assert desktop.resolve_reveal(out, "demo") == (out / "demo").resolve()


@pytest.mark.parametrize("target", ["../secret", "/api/files/../../etc", "demo/../../x"])
def test_resolve_reveal_stays_inside_output(tmp_path, target):
    out = tmp_path / "out"
    (out / "demo").mkdir(parents=True)
    (tmp_path / "secret").write_text("")
    with pytest.raises(ValueError):
        desktop.resolve_reveal(out, target)


def test_resolve_reveal_missing(tmp_path):
    (tmp_path / "out").mkdir()
    with pytest.raises(FileNotFoundError, match="doesn't exist yet"):
        desktop.resolve_reveal(tmp_path / "out", "never-exported")


def test_reveal_command_per_platform(tmp_path, monkeypatch):
    file = tmp_path / "a.mp4"
    file.write_bytes(b"")
    monkeypatch.setattr(desktop.sys, "platform", "darwin")
    assert desktop.reveal_command(file) == ["open", "-R", str(file)]
    monkeypatch.setattr(desktop.sys, "platform", "win32")
    assert desktop.reveal_command(file) == ["explorer", f"/select,{file}"]
    monkeypatch.setattr(desktop.sys, "platform", "linux")
    assert desktop.reveal_command(file) == ["xdg-open", str(tmp_path)]


# --- the studio server ----------------------------------------------------------------


@pytest.fixture()
def studio(tmp_path):
    root = tmp_path / "tracks"
    root.mkdir()
    _make_track(root, "demo_track")
    settings = {"tracks": str(root), "out": str(tmp_path / "out"), "saved": True}
    studio = desktop.Studio(settings, tmp_path / "textures", settings_path=tmp_path / "s.json")
    studio.start()
    yield studio
    studio.stop(timeout=10)


def test_server_serves_the_studio_and_switches_folders(studio, tmp_path):
    assert "os.10" in urllib.request.urlopen(studio.url, timeout=10).read().decode()
    assert [t["id"] for t in _get(f"{studio.url}/api/tracks")] == ["demo_track"]

    other = tmp_path / "other"
    other.mkdir()
    _make_track(other, "second")
    folders = studio.set_folder("tracks", str(other))
    assert folders["tracks"] == str(other.resolve())
    # Same server and URL, new folder; the choice is remembered.
    assert [t["id"] for t in _get(f"{studio.url}/api/tracks")] == ["second"]
    assert json.loads((tmp_path / "s.json").read_text())["tracks"] == str(other.resolve())

    with pytest.raises(ValueError):
        studio.set_folder("textures", str(other))


def test_cli_folders_are_not_remembered(tmp_path):
    settings = {"tracks": str(tmp_path / "t"), "out": str(tmp_path / "o"), "saved": True}
    studio = desktop.Studio(settings, tmp_path / "textures", settings_path=None)
    studio.set_folder("out", str(tmp_path / "o2"))
    assert not (desktop.config_dir() / desktop.SETTINGS_NAME).exists()


def test_folder_switch_waits_for_running_exports(studio):
    job = Job(id="j1", track="demo_track", aspect="vertical", style={}, status="running")
    with studio.app.state.jobs_lock:
        studio.app.state.jobs[job.id] = job
    with pytest.raises(RuntimeError, match="wait for the running exports"):
        studio.set_folder("out", studio.settings["out"] + "-2")
    job.status = "done"


def test_desktop_api_reports_errors_instead_of_raising(studio):
    api = desktop.DesktopApi(studio)
    assert api.folders()["tracks"] == studio.settings["tracks"]
    res = api.reveal("../../etc/passwd")
    assert res["ok"] is False and "outside" in res["error"]
    assert api.choose_folder("nope")["ok"] is False


@needs_ffmpeg
def test_smoke_check_previews_and_exports(studio, small_exports):
    lines: list[str] = []
    assert desktop.smoke_check(studio.url, log=lines.append), lines
    assert any("preview ok" in line for line in lines)
    assert any("export ok" in line for line in lines)
    assert not desktop.smoke_check(studio.url, track="missing", log=lines.append)


def _ffmpeg_children() -> list[str]:
    if shutil.which("pgrep") is None:
        pytest.skip("pgrep not available")
    pids = subprocess.run(
        ["pgrep", "-P", str(desktop.os.getpid())], capture_output=True, text=True
    ).stdout.split()
    names = []
    for pid in pids:
        comm = subprocess.run(["ps", "-o", "comm=", "-p", pid], capture_output=True, text=True)
        names.append(comm.stdout.strip())
    return [n for n in names if "ffmpeg" in n]


@needs_ffmpeg
def test_stop_cancels_a_running_export_and_leaves_no_ffmpeg(studio):
    body = json.dumps({"aspect": "horizontal", "style": {}}).encode()
    req = urllib.request.Request(
        f"{studio.url}/api/tracks/demo_track/render",
        data=body,
        headers={"Content-Type": "application/json"},
    )
    job_id = json.loads(urllib.request.urlopen(req, timeout=10).read())["id"]
    deadline = time.monotonic() + 30
    while _get(f"{studio.url}/api/jobs/{job_id}")["status"] == "pending":
        assert time.monotonic() < deadline
        time.sleep(0.05)

    assert studio.stop(timeout=30) is True
    assert studio.app.state.jobs[job_id].status in {"cancelled", "done"}
    assert _ffmpeg_children() == []

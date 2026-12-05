"""`vp desktop`: the studio in its own native window (issue #121).

One process: the same FastAPI app `vp ui` serves runs on a uvicorn thread bound
to 127.0.0.1, and pywebview shows it in the system webview (WKWebView on macOS,
WebView2 on Windows, WebKitGTK/Qt on Linux). The studio frontend is unchanged;
it finds `window.pywebview.api` (`DesktopApi`) and only then shows the native
folder pickers and "Show in Finder" buttons, so a plain browser keeps working.

Everything except `main()` and `Studio.run_window()` is importable without
pywebview, so the logic is unit-tested in CI on Linux.
"""

from __future__ import annotations

import argparse
import json
import multiprocessing
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

APP_NAME = "os.10.vs"
SETTINGS_NAME = "settings.json"
FOLDER_KINDS = ("tracks", "out")
# A Finder/Dock launch gets launchd's minimal PATH, not the shell's, so a
# Homebrew ffmpeg is invisible unless we look where Homebrew installs it.
FFMPEG_DIRS = {
    "darwin": ["/opt/homebrew/bin", "/usr/local/bin", "/opt/local/bin"],
    "linux": ["/usr/local/bin", "/usr/bin", "/snap/bin"],
    "win32": [],
}
MISSING_FFMPEG_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><title>os.10.vs</title><style>
body{{font:15px/1.5 -apple-system,system-ui,sans-serif;background:#0d0f12;color:#d8dde3;
margin:0;display:grid;place-items:center;height:100vh}}
main{{max-width:34em;padding:2em}} h1{{font-size:1.3em}} code{{background:#1b1f25;
padding:.1em .35em;border-radius:4px}} .dim{{color:#8a939e}}</style></head>
<body><main><h1>os.10.vs needs ffmpeg</h1>
<p>The studio renders with <code>ffmpeg</code> and <code>ffprobe</code>, and neither was
found. Install them, then reopen the app:</p>
<p>{install}</p>
<p class="dim">Looked in: {searched}</p></main></body></html>"""


# --- Settings -----------------------------------------------------------------


def config_dir() -> Path:
    """Per-user app data: settings and the webview's storage."""
    override = os.environ.get("VP_DESKTOP_HOME")
    if override:
        return Path(override)
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_NAME
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / APP_NAME
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / APP_NAME


def default_folders() -> dict[str, str]:
    base = Path.home() / APP_NAME
    return {"tracks": str(base / "tracks"), "out": str(base / "out")}


def load_settings(path: Path | None = None) -> dict[str, Any]:
    """Saved folders, or the defaults with `saved: False` on a first run.

    A missing, unreadable or malformed file is a first run, not a crash."""
    path = path or config_dir() / SETTINGS_NAME
    settings: dict[str, Any] = {**default_folders(), "saved": False}
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return settings
    if not isinstance(data, dict):
        return settings
    for kind in FOLDER_KINDS:
        if isinstance(data.get(kind), str) and data[kind]:
            settings[kind] = data[kind]
    settings["saved"] = True
    return settings


def save_settings(settings: dict[str, Any], path: Path | None = None) -> None:
    path = path or config_dir() / SETTINGS_NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({k: settings[k] for k in FOLDER_KINDS}, indent=2) + "\n")
    tmp.replace(path)


# --- Bundled resources and ffmpeg ----------------------------------------------


def bundle_dir() -> Path | None:
    """The unpacked PyInstaller bundle, when running frozen."""
    meipass = getattr(sys, "_MEIPASS", None)
    return Path(meipass) if getattr(sys, "frozen", False) and meipass else None


def default_textures_dir() -> Path:
    # config.PROJECT_ROOT is the repo in a checkout and the bundle root when
    # frozen (the spec puts presets/ and textures/ there).
    from .config import PROJECT_ROOT

    return PROJECT_ROOT / "textures"


def _exe(name: str) -> str:
    return f"{name}.exe" if sys.platform == "win32" else name


def _has_ffmpeg(folder: Path) -> bool:
    return all((folder / _exe(n)).is_file() for n in ("ffmpeg", "ffprobe"))


def ffmpeg_search_dirs(env: dict[str, str] | None = None) -> list[Path]:
    """Where to look for ffmpeg + ffprobe, in priority order."""
    env = os.environ if env is None else env
    dirs: list[Path] = []
    if env.get("VP_FFMPEG_DIR"):
        dirs.append(Path(env["VP_FFMPEG_DIR"]))
    bundle = bundle_dir()
    if bundle is not None:
        dirs.append(bundle / "ffmpeg")
    dirs += [Path(p) for p in env.get("PATH", "").split(os.pathsep) if p]
    dirs += [Path(p) for p in FFMPEG_DIRS.get(sys.platform, [])]
    return list(dict.fromkeys(dirs))


def find_ffmpeg(env: dict[str, str] | None = None) -> Path | None:
    """The first folder holding both ffmpeg and ffprobe, or None."""
    return next((d for d in ffmpeg_search_dirs(env) if _has_ffmpeg(d)), None)


def ensure_ffmpeg(env: dict[str, str] | None = None) -> Path | None:
    """Put the found ffmpeg first on PATH (the engine calls it by name).

    Child processes, including the render worker pool, inherit it."""
    env = os.environ if env is None else env
    folder = find_ffmpeg(env)
    if folder is not None:
        parts = [p for p in env.get("PATH", "").split(os.pathsep) if p and Path(p) != folder]
        env["PATH"] = os.pathsep.join([str(folder), *parts])
    return folder


def missing_ffmpeg_html() -> str:
    install = {
        "darwin": "<code>brew install ffmpeg</code> (from <a href='https://brew.sh'>brew.sh</a>)",
        "win32": "<code>winget install Gyan.FFmpeg</code>",
    }.get(sys.platform, "<code>sudo apt install ffmpeg</code> or your distro's package")
    searched = ", ".join(f"<code>{d}</code>" for d in ffmpeg_search_dirs()) or "nothing"
    return MISSING_FFMPEG_HTML.format(install=install, searched=searched)


# --- Webview quirks --------------------------------------------------------------


def is_wsl() -> bool:
    if sys.platform != "linux":
        return False
    if os.environ.get("WSL_DISTRO_NAME"):
        return True
    try:
        return "microsoft" in Path("/proc/version").read_text().lower()
    except OSError:
        return False


def webview_env(env: dict[str, str] | None = None) -> None:
    """Under WSLg, Qt WebEngine's GPU compositing can't import dma-bufs and
    paints a black window; software compositing works. Respect a user's own flags."""
    env = os.environ if env is None else env
    if is_wsl() and "QTWEBENGINE_CHROMIUM_FLAGS" not in env:
        env["QTWEBENGINE_CHROMIUM_FLAGS"] = "--disable-gpu"


# --- Reveal in Finder/Explorer -----------------------------------------------------


def reveal_command(path: Path) -> list[str]:
    """Open the file manager on `path`, selecting it where the OS can."""
    if sys.platform == "darwin":
        return ["open", "-R", str(path)]
    if sys.platform == "win32":
        return ["explorer", f"/select,{path}"]
    return ["xdg-open", str(path if path.is_dir() else path.parent)]


def resolve_reveal(out: Path, target: str) -> Path:
    """Map a studio reference to a path inside the output folder.

    `target` is an `/api/files/...` URL (a job's video, a thumbnail) or a path
    relative to the output folder (a track id). Anything that escapes it, or
    doesn't exist, is refused."""
    rel = target.split("?", 1)[0]
    rel = rel.removeprefix("/api/files/").lstrip("/")
    root = out.resolve()
    path = (root / urllib.request.url2pathname(rel)).resolve()
    if not path.is_relative_to(root):
        raise ValueError("outside the output folder")
    if not path.exists():
        raise FileNotFoundError(f"{rel or 'output folder'} doesn't exist yet")
    return path


# --- Server -----------------------------------------------------------------------


class SwappableApp:
    """An ASGI app that forwards to the current studio app.

    Changing the tracks or output folder builds a new `create_app` and swaps it
    in, so one server (and one window URL) lives for the whole session."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        await self.app(scope, receive, send)


def free_port(host: str = "127.0.0.1") -> int:
    with socket.socket() as sock:
        sock.bind((host, 0))
        return sock.getsockname()[1]


def wait_until_up(url: str, timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while True:
        try:
            with urllib.request.urlopen(f"{url}/api/boot", timeout=2) as res:
                if res.status == 200:
                    return
        except (urllib.error.URLError, OSError):
            pass
        if time.monotonic() > deadline:
            raise RuntimeError(f"the studio server did not start at {url}")
        time.sleep(0.05)


def active_jobs(app) -> list:
    with app.state.jobs_lock:
        jobs = list(app.state.jobs.values())
    return [j for j in jobs if j.status in ("pending", "running")]


def stop_renders(app, timeout: float = 30.0) -> bool:
    """Cancel every job and wait until nothing renders (ffmpeg and workers exit).

    Cancelling kills a running export's ffmpeg pipeline and worker pool; a
    synchronous preview has no cancel hook but is a few seconds long, so
    holding both render lanes means it finished. True if all stopped in time."""
    from .ui import server

    with app.state.jobs_lock:
        jobs = list(app.state.jobs.values())
    for job in jobs:
        job.cancel.set()
    deadline = time.monotonic() + timeout
    while active_jobs(app) and time.monotonic() < deadline:
        time.sleep(0.05)
    held = []
    try:
        for lock in (server._export_lock, server._preview_lock):
            if not lock.acquire(timeout=max(0.0, deadline - time.monotonic())):
                return False
            held.append(lock)
        return not active_jobs(app)
    finally:
        for lock in held:
            lock.release()


class Studio:
    """The server side of the desktop app: settings, folders, and the server thread."""

    def __init__(
        self,
        settings: dict[str, Any],
        textures: Path,
        settings_path: Path | None = None,
        host: str = "127.0.0.1",
        port: int | None = None,
    ):
        self.settings = settings
        self.textures = textures
        self.settings_path = settings_path
        self.host = host
        self.port = port or free_port(host)
        self.url = f"http://{host}:{self.port}"
        self.asgi = SwappableApp(self._build())
        self.server = None
        self.thread: threading.Thread | None = None
        self.window = None
        self.lock = threading.Lock()

    @property
    def app(self):
        return self.asgi.app

    def _build(self):
        from .ui.server import create_app

        for kind in FOLDER_KINDS:
            Path(self.settings[kind]).mkdir(parents=True, exist_ok=True)
        return create_app(self.settings["tracks"], self.settings["out"], self.textures)

    def start(self) -> None:
        import uvicorn

        config = uvicorn.Config(
            self.asgi, host=self.host, port=self.port, log_level="warning", lifespan="off"
        )
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, name="vp-server", daemon=True)
        self.thread.start()
        wait_until_up(self.url)

    def stop(self, timeout: float = 30.0) -> bool:
        """Stop renders, then the server. True if every render stopped in time."""
        clean = stop_renders(self.app, timeout)
        if self.server is not None:
            self.server.should_exit = True
        if self.thread is not None:
            self.thread.join(timeout=10)
        return clean

    def folders(self) -> dict[str, Any]:
        return {kind: self.settings[kind] for kind in FOLDER_KINDS}

    def set_folder(self, kind: str, path: str) -> dict[str, Any]:
        """Point the studio at a new folder; refused while renders are running."""
        if kind not in FOLDER_KINDS:
            raise ValueError(f"unknown folder kind: {kind!r}")
        with self.lock:
            if active_jobs(self.app):
                raise RuntimeError("wait for the running exports to finish (or cancel them)")
            previous = self.settings[kind]
            self.settings[kind] = str(Path(path).expanduser().resolve())
            try:
                new_app = self._build()
            except OSError:
                self.settings[kind] = previous
                raise
            self.asgi.app = new_app
            if self.settings_path is not None:
                save_settings(self.settings, self.settings_path)
            self.settings["saved"] = True
        return self.folders()

    def reveal(self, target: str) -> str:
        path = resolve_reveal(Path(self.settings["out"]), target)
        subprocess.Popen(reveal_command(path), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return str(path)


class DesktopApi:
    """Methods the studio calls as `window.pywebview.api.<name>(...)`.

    pywebview exposes public methods only; state stays in `_studio`. Every
    call returns `{ok, ...}` instead of raising, so the studio can toast errors."""

    def __init__(self, studio: Studio):
        self._studio = studio

    def folders(self) -> dict[str, Any]:
        return {"ok": True, **self._studio.folders()}

    def choose_folder(self, kind: str) -> dict[str, Any]:
        window = self._studio.window
        if kind not in FOLDER_KINDS or window is None:
            return {"ok": False, "error": f"unknown folder kind: {kind!r}"}
        picked = _pick_folder(window, self._studio.settings[kind])
        if not picked:
            return {"ok": False, "cancelled": True}
        try:
            folders = self._studio.set_folder(kind, picked)
        except (OSError, RuntimeError, ValueError) as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "changed": True, **folders}

    def reveal(self, target: str) -> dict[str, Any]:
        try:
            return {"ok": True, "path": self._studio.reveal(target)}
        except (OSError, ValueError) as exc:
            return {"ok": False, "error": str(exc)}


def _pick_folder(window, start: str) -> str | None:
    import webview

    folder_dialog = webview.FileDialog.FOLDER
    result = window.create_file_dialog(folder_dialog, directory=start)
    if not result:
        return None
    return result[0] if isinstance(result, list | tuple) else str(result)


# --- Smoke test (CI) ---------------------------------------------------------------


def smoke_check(url: str, track: str | None = None, log=print) -> bool:
    """Boot data, the track list, then a preview and a square export of one track.

    The preview runs ffmpeg; the export (of a track of 8 s or more) also runs
    the reactive worker pool, which is what breaks in a frozen app when hidden
    imports or `freeze_support` are missing."""

    def call(path: str, body: dict | None = None, timeout: float = 30):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(
            url + path, data=data, headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(req, timeout=timeout) as res:
            return json.loads(res.read())

    try:
        boot = call("/api/boot")
        log(f"smoke: boot ok ({len(boot['fields'])} style fields)")
        tracks = [t["id"] for t in call("/api/tracks") if not t.get("error")]
        log(f"smoke: {len(tracks)} tracks")
        if track is None and not tracks:
            return True
        track = track or tracks[0]
        if track not in tracks:
            raise LookupError(f"track {track!r} not found")
        body = {"aspect": "square", "style": {}}
        result = call(f"/api/tracks/{track}/preview", body, timeout=300)
        log(f"smoke: preview ok {result['url']}")
        job = call(f"/api/tracks/{track}/render", body)["id"]
        deadline = time.monotonic() + 900
        while (status := call(f"/api/jobs/{job}"))["status"] in ("pending", "running"):
            if time.monotonic() > deadline:
                raise TimeoutError("export did not finish in 15 min")
            time.sleep(0.5)
        if status["status"] not in ("done", "skipped"):
            raise RuntimeError(f"export {status['status']}: {status['error']}")
        if "\\" in (status["url"] or ""):
            raise ValueError(f"export URL has a backslash: {status['url']}")
        log(f"smoke: export ok {status['url']}")
        return True
    except Exception as exc:  # noqa: BLE001 - report any failure as a failed smoke test
        log(f"smoke: FAILED {type(exc).__name__}: {exc}")
        return False


def smoke_logger(path: Path):
    """Print to the console (when there is one) and append to `path`.

    A windowed Windows build has no stdout, so CI reads the log file instead."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("")

    def log(line: str) -> None:
        if sys.stdout is not None:
            print(line, flush=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")

    return log


# --- Entry point ----------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="vp desktop", description=__doc__.splitlines()[0])
    add_arguments(parser)
    return parser


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--tracks", help="tracks folder for this launch (not remembered)")
    parser.add_argument("--out", help="output folder for this launch (not remembered)")
    parser.add_argument("--textures", help="texture library (default: the bundled one)")
    parser.add_argument(
        "--smoke",
        action="store_true",
        help="open the window, check the API, preview and export one track, then quit (CI)",
    )
    parser.add_argument("--smoke-track", help="track id for --smoke (default: the first)")
    parser.add_argument("--debug", action="store_true", help="enable the webview inspector")


def run(args: argparse.Namespace) -> int:
    try:
        import webview
    except ModuleNotFoundError as exc:  # pragma: no cover - env-dependent
        hint = "the desktop app needs optional deps: pip install -e '.[desktop]'"
        raise ValueError(hint) from exc

    webview_env()
    storage = config_dir() / "webview"
    if ensure_ffmpeg() is None:
        webview.create_window(APP_NAME, html=missing_ffmpeg_html(), width=720, height=480)
        webview.start(private_mode=False, storage_path=str(storage))
        return 1

    settings_path = config_dir() / SETTINGS_NAME
    settings = load_settings(settings_path)
    first_run = not settings["saved"]
    for kind in FOLDER_KINDS:
        if getattr(args, kind):
            settings[kind] = str(Path(getattr(args, kind)).expanduser().resolve())
    # Command-line folders are for this launch only; don't save them over the
    # user's choice.
    persist = None if (args.tracks or args.out) else settings_path
    textures = Path(args.textures) if args.textures else default_textures_dir()

    studio = Studio(settings, textures, settings_path=persist)
    studio.start()
    api = DesktopApi(studio)
    window = webview.create_window(
        APP_NAME, studio.url, js_api=api, width=1440, height=1000, min_size=(900, 600)
    )
    studio.window = window
    result = {"ok": True}
    log = smoke_logger(config_dir() / "smoke.log") if args.smoke else print

    def started() -> None:
        if args.smoke:
            result["ok"] = smoke_check(studio.url, args.smoke_track, log=log)
            window.destroy()
        elif first_run and persist is not None:
            # Ask once where the tracks live; cancelling keeps ~/os.10.vs.
            picked = api.choose_folder("tracks")
            if not picked.get("changed"):
                save_settings(settings, persist)
            window.load_url(studio.url)

    webview.start(started, private_mode=False, storage_path=str(storage), debug=args.debug)
    clean = studio.stop()
    if args.smoke:
        log(f"smoke: renders stopped cleanly: {clean}")
    return 0 if (result["ok"] and clean) else 1


def main(argv: list[str] | None = None) -> int:
    multiprocessing.freeze_support()
    return run(build_parser().parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())

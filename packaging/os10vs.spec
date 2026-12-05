# PyInstaller spec for the os.10.vs desktop app (#121). See packaging/README.md.
#
#   pyinstaller --noconfirm packaging/os10vs.spec
#
# macOS: dist/os.10.vs.app. Linux/Windows: dist/os.10.vs/ (a folder app).
# VP_BUNDLE_FFMPEG=/dir/with/ffmpeg+ffprobe bundles those binaries (see the
# README for the licensing caveat); without it the app finds ffmpeg at runtime.
import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).parent  # noqa: F821 - SPECPATH is set by PyInstaller
NAME = "os.10.vs"

datas = [
    (str(ROOT / "presets"), "presets"),
    (str(ROOT / "textures"), "textures"),
    (str(ROOT / "vp" / "ui" / "static"), "vp/ui/static"),
    (str(ROOT / "vp" / "assets"), "vp/assets"),
]
datas += collect_data_files("librosa")

binaries = []
bundle_ffmpeg = os.environ.get("VP_BUNDLE_FFMPEG")
if bundle_ffmpeg:
    exe = ".exe" if sys.platform == "win32" else ""
    for tool in ("ffmpeg", "ffprobe"):
        binaries.append((str(Path(bundle_ffmpeg) / f"{tool}{exe}"), "ffmpeg"))

hiddenimports = collect_submodules("vp") + collect_submodules("uvicorn")

excludes = ["tkinter", "matplotlib", "IPython", "pytest"]
if sys.platform != "linux":
    # macOS/Windows use the system webview; never ship a Qt webview by accident.
    excludes += ["PyQt5", "PyQt6", "PySide2", "PySide6", "qtpy"]

a = Analysis(  # noqa: F821
    [str(ROOT / "packaging" / "os10vs.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=excludes,
    noarchive=False,
)
pyz = PYZ(a.pure)  # noqa: F821
exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=NAME,
    console=False,
    argv_emulation=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name=NAME)  # noqa: F821

if sys.platform == "darwin":
    app = BUNDLE(  # noqa: F821
        coll,
        name=f"{NAME}.app",
        bundle_identifier="io.github.austinatchley.os10vs",
        info_plist={
            "CFBundleDisplayName": NAME,
            "CFBundleShortVersionString": "0.1.0",
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "12.0",
        },
    )

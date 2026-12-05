# Desktop app packaging (#121)

`vp desktop` runs the studio in a native window (pywebview over the system
webview; see `vp/desktop.py`). This folder turns it into a double-clickable app.

| File | What |
|---|---|
| `os10vs.py` | Frozen entry point: `multiprocessing.freeze_support()`, then `vp.desktop.main()` |
| `os10vs.spec` | PyInstaller spec: a folder app (`os.10.vs.exe` on Windows), plus `os.10.vs.app` on macOS |

## Build

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e ".[desktop]" "pyinstaller>=6.10"
pyinstaller --noconfirm packaging/os10vs.spec
open dist/os.10.vs.app            # macOS
dist\os.10.vs\os.10.vs.exe         # Windows: a folder app; ship the whole folder
```

Windows uses WebView2, which ships with Windows 10 and 11. The build is a windowed
exe: launched from a shell it returns at once, so scripts wait for it with
`Start-Process -Wait`. With `--smoke` it also writes `smoke.log` to the app-data
folder, because a windowed exe has no stdout.

Smoke-test a build without clicking anything (CI does this on `macos-latest` and
`windows-latest`, and uploads both builds as artifacts; see
`.github/workflows/desktop.yml`):

```bash
python scripts/make_fixtures.py
dist/os.10.vs.app/Contents/MacOS/os.10.vs --smoke --smoke-track d_short \
  --tracks fixtures --out /tmp/vp-smoke
```

`--smoke` opens the window, checks `/api/boot` and `/api/tracks`, renders a preview
and a square export (an 8 s track is enough to start the frozen worker pool), closes
the window, and exits non-zero if anything failed or a render did not stop. On Linux
the same spec builds `dist/os.10.vs/os.10.vs`; it needs WebKitGTK (`python3-gi`,
`gir1.2-webkit2-4.1`) or `pip install "pywebview[qt]"`. Under WSL the app sets
`QTWEBENGINE_CHROMIUM_FLAGS=--disable-gpu` (unless you set it yourself): WSLg's GPU
compositing paints Qt WebEngine black. pip's Qt WebEngine can't play H.264, so the
preview videos stay black in the Qt fallback; macOS and Windows play them natively.

## ffmpeg: found, not bundled

The app does **not** bundle ffmpeg by default. At launch it looks, in order, in
`$VP_FFMPEG_DIR`, a bundled `ffmpeg/` folder, `PATH`, and the Homebrew/MacPorts
folders (`/opt/homebrew/bin`, `/usr/local/bin`, `/opt/local/bin`). The last group
matters because an app started from Finder or the Dock gets launchd's minimal `PATH`,
not your shell's. If nothing is found, the window explains how to install it
(`brew install ffmpeg`).

Why: the common macOS builds (Homebrew, evermeet.cx) are GPL because they include
libx264, which the renderer needs for H.264. Shipping one makes the app a GPL
redistribution, with source-offer obligations, and adds about 80 MB. That's fine for a
personal build but not worth taking on for v1. To bundle anyway for your own machine,
point the build at a folder that holds `ffmpeg` and `ffprobe`:

```bash
VP_BUNDLE_FFMPEG=/opt/homebrew/bin pyinstaller --noconfirm packaging/os10vs.spec
```

Homebrew's binaries link Homebrew dylibs, so copy a static build if the app should
run on a Mac without Homebrew. HUD text is a Pillow PNG, so no `drawtext` build is
needed.

## Signing and notarization (not needed for local use)

Unsigned local builds run after a right-click → **Open** the first time (or
`xattr -dr com.apple.quarantine dist/os.10.vs.app`). To distribute:

1. Get a **Developer ID Application** certificate (Apple Developer Program).
2. Sign every binary inside out, with the hardened runtime:
   `codesign --deep --force --options runtime --timestamp
   --entitlements packaging/entitlements.plist --sign "Developer ID Application: …"
   dist/os.10.vs.app`. The entitlements need
   `com.apple.security.cs.allow-unsigned-executable-memory` and
   `com.apple.security.cs.disable-library-validation` (numba/llvmlite JIT and the
   bundled Python extension modules).
3. Zip and notarize: `ditto -c -k --keepParent dist/os.10.vs.app os.10.vs.zip`, then
   `xcrun notarytool submit os.10.vs.zip --keychain-profile <profile> --wait`.
4. Staple: `xcrun stapler staple dist/os.10.vs.app`.

The entitlements file and a signing CI step come later, when there's a release to ship.

## Notes

- Folder choices persist in `~/Library/Application Support/os.10.vs/settings.json`
  (`%APPDATA%\os.10.vs` on Windows, `~/.config/os.10.vs` on Linux). First launch
  asks for the tracks folder; cancelling uses `~/os.10.vs/tracks` and `~/os.10.vs/out`.
- `--tracks`/`--out` on the command line apply to that launch only and are not saved.
- Presets, the texture library, fonts, and the studio's static files are bundled
  (`config.PROJECT_ROOT` resolves to the bundle root when frozen).

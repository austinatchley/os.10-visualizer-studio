"""Publishing credentials (#119): one JSON file per platform in the user's
config dir (`$VP_CONFIG_DIR`, else `$XDG_CONFIG_HOME/vp`, else `~/.config/vp`),
mode 600. Never in the repo, a track folder, or `track.json`."""

from __future__ import annotations

import json
import os
from pathlib import Path


def config_dir() -> Path:
    if os.environ.get("VP_CONFIG_DIR"):
        return Path(os.environ["VP_CONFIG_DIR"])
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "vp"


def path(name: str) -> Path:
    return config_dir() / f"{name}.json"


def load(name: str) -> dict | None:
    p = path(name)
    return json.loads(p.read_text()) if p.is_file() else None


def save(name: str, data: dict) -> Path:
    folder = config_dir()
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = path(name)
    tmp = target.with_name(target.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    os.replace(tmp, target)
    return target


def require(name: str, hint: str) -> dict:
    data = load(name)
    if data is None:
        raise ValueError(f"not signed in to {name}: run `{hint}`")
    return data

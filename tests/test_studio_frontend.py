"""Static checks on the studio frontend (#29): the files the browser loads exist,
and the vendored Lit matches package.json. No browser needed."""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "vp" / "ui" / "static"


def test_vendored_lit_matches_package_json():
    pinned = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))["devDependencies"][
        "lit"
    ]
    banner = (STATIC / "vendor" / "lit.js").read_text(encoding="utf-8").splitlines()[0]
    assert f"Lit {pinned} " in banner, "rerun `node scripts/vendor_lit.mjs` after bumping lit"


def test_module_imports_resolve():
    """Every import is a relative path to a file that exists: no bare specifiers
    (they would need an import map, which older desktop WebKit lacks)."""
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert "importmap" not in html
    for module in STATIC.rglob("*.js"):
        if "vendor" in module.parts:
            continue
        for spec in re.findall(
            r'^import .*? from "([^"]+)";', module.read_text(encoding="utf-8"), re.M | re.S
        ):
            assert spec.startswith("."), f"{module.name}: bare import {spec}"
            assert (module.parent / spec).resolve().is_file(), f"{module.name}: {spec}"


def test_every_custom_element_is_defined_and_boxless():
    app = (STATIC / "app.js").read_text(encoding="utf-8")
    defined = set(re.findall(r'"(vs-[a-z-]+)":', app))
    used = set(
        re.findall(
            r"<(vs-[a-z-]+)", "".join(p.read_text(encoding="utf-8") for p in STATIC.rglob("*.*"))
        )
    )
    assert used <= defined, used - defined
    css = (STATIC / "styles.css").read_text(encoding="utf-8")
    contents_rule = re.search(r"((?:vs-[a-z-]+,\s*)*vs-[a-z-]+)\s*\{\s*display: contents;", css)[1]
    assert defined == {s.strip() for s in contents_rule.split(",")}

import pytest

from vp.config import (
    STYLE_FIELDS,
    resolve_hook,
    resolve_overrides,
    resolve_style,
)


def test_default_is_the_datahud_look():
    """#88: no options set renders the data-HUD look."""
    style = resolve_style()
    assert style["preset"] == "datahud"
    assert style["beats_per_cut"] == 8
    assert style["fps"] == 30
    assert style["spectrum"] is True
    assert style["backplate"] > 0
    assert style["dim"] > 0
    assert style["show_title"] is True
    assert style["watermark"] is False


def test_preset_names_lead_with_the_default():
    from vp.config import preset_names

    names = preset_names()
    assert names[0] == "datahud"
    assert "vgm" in names
    assert not {"clean", "punchy", "balanced", "auto"} & set(names)


@pytest.mark.parametrize("name", ["clean", "punchy", "balanced", "auto"])
def test_retired_presets_fall_back_to_the_default_with_a_warning(name):
    with pytest.warns(UserWarning, match="retired"):
        style = resolve_style({"preset": name, "grain": 0.3})
    assert style["preset"] == "datahud"
    assert style["grain"] == 0.3  # explicit values still apply


def test_vgm_layers_on_the_default_look():
    style = resolve_style(preset="vgm")
    assert style["preset"] == "vgm"
    assert style["watermark"] is True
    assert style["spectrum"] is True  # inherited from the default


def test_track_style_overrides_preset():
    style = resolve_style({"beats_per_cut": 4, "zoom": 0.2})
    assert style["beats_per_cut"] == 4
    assert style["zoom"] == 0.2


def test_flags_win_over_track_style():
    style = resolve_style({"beats_per_cut": 4}, flags={"beats_per_cut": 2, "preset": "vgm"})
    assert style["beats_per_cut"] == 2


def test_flags_pick_preset():
    style = resolve_style(flags={"preset": "vgm"})
    assert style["preset"] == "vgm"


def test_unknown_preset_raises():
    with pytest.raises(ValueError, match="unknown preset"):
        resolve_style(preset="nope")


def test_contrast_range_raises():
    with pytest.raises(ValueError, match="contrast"):
        resolve_style(flags={"contrast": 0.1})
    with pytest.raises(ValueError, match="contrast"):
        resolve_style(flags={"contrast": 3.0})


def test_beat_punch_range_raises():
    with pytest.raises(ValueError, match="beat_punch"):
        resolve_style(flags={"beat_punch": -0.1})
    with pytest.raises(ValueError, match="beat_punch"):
        resolve_style(flags={"beat_punch": 0.5})


def test_vignette_and_grain_validation():
    with pytest.raises(ValueError, match="vignette"):
        resolve_style(flags={"vignette": 1.5})
    with pytest.raises(ValueError, match="grain"):
        resolve_style(flags={"grain": -0.2})


def test_saturation_default_is_neutral():
    assert resolve_style()["saturation"] == 1.0
    assert resolve_style({"saturation": 0.0})["saturation"] == 0.0


def test_saturation_range_raises():
    with pytest.raises(ValueError, match="saturation"):
        resolve_style(flags={"saturation": -0.1})
    with pytest.raises(ValueError, match="saturation"):
        resolve_style(flags={"saturation": 2.5})


def test_analog_grade_validation():
    assert resolve_style({"grade": "analog"})["grade"] == "analog"
    with pytest.raises(ValueError, match="grade"):
        resolve_style(flags={"grade": "vhs"})


def test_texture_blend_validation():
    with pytest.raises(ValueError, match="texture_blend"):
        resolve_style(flags={"texture_blend": "burn"})
    assert resolve_style(flags={"texture_blend": "overlay"})["texture_blend"] == "overlay"


def test_texture_path_stringified():
    assert resolve_style(flags={"texture": "/tmp/grain.png"})["texture"] == "/tmp/grain.png"


def test_numeric_choices_accept_string_payloads():
    assert resolve_style({"supersample": "2"})["supersample"] == 2
    assert resolve_style({"fps": "30"})["fps"] == 30
    with pytest.raises(ValueError, match="supersample"):
        resolve_style({"supersample": "9"})


def test_invalid_fps_raises():
    with pytest.raises(ValueError, match="fps"):
        resolve_style(flags={"fps": 25})


def test_unknown_track_style_key_raises():
    with pytest.raises(ValueError, match="unknown style keys"):
        resolve_style({"nope": 1})


def test_hook_defaults_to_full():
    hook = resolve_hook()
    assert hook["mode"] == "full"  # hook windows are opt-in (#151)
    assert hook["target"] == 45.0


def test_hook_full_mode():
    assert resolve_hook({"mode": "full"})["mode"] == "full"


@pytest.mark.parametrize(
    "track, forced, flags, mode",
    [
        ({"mode": "auto"}, None, {}, "auto"),
        ({}, None, {"mode": "auto"}, "auto"),
        ({"count": 2}, None, {}, "auto"),  # several windows only make sense as hooks
        ({"count": 1}, None, {}, "full"),
        ({"mode": "full", "count": 2}, None, {}, "full"),  # an explicit mode wins
        ({"count": 2}, {"mode": "full"}, {}, "full"),
        ({"count": 2}, None, {"mode": "full"}, "full"),
        ({}, None, {"count": 1}, "auto"),  # --hooks N asks for hooks
        ({"mode": "full"}, None, {"count": 2}, "auto"),
        ({"start": 10, "end": 50}, None, {"count": 2}, "manual"),
    ],
)
def test_hook_mode_resolution(track, forced, flags, mode):
    assert resolve_hook(track, {"hook": forced}, flags)["mode"] == mode


def test_hooks_flag_conflicts_with_hook_full():
    with pytest.raises(ValueError, match="--hook full"):
        resolve_hook(flags={"mode": "full", "count": 2})


def test_hook_manual_mode():
    hook = resolve_hook({"start": 10, "end": 50})
    assert hook["mode"] == "manual"
    assert (hook["start"], hook["end"]) == (10.0, 50.0)


def test_hook_partial_raises():
    with pytest.raises(ValueError, match="together"):
        resolve_hook({"start": 10})


def test_hook_target_clamped():
    assert resolve_hook({"target": 999})["target"] == 60.0
    assert resolve_hook({"target": 1})["target"] == 30.0


def test_hook_count_defaults_and_validates():
    assert resolve_hook()["count"] == 1
    assert resolve_hook({"count": 3})["count"] == 3
    assert resolve_hook({"count": 1}, flags={"count": 2})["count"] == 2
    for bad in (0, 4, 1.5, "2", True):
        with pytest.raises(ValueError, match="hook count"):
            resolve_hook({"count": bad})


def test_hook_target_limited_by_duration():
    assert resolve_hook(duration=20)["target"] == 20.0


def test_overrides_bpm_validation():
    with pytest.raises(ValueError, match="bpm"):
        resolve_overrides({"bpm": 0})


def test_overrides_cuts_sorted():
    overrides = resolve_overrides({"cuts": [10, 4, 7]})
    assert overrides["cuts"] == [4.0, 7.0, 10.0]


def test_overrides_tempo_multiplier_validation():
    with pytest.raises(ValueError, match="tempo_multiplier"):
        resolve_overrides({"tempo_multiplier": 3})


def test_numeric_style_fields_declare_bounds():
    for key, spec in STYLE_FIELDS.items():
        if spec["type"] in {"int", "float"}:
            assert "min" in spec, f"{key} is missing min"
            assert "max" in spec, f"{key} is missing max"


def test_beats_per_cut_slider_range():
    spec = STYLE_FIELDS["beats_per_cut"]
    assert spec["type"] == "int"
    assert spec["min"] < spec["max"]
    assert spec["max"] >= 16


def test_beats_per_cut_max_validation():
    with pytest.raises(ValueError, match="beats_per_cut"):
        resolve_style({"beats_per_cut": 999})


def test_font_choice_validation():
    assert resolve_style({"font": "tiny5"})["font"] == "tiny5"
    assert resolve_style({"meta_font": "auto"})["meta_font"] == "auto"
    with pytest.raises(ValueError, match="font"):
        resolve_style({"font": "nope"})


def test_text_controls_validation():
    assert resolve_style({"text_case": "upper"})["text_case"] == "upper"
    assert resolve_style({"tracking": 0.1})["tracking"] == 0.1
    with pytest.raises(ValueError, match="text_case"):
        resolve_style({"text_case": "title"})
    with pytest.raises(ValueError, match="tracking"):
        resolve_style({"tracking": 0.9})


def test_vgm_preset_loads():
    style = resolve_style(preset="vgm")
    assert style["preset"] == "vgm"
    assert style["grade"] == "sunset"
    assert style["show_title"] is False
    assert style["watermark"] is True
    assert style["watermark_text"] == "postbag"
    assert style["watermark_font"] == "anton"


def test_vgm_grade_validation():
    with pytest.raises(ValueError, match="grade"):
        resolve_style({"grade": "vhs"})
    assert resolve_style({"grade": "night"})["grade"] == "night"


def test_watermark_text_is_stringable():
    assert resolve_style({"watermark_text": "xyz"})["watermark_text"] == "xyz"
    # null falls back to the default text; `watermark: false` turns it off (#92)
    assert resolve_style({"watermark_text": None})["watermark_text"] == "postbag"


def test_vgm_numeric_bounds_validation():
    with pytest.raises(ValueError, match="watermark_opacity"):
        resolve_style({"watermark_opacity": 0.9})
    with pytest.raises(ValueError, match="watermark_x"):
        resolve_style({"watermark_x": 1.5})


def test_no_call_site_style_defaults():
    """Style defaults live only in DEFAULT_STYLE (issue #50): consumers index the
    resolved style instead of re-stating fallbacks like `style.get("zoom", 0.1)`."""
    import re
    from pathlib import Path

    import vp

    pattern = re.compile(r"style\.get\(\s*[\"'][a-z_]+[\"']\s*,|style\.get\([^)]*\)\s+or\s")
    offenders = [
        f"{path.name}:{n}: {line.strip()}"
        for path in Path(vp.__file__).parent.rglob("*.py")
        for n, line in enumerate(path.read_text().splitlines(), 1)
        if pattern.search(line) and "DEFAULT_STYLE" not in line
    ]
    assert offenders == []


def test_vgm_config_defaults_match_default_style():
    from dataclasses import fields

    from vp.config import DEFAULT_STYLE
    from vp.hud import VgmConfig

    cfg = VgmConfig()
    assert {f.name: getattr(cfg, f.name) for f in fields(cfg)} == {
        f.name: DEFAULT_STYLE[f.name] for f in fields(cfg)
    }
    assert VgmConfig.from_style(resolve_style()) == cfg


def test_retired_waveform_key_is_dropped_with_a_warning():
    """#87: older track.json files that still set `waveform` keep loading."""
    with pytest.warns(UserWarning, match="style.waveform"):
        style = resolve_style({"waveform": True, "grain": 0.2})
    assert "waveform" not in style
    assert style["grain"] == 0.2

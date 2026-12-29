"""A learned look inside ``edit_style``: absent when unset, carried whole when set."""

import pytest

from src.clip_presets import PresetError, clean_settings
from src.edit_fx.contracts import EditStyle
from src.edit_fx.settings import edit_style_schema, read_edit_style

LOOK = {"captions": {"font": "Anton", "case": "upper", "highlight": "spoken", "position": 0.7}, "title": {"show": False},
        "pace": "fast", "notes": "Cuts every three seconds."}


def test_styles_without_a_look_are_written_as_before():
    style = EditStyle(intensity="bold")
    assert style.to_json() == {"intensity": "bold"}
    assert "look" not in style.model_dump() and '"look"' not in style.model_dump_json()
    assert "look" not in {setting["key"] for setting in edit_style_schema()}


def test_a_preset_keeps_the_whole_look_and_a_project_reads_it_back():
    saved = clean_settings({"edit_style": {"intensity": "bold", "look": LOOK}})["edit_style"]
    assert saved["look"]["captions"]["font"] == "Anton" and saved["look"]["captions"]["size"] == 66
    style = read_edit_style(saved)
    assert style.look.title.show is False and style.to_json() == saved
    assert style.fingerprint() != EditStyle(intensity="bold").fingerprint()


@pytest.mark.parametrize("look", [{"captions": {"size": 9000}}, {"captions": {"color": "red"}}, {"css": "x"}])
def test_a_wrong_look_is_refused_in_a_request_and_dropped_from_storage(look):
    with pytest.raises(PresetError):
        clean_settings({"edit_style": {"intensity": "bold", "look": look}})
    stored = read_edit_style({"intensity": "bold", "look": look})
    assert stored.intensity == "bold"

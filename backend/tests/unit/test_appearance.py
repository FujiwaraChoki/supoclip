import base64
import json

import pytest

from src import appearance
from src.appearance import (
    AppearanceError,
    DEFAULT_HOOK_OFFSET_PX,
    _persist_overlays,
    normalize_settings,
    overlay_file_path,
    render_layout,
    select_overlays,
)


PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"pixels"


def _data_url(payload: bytes = PNG_BYTES) -> str:
    return "data:image/png;base64," + base64.b64encode(payload).decode()


@pytest.fixture()
def uploads(tmp_path, monkeypatch):
    monkeypatch.setattr(appearance, "UPLOADS_ROOT", tmp_path)
    return tmp_path


def test_defaults_are_the_reference_split():
    settings = normalize_settings(None)

    assert settings["style_id"] == "streamer_split"
    assert settings["cam_percent"] == 33.3
    assert settings["headline_band_percent"] == 0.0
    assert settings["game_fit"] == "fill"
    assert settings["overlays"] == []


def test_out_of_range_values_are_clamped():
    settings = normalize_settings(
        {
            "style_id": "not-a-style",
            "cam_percent": 99,
            "headline_band_percent": -4,
            "game_fit": "stretch",
        }
    )

    assert settings["style_id"] == "streamer_split"
    assert settings["cam_percent"] == 50.0
    assert settings["headline_band_percent"] == 0.0
    assert settings["game_fit"] == "fill"


def test_render_layout_is_640_cam_and_1280_game_with_no_band():
    layout = render_layout({"cam_percent": 33.3, "headline_band_percent": 0})

    assert layout["composition"] == "split"
    assert layout["cam_height"] == 640
    assert layout["headline_band"] == 0
    assert 1920 - layout["cam_height"] == 1280
    assert layout["hook_offset"] == DEFAULT_HOOK_OFFSET_PX
    assert layout["prefer_facecam"] is True


def test_render_layout_keeps_a_headline_band_even_and_leaves_the_game_room():
    layout = render_layout({"cam_percent": 33.3, "headline_band_percent": 12.5})

    assert layout["composition"] == "banded"
    assert layout["headline_band"] % 2 == 0
    assert layout["headline_band"] > 0
    assert 1920 - layout["cam_height"] - layout["headline_band"] >= 768


def test_select_overlays_keeps_the_chosen_order_and_rejects_unknown_ids(uploads):
    stored = _persist_overlays(
        "user-1",
        [
            {"name": "A", "data_url": _data_url()},
            {"name": "B", "data_url": _data_url()},
        ],
        [],
    )
    settings = {**normalize_settings(None), "overlays": stored}

    picked = select_overlays(settings, [stored[1]["id"], stored[0]["id"]])

    assert [item["name"] for item in picked] == ["B", "A"]
    with pytest.raises(AppearanceError):
        select_overlays(settings, ["missing"])


def test_persist_overlays_writes_the_image_and_removes_deleted_files(uploads):
    stored = _persist_overlays(
        "user-1",
        [
            {
                "name": "Badge",
                "data_url": _data_url(),
                "position": "bottom_left",
                "width_percent": 30,
                "opacity": 0.5,
            }
        ],
        [],
    )

    assert len(stored) == 1
    path = overlay_file_path(stored[0])
    assert path is not None and path.read_bytes() == PNG_BYTES
    assert stored[0]["position"] == "bottom_left"
    assert stored[0]["width_percent"] == 30.0
    assert stored[0]["opacity"] == 0.5

    remaining = _persist_overlays("user-1", [], stored)

    assert remaining == []
    assert not path.exists()


def test_persist_overlays_rejects_a_non_image_payload(uploads):
    with pytest.raises(AppearanceError):
        _persist_overlays(
            "user-1",
            [{"name": "Fake", "data_url": _data_url(b"not an image")}],
            [],
        )


def test_overlay_file_path_cannot_escape_the_uploads_root(uploads):
    (uploads.parent / "secret.png").write_bytes(b"secret")

    assert overlay_file_path({"file": "../secret.png"}) is None
    assert overlay_file_path({"file": "overlays/user-1/missing.png"}) is None


def test_stored_overlay_metadata_round_trips_through_normalization(uploads):
    stored = _persist_overlays(
        "user-1", [{"name": "Badge", "data_url": _data_url()}], []
    )

    normalized = normalize_settings({"overlays": stored})

    assert normalized["overlays"] == stored
    assert json.loads(json.dumps(normalized)) == normalized

def test_watermark_coordinates_size_and_rotation_are_clamped(uploads):
    stored = _persist_overlays(
        "user-1",
        [
            {
                "name": "Corner badge",
                "data_url": _data_url(),
                "x_percent": 140,
                "y_percent": -20,
                "width_percent": 0.5,
                "opacity": 0,
                "rotation": 999,
            }
        ],
        [],
    )

    overlay = stored[0]
    assert overlay["x_percent"] == 100.0
    assert overlay["y_percent"] == 0.0
    assert overlay["width_percent"] == 2.0
    assert overlay["opacity"] == 0.1
    assert overlay["rotation"] == 180.0


def test_legacy_fixed_positions_gain_a_centre_point(uploads):
    stored = _persist_overlays(
        "user-1",
        [
            {"name": "Left", "data_url": _data_url(), "position": "bottom_left", "width_percent": 20},
            {"name": "Right", "data_url": _data_url(), "position": "top_right", "width_percent": 20},
        ],
        [],
    )

    assert stored[0]["x_percent"] == 14.0
    assert stored[0]["y_percent"] == 92.0
    assert stored[1]["x_percent"] == 86.0
    assert stored[1]["y_percent"] == 8.0


def test_changing_a_legacy_position_recomputes_saved_coordinates(uploads):
    stored = _persist_overlays(
        "user-1",
        [{"name": "Badge", "data_url": _data_url(), "position": "top_right"}],
        [],
    )
    stored[0].update({"x_percent": 50.0, "y_percent": 50.0, "rotation": 30})

    moved = _persist_overlays(
        "user-1",
        [{**stored[0], "position": "bottom_left"}],
        stored,
    )

    assert moved[0]["position"] == "bottom_left"
    assert moved[0]["x_percent"] == 14.0
    assert moved[0]["y_percent"] == 92.0
    assert moved[0]["rotation"] == 30

def test_appearance_save_keeps_watermark_placement_it_does_not_send(uploads):
    stored = _persist_overlays(
        "user-1",
        [
            {
                "name": "Badge",
                "data_url": _data_url(),
                "x_percent": 73.5,
                "y_percent": 12.0,
                "rotation": -25,
            }
        ],
        [],
    )

    kept = _persist_overlays(
        "user-1",
        [{"id": stored[0]["id"], "name": "Renamed", "position": "top_right", "width_percent": 30}],
        stored,
    )

    assert kept[0]["name"] == "Renamed"
    assert kept[0]["x_percent"] == 73.5
    assert kept[0]["y_percent"] == 12.0
    assert kept[0]["rotation"] == -25

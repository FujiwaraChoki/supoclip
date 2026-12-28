"""The pace of a clip with animated graphics: tight pauses, what counts as action in one, and where panels are."""

import numpy as np
import pytest

from src.clip_cleanup import new_task_cleanup_settings
from src.edit_fx.contracts import EditStyle
from src.edit_fx.pacing import paced_cleanup
from src.media import gap_activity
from src.video_utils import _fleece_panels

BASE = new_task_cleanup_settings({})


def style(**more) -> EditStyle:
    return EditStyle(**{"intensity": "bold", "graphics": True, **more})


def test_pauses_get_tighter_with_the_intensity():
    bold, most = (paced_cleanup(BASE, style(intensity=i), "we built it") for i in ("bold", "max"))
    assert most["pause_threshold_ms"] < bold["pause_threshold_ms"] < 800
    assert most["pause_edge_seconds"] < bold["pause_edge_seconds"]
    assert "pause_edge_seconds" not in BASE, "the task's own settings stay as they are"


@pytest.mark.parametrize("more", [{"graphics": False}, {"zooms": False}, {"intensity": "subtle"}, {"intensity": "off"}])
def test_other_clips_keep_the_usual_pauses(more):
    assert paced_cleanup(BASE, style(**more), "we built it") == BASE


def test_the_users_own_choices_stay():
    assert paced_cleanup(None, style(), "we built it") is None
    chosen = {**BASE, "pause_threshold_ms": 900}
    assert paced_cleanup(chosen, style(), "we built it") == chosen
    off = {**BASE, "cut_long_pauses": False}
    assert paced_cleanup(off, style(), "we built it") == off


def test_a_sad_clip_keeps_its_silence_but_not_for_long():
    settings = paced_cleanup(BASE, style(), "She lost her sister, and nobody talks about the trauma.")
    assert settings["pause_threshold_ms"] > 800 and settings["pause_edge_seconds"] >= 0.4
    assert paced_cleanup(BASE, style(), "Sorry, that is wrong.")["pause_threshold_ms"] < 800, "one such word is ordinary talk"


def test_a_flicker_is_not_a_sound():
    loud = np.zeros(40, bool)
    loud[[3, 9, 10, 17, 25]] = True
    assert not gap_activity._sustained(loud).any()
    loud[30:36] = True
    assert gap_activity._sustained(loud)[30:36].all()


def test_only_sound_that_lasts_protects_a_gap_when_asked(monkeypatch, tmp_path):
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"x")
    levels = np.full(200, -60.0)
    levels[:20] = levels[180:] = -20.0          # speech
    levels[[40, 48, 57, 66, 74]] = -20.0        # a noisy room
    levels[120:130] = -20.0                     # a laugh
    monkeypatch.setattr(gap_activity, "select_audio_stream_index", lambda path: 0)
    monkeypatch.setattr(gap_activity, "_window_levels_db", lambda *args: levels)
    monkeypatch.setattr(gap_activity, "_video_motion_windows", lambda *args: [])
    gap, speech = [(1.0, 9.0)], [(0.0, 1.0), (9.0, 10.0)]
    usual, = gap_activity.active_gap_ranges(source, gap, speech)
    strict, = gap_activity.active_gap_ranges(source, gap, speech, sustained=True)
    assert usual[0][0] < 2.0
    assert len(strict) == 1 and 5.5 < strict[0][0] < 6.0 and strict[0][1] < 7.0


def test_panels_name_the_streamers_camera_and_cover_split_layouts():
    gaming = {"kind": "gaming", "foregrounds": [
        {"start": 0.0, "end": 6.0, "facecam_panel": [0, 0, 1080, 680]}, {"start": 6.0, "end": 12.0},
    ]}
    first, second = _fleece_panels(gaming, 10.0)
    assert first["face"] == {"x": 0.0, "y": 0.0, "w": 1.0, "h": 680 / 1920}
    assert second == {"start": 6.0, "end": 10.0}
    tiny = {**gaming, "foregrounds": [{**shot, "facecam": [0, 0, 240, 200]} for shot in gaming["foregrounds"] if shot.get("facecam_panel")]}
    assert all(panel["still"] for panel in _fleece_panels(tiny, 10.0))      # ten times its own pixels
    assert _fleece_panels({"kind": "gaming"}, 10.0) == [{"start": 0.0, "end": 10.0}]
    assert _fleece_panels({"kind": "interview", "panel_windows": [(2.0, 4.0), (5.0, 5.0)]}, 10.0) == [{"start": 2.0, "end": 4.0}]
    assert _fleece_panels({}, 10.0) == []

"""Regression tests for picture, sound and per-render edit choices."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import numpy as np
import pytest

from src import visual_review as vision
from src.clip_cleanup import new_task_cleanup_settings, updated_cleanup_settings
from src.clip_duration import clip_duration
from src.media import gap_activity as audio
from src.media.highlights import Moment, _settled_changes, action_windows
from src.media.interview_layout import reaction_zoom
from src.media.render_ranges import personalize_segment
from src.media.timeline import PAUSE_EDGE_PADDING_SECONDS, _pause_padding


def test_persistent_local_change_requires_attempt_stable_background_and_hold():
    frames = np.zeros((50, 27, 48), np.uint8)
    motion = np.zeros(50)
    motion[12:21] = [3.3, 5, 12, 20, 15, 12, 11, 5, 3.2]
    frames[20:, 8:18, 15:28] = 190
    event, = _settled_changes(frames, motion)
    assert event.settled == 10
    start, end, _ = action_windows([event], 25, clip_duration("short"), [], [], 1)[0]
    assert start < event.time < event.settled < end - 1
    assert not action_windows([event], 25, clip_duration("short"), [], [(9, 15)], 1)
    assert not _settled_changes(frames, np.zeros_like(motion))
    frames[24:] = 0
    assert not _settled_changes(frames, motion)
    frames[20:] = 190
    assert not _settled_changes(frames, motion)


async def test_picture_pass_validates_frame_order_and_fails_open(monkeypatch, tmp_path):
    windows = [(0, 30, Moment(10, True, False, 5, 15)),
               (40, 70, Moment(50, True, False, 44, 62, settled=60))]
    bounds = clip_duration("short")
    cfg = SimpleNamespace(highlight_review=True)
    sheet = AsyncMock(return_value=False)
    monkeypatch.setattr(vision, "_local_vision", sheet)
    monkeypatch.setattr(vision, "_sheet", lambda *_: b"image")
    story = vision.VisualStory(sheet=2, setup=2, action=4, result=6)
    review = AsyncMock(return_value=story)
    monkeypatch.setattr(vision, "_run_review", review)
    args = tmp_path / "input.mp4", windows, bounds, cfg
    assert await vision.review_visual_windows(*args) == windows
    review.assert_not_called()
    sheet.return_value = True
    start, end, moment = (await vision.review_visual_windows(*args))[0]
    assert 40 <= start <= 50 < moment.settled < end <= 70
    assert bounds.minimum <= end - start <= bounds.maximum
    review.return_value = story.model_copy(update={"action": 1})
    assert await vision.review_visual_windows(*args) == windows
    review.side_effect = TimeoutError()
    assert await vision.review_visual_windows(*args) == windows


def test_quiet_reaction_clusters_breath_and_noise():
    levels = np.full(100, -55.)
    levels[3:7] = -35
    levels[32:35] = levels[39:43] = -31
    levels[70] = -24
    pulses = audio.reaction_windows(levels, 10, -19, 10, 15)
    assert len(pulses) == 3
    assert pulses[0] == pytest.approx((10.15, 10.35))
    assert pulses[-1] == pytest.approx((11.95, 12.15))
    assert not audio.reaction_windows(np.full(100, -32.), 10, -19, 10, 15)


def test_tail_stops_before_unrelated_noise_and_energy_uses_source_clock(monkeypatch, tmp_path):
    path = tmp_path / "source.mp4"
    levels = np.full(100, -60.)
    levels[:40] = -21
    levels[44:49] = levels[55:60] = -33
    levels[84:89] = levels[92:97] = -31
    monkeypatch.setattr(audio, "select_audio_stream_index", lambda _: 0)
    monkeypatch.setattr(audio, "_window_levels_db", lambda *_: levels)
    assert audio.closing_reaction(path, 20, 22, 25) == pytest.approx(23.2)
    assert audio.closing_reaction(path, 20, 22, 23) <= 23
    args = path, 5, [(1, 4), (20, 25)], [0, 3]
    quiet = audio.payoff_intensity(*args)
    levels[40:70] = -10
    loud = audio.payoff_intensity(*args)
    assert 0 <= quiet < loud <= 1
    assert reaction_zoom(5, quiet) != reaction_zoom(5, loud)


def test_pacing_respects_questions_handoffs_and_sparse_speech():
    words = [dict(start=i*.2, end=i*.2+.19, text="go", speaker="A") for i in range(8)]
    quick = _pause_padding(words, 4, 0)
    assert _pause_padding(words, 4, 1) < quick < PAUSE_EDGE_PADDING_SECONDS
    assert _pause_padding(words, 1, 1) == PAUSE_EDGE_PADDING_SECONDS
    words[4]["speaker"] = "B"
    reply = _pause_padding(words, 4, 0)
    words[3]["text"] = "ready?"
    assert quick < reply < _pause_padding(words, 4, 1)


def test_profile_stays_out_of_shared_drafts_and_respects_limit():
    draft = {"editorial_cut": True, "source_ranges": [[3, 18]], "opening_context_start": 2,
             "experience_setup": "Try this", "hook_title": "Will it work?",
             "alternate_hook_title": "Trying the trick"}
    settings = new_task_cleanup_settings({"edit_profile": {
        "irl": {"context": .3, "question": -.3, "other": 1, "pace": float("nan")},
        "unknown": {"pace": 1}}})
    assert settings["edit_profile"] == {"irl": {"context": .3, "question": -.3}}
    assert updated_cleanup_settings({}, settings) == settings
    assert "edit_profile" not in updated_cleanup_settings({"edit_profile": None}, settings)
    changed, _ = personalize_segment(draft, settings, 16)
    assert changed["hook_title"] == "Trying the trick" and changed["source_ranges"] == [[2, 18]]
    assert personalize_segment(draft, settings, 15)[0]["source_ranges"] == [[3, 18]]
    assert personalize_segment(draft, {}, 16)[0]["hook_title"] == "Will it work?"
    assert personalize_segment({**draft, "planned": True}, settings, 16)[0]["source_ranges"] == [[3, 18]]


def test_motion_lead_requires_continuity_and_fails_closed(monkeypatch, tmp_path):
    path = tmp_path / "test.mp4"
    frames = np.zeros((9, 54, 96), np.uint8)
    monkeypatch.setattr(audio, "_decode", lambda *a, **kw: frames.tobytes())
    assert not audio.moving_lead_in(path, 5, 5.7)
    for i, frame in enumerate(frames):
        frame[15:25, 5+i*4:15+i*4] = 145
    assert audio.moving_lead_in(path, 5, 5.7)
    frames[4:] += 85
    assert not audio.moving_lead_in(path, 5, 5.7)
    monkeypatch.setattr(audio, "_decode", lambda *a, **kw: b"")
    assert not audio.moving_lead_in(path, 5, 5.7)


def test_animated_credit_band_does_not_outrank_an_action():
    frames = np.zeros((40, 27, 48), np.uint8)
    motion = np.zeros(40)
    motion[14:20] = 7
    frames[19:, 20:24, 6:40] = 180
    assert not _settled_changes(frames, motion)
    # A compact subject in the same region remains eligible.
    frames[19:, 20:24, 17:40] = 0
    assert _settled_changes(frames, motion)

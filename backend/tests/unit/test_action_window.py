"""The clip of a video without speech comes from its action, not from the logos and menus before it."""

import json
import shutil
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import numpy as np
import pytest

from src.media import action_window as aw
from src.media import fallback_window as fw
from src.services import video_service as vs_mod
from src.services.video_service import VideoService

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")

STEP = 0.25
STILL, PLAY = 0.4, 25.0


def _levels(*parts):
    """``parts`` is (level, seconds) pairs at four samples a second."""
    return np.concatenate([np.full(int(seconds / STEP), level, dtype=np.float32) for level, seconds in parts])


# --- what counts as action ---------------------------------------------------------------------------------

def test_stillness_with_a_page_turn_now_and_then_is_not_action():
    # A menu: nothing moves, and every few seconds one frame changes completely.
    levels = _levels((STILL, 60))
    levels[::20] = 90.0
    assert aw.action_stretches(levels, STEP) == []
    assert aw.action_window(levels, STEP, 30.0) is None


def test_a_short_animation_is_not_sustained_action():
    # An animated logo moves for a few seconds between still frames.
    levels = _levels((STILL, 10), (PLAY, 6), (STILL, 20), (PLAY, 5), (STILL, 20))
    assert aw.action_stretches(levels, STEP) == []


def test_a_stretch_of_play_is_found_between_still_screens():
    levels = _levels((STILL, 40), (PLAY, 50), (STILL, 30))
    (start, end), = aw.action_stretches(levels, STEP)
    # The frames on the far side of each cut are left out.
    assert start == pytest.approx(40.25) and end == pytest.approx(89.75)


def test_a_held_frame_inside_the_play_does_not_split_it():
    levels = _levels((STILL, 20), (PLAY, 30), (STILL, 2), (PLAY, 30), (STILL, 20))
    (start, end), = aw.action_stretches(levels, STEP)
    assert start == pytest.approx(20.25) and end == pytest.approx(81.75)


# --- which seconds of it ---------------------------------------------------------------------------------

def test_the_clip_is_the_busiest_part_of_the_play():
    levels = _levels((STILL, 30), (15.0, 60), (40.0, 30), (15.0, 60), (STILL, 30))
    start, end = aw.action_window(levels, STEP, 30.0)
    assert start == pytest.approx(90.0, abs=0.5) and end - start == pytest.approx(30.0)


def test_a_busier_stretch_later_wins_over_an_earlier_calm_one():
    levels = _levels((STILL, 20), (12.0, 60), (STILL, 40), (30.0, 60), (STILL, 20))
    start, end = aw.action_window(levels, STEP, 30.0)
    assert 120.0 <= start and end <= 180.0


def test_footage_that_moves_evenly_opens_where_it_starts():
    assert aw.action_window(_levels((PLAY, 90)), STEP, 30.0) == (0.0, 30.0)


def test_one_cut_does_not_make_a_window_the_busiest():
    levels = _levels((PLAY, 90))
    levels[240] = 200.0  # a hard cut at 60 s
    assert aw.action_window(levels, STEP, 30.0) == (0.0, 30.0)


def test_a_window_near_the_end_of_the_action_ends_with_it():
    # The busiest seconds stop three seconds short of the finish: the clip is moved to show the finish.
    levels = _levels((STILL, 20), (15.0, 50), (40.0, 27), (15.0, 3), (STILL, 20))
    start, end = aw.action_window(levels, STEP, 30.0)
    assert end == pytest.approx(99.75) and end - start == pytest.approx(30.0)


def test_a_window_near_the_start_of_the_action_opens_with_it():
    levels = _levels((STILL, 20), (15.0, 3), (40.0, 30), (15.0, 60), (STILL, 20))
    start, end = aw.action_window(levels, STEP, 30.0)
    assert start == pytest.approx(20.25) and end - start == pytest.approx(30.0)


def test_the_edge_of_what_was_looked_at_is_not_the_end_of_the_action():
    # Action up to the last frame decoded: it may go on, so the busiest window is not moved to that edge.
    levels = _levels((STILL, 20), (15.0, 30), (40.0, 30), (15.0, 3))
    start, end = aw.action_window(levels, STEP, 30.0)
    assert start == pytest.approx(50.0, abs=0.5)


def test_action_shorter_than_a_clip_is_used_whole_when_it_is_most_of_one():
    levels = _levels((STILL, 30), (PLAY, 20), (STILL, 40))
    start, end = aw.action_window(levels, STEP, 30.0)
    assert start == pytest.approx(30.25) and end == pytest.approx(49.75)
    # A third of a clip is not worth losing the rest of it for.
    assert aw.action_window(_levels((STILL, 30), (PLAY, 13), (STILL, 47)), STEP, 30.0) is None


# --- a video that talks ---------------------------------------------------------------------------------

def _words(start, end, each=0.4, gap=0.1):
    words, moment = [], start
    while moment + each <= end:
        words.append({"text": "word", "start": int(moment * 1000), "end": int((moment + each) * 1000)})
        moment += each + gap
    return {"words": words}


def test_speech_share_counts_the_words_inside_the_range():
    assert aw.speech_share(_words(0, 100), 0.0, 100.0) == pytest.approx(0.8, abs=0.01)
    assert aw.speech_share(_words(0, 10), 0.0, 100.0) == pytest.approx(0.08, abs=0.01)
    assert aw.speech_share(None, 0.0, 100.0) == 0.0
    assert aw.speech_share({"words": [{"start": "x"}]}, 0.0, 10.0) == 0.0


def test_a_video_that_talks_is_not_searched(monkeypatch, tmp_path):
    monkeypatch.setattr(aw, "picture_levels", lambda *_: pytest.fail("a talk was searched for action"))
    assert aw.locate_action_span(tmp_path / "talk.mp4", 600.0, 90.0, 30.0, _words(0, 600)) is None


def test_a_source_no_longer_than_the_stretch_is_not_searched(monkeypatch, tmp_path):
    monkeypatch.setattr(aw, "picture_levels", lambda *_: pytest.fail("searched"))
    assert aw.locate_action_span(tmp_path / "short.mp4", 80.0, 90.0, 30.0) is None
    assert aw.locate_action_span(tmp_path / "unknown.mp4", None, 90.0, 30.0) is None
    assert fw.fallback_span(tmp_path / "short.mp4", 80.0, 30.0) is None
    assert fw.fallback_span(tmp_path / "talk.mp4", 600.0, 30.0, _words(0, 600)) is None


# --- the whole-source pass, picture ----------------------------------------------------------------------

def test_the_stretch_to_fetch_holds_the_busiest_window_and_the_end_of_the_action(monkeypatch, tmp_path):
    # Per second: logos and menus, a long race whose last minute is the busiest, then a menu.
    levels = np.concatenate([np.full(140, STILL), np.full(140, 18.0), np.full(60, 32.0), np.full(60, STILL)])
    monkeypatch.setattr(aw, "picture_levels", lambda *_: levels.astype(np.float32))
    start, end = aw.locate_action_span(tmp_path / "race.mp4", 400.0, 90.0, 30.0)
    assert end - start == pytest.approx(90.0)
    assert start >= 140.0                      # nothing of the menus before the race
    assert 340.0 <= end <= 343.5               # just past the finish, so the next pass sees it end


def test_action_shorter_than_the_stretch_is_fetched_with_its_edges(monkeypatch, tmp_path):
    levels = np.concatenate([np.full(200, STILL), np.full(50, 30.0), np.full(150, STILL)])
    monkeypatch.setattr(aw, "picture_levels", lambda *_: levels.astype(np.float32))
    start, end = aw.locate_action_span(tmp_path / "short-race.mp4", 400.0, 90.0, 30.0)
    assert start <= 200.0 and end >= 250.0 and end - start <= 90.0


def test_a_video_where_nothing_moves_keeps_its_opening(monkeypatch, tmp_path):
    monkeypatch.setattr(aw, "picture_levels", lambda *_: np.full(400, 3.0, dtype=np.float32))
    monkeypatch.setattr(aw, "sound_events", lambda *_: pytest.fail("the picture already answered"))
    assert aw.locate_action_span(tmp_path / "slides.mp4", 400.0, 90.0, 30.0) is None


def test_probes_are_spread_through_the_source_and_start_on_keyframes():
    times = aw._probe_times(600.0, [0.0, 5.0, 11.0, 14.5, 300.0])
    assert 140 <= len(times) <= aw.PROBE_MAX and times == sorted(set(times))
    assert times[:4] == [0.0, 5.0, 11.0, 14.5] and 300.0 in times
    assert 18.0 in times                        # no keyframe within reach: the grid time itself
    # A long video is probed further apart, not more often.
    assert len(aw._probe_times(7200.0, [])) <= aw.PROBE_MAX


# --- the whole-source pass, sound alone -------------------------------------------------------------------

def test_stalled_sound_decoder_times_out_before_first_sample(tmp_path, monkeypatch):
    child = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(10)"], stdout=subprocess.PIPE,
    )
    monkeypatch.setattr(aw.subprocess, "Popen", lambda *args, **kwargs: child)
    monkeypatch.setattr(aw, "SOUND_BUDGET_SECONDS", 0.1)
    assert aw.sound_events(tmp_path / "silent.mp4") is None
    assert child.returncode != 0
    assert child.stdout.closed


def test_sound_moves_the_stretch_only_when_it_stands_out():
    quiet, lively = np.full(150, 0.5), np.full(120, 2.5)
    events = np.concatenate([quiet, lively, quiet])
    start, end = aw._span_from_sound(events, 420.0, 90.0)
    assert 150.0 <= start and end <= 270.0
    # Lively from the first second: the opening is as good a guess as any.
    assert aw._span_from_sound(np.full(420, 2.5), 420.0, 90.0) is None
    # A little livelier later, but nothing like play.
    assert aw._span_from_sound(np.concatenate([np.full(200, 0.2), np.full(220, 0.9)]), 420.0, 90.0) is None


# --- what the task stores ---------------------------------------------------------------------------------

def test_the_fallback_segment_spans_the_action_found():
    segment = VideoService._build_fallback_segment(753.1, "", 30, action_span=(580.0, 670.0))
    assert segment["source_ranges"] == [[580.0, 670.0]]
    assert segment["start_time"] == "09:40" and segment["end_time"] == "11:10"
    assert segment["fallback_seconds"] == 30.0 and segment["hook_type"] == "fallback"
    assert segment["fallback_kind"] == "action" and "first available portion" not in segment["reasoning"]


def test_the_fallback_segment_without_action_is_the_opening_as_before():
    segment = VideoService._build_fallback_segment(660.0, "", 30)
    assert segment["source_ranges"] == [[0.0, 90.0]] and segment["start_time"] == "00:00"
    assert "fallback_kind" not in segment and "first available portion" in segment["reasoning"]
    # Action that begins with the video is still action.
    assert VideoService._build_fallback_segment(660.0, "", 30, action_span=(0.0, 90.0))["fallback_kind"] == "action"
    # A stretch too short for the clip is not used.
    short = VideoService._build_fallback_segment(660.0, "", 30, action_span=(100.0, 110.0))
    assert short["source_ranges"] == [[0.0, 90.0]]


async def _select(monkeypatch, tmp_path, *, cached=None, located=(300.0, 390.0)):
    video = tmp_path / "source.mp4"
    video.write_bytes(b"video")
    searched = []

    def locate(path, duration, target_seconds, transcript_data):
        searched.append((path, duration, target_seconds))
        return located

    monkeypatch.setattr(vs_mod, "fallback_span", locate)
    monkeypatch.setattr(vs_mod, "load_cached_transcript_data", lambda _p: None)
    monkeypatch.setattr(vs_mod, "build_clip_signal_summary", lambda *_a, **_k: None)
    analyze = AsyncMock(return_value=SimpleNamespace(summary="s", key_topics=[], most_relevant_segments=[]))
    monkeypatch.setattr(vs_mod.VideoService, "analyze_transcript", analyze)
    _, segments, _, _ = await VideoService._select_highlight_segments(
        video_path=video,
        transcript="",
        cached_analysis_json=cached,
        performance_context=None,
        clip_length="auto",
        processing_mode="fast",
        file_duration=600.0,
        progress_callback=None,
        should_cancel=None,
        runtime_config=SimpleNamespace(max_clips=10, fast_mode_max_clips=5, clip_duration=30),
        checkpoint={},
        save_checkpoint=AsyncMock(),
    )
    return segments, searched, analyze


@pytest.mark.asyncio
async def test_nothing_selected_searches_the_source_for_action(monkeypatch, tmp_path):
    segments, searched, _ = await _select(monkeypatch, tmp_path)
    assert len(segments) == 1 and segments[0]["source_ranges"] == [[300.0, 390.0]]
    assert segments[0]["fallback_kind"] == "action" and segments[0]["fallback_seconds"] == 30.0
    assert [(duration, target) for _, duration, target in searched] == [(600.0, 30.0)]


@pytest.mark.asyncio
async def test_a_search_that_finds_nothing_or_fails_keeps_the_opening(monkeypatch, tmp_path):
    segments, _, _ = await _select(monkeypatch, tmp_path, located=None)
    assert segments[0]["source_ranges"] == [[0.0, 90.0]] and "fallback_kind" not in segments[0]

    def broken(*_args):
        raise RuntimeError("unreadable")

    video = tmp_path / "source.mp4"
    monkeypatch.setattr(vs_mod, "fallback_span", broken)
    assert await VideoService._locate_fallback_action(video, 600.0, 30, None) is None


@pytest.mark.asyncio
async def test_a_stored_fallback_from_the_opening_is_searched_when_read_back(monkeypatch, tmp_path):
    # Stored by an earlier task on the same video, perhaps before sources were searched for action.
    old = VideoService._build_fallback_segment(600.0, "", 30)
    cached = json.dumps({"summary": "s", "key_topics": [], "most_relevant_segments": [old]})
    segments, searched, analyze = await _select(monkeypatch, tmp_path, cached=cached)
    assert segments[0]["source_ranges"] == [[300.0, 390.0]] and len(searched) == 1
    analyze.assert_not_awaited()               # the stored analysis is still used: no second AI call
    # Nothing better than the opening: the same fallback again.
    segments, _, _ = await _select(monkeypatch, tmp_path, cached=cached, located=None)
    assert segments[0]["source_ranges"] == old["source_ranges"] and segments[0]["hook_type"] == "fallback"


@pytest.mark.asyncio
async def test_a_stored_fallback_from_the_action_is_kept(monkeypatch, tmp_path):
    stored = VideoService._build_fallback_segment(600.0, "", 30, action_span=(120.0, 210.0))
    cached = json.dumps({"summary": "s", "key_topics": [], "most_relevant_segments": [stored]})
    segments, searched, _ = await _select(monkeypatch, tmp_path, cached=cached)
    assert segments[0]["source_ranges"] == [[120.0, 210.0]] and searched == []
    assert segments[0]["fallback_kind"] == "action" and segments[0]["fallback_seconds"] == 30.0


# --- on real files ---------------------------------------------------------------------------------------

SOURCES = {
    # A lit, motionless screen: a menu, a loading screen.
    "still": "color=c=0x5a6e8c:s=320x180:r=8:d={seconds},drawbox=x=60:y=60:w=200:h=40:color=0xd0d0d0:t=fill",
    # Dark, still, with a bright line: a title card, or a studio logo.
    "card": "color=c=0x202020:s=320x180:r=8:d={seconds},drawbox=x=80:y=84:w=160:h=12:color=white:t=fill",
    # A picture that moves.
    "play": "testsrc2=s=320x180:r=8:d={seconds}",
}


def _video(tmp_path, parts, name="source.mp4"):
    """``parts`` is a list of (kind from SOURCES, seconds)."""
    inputs, labels = [], []
    for index, (kind, seconds) in enumerate(parts):
        inputs += ["-f", "lavfi", "-i", SOURCES[kind].format(seconds=seconds)]
        labels.append(f"[{index}:v]")
    path = tmp_path / name
    run = subprocess.run(
        ["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex",
         f"{''.join(labels)}concat=n={len(parts)}:v=1:a=0[v]", "-map", "[v]",
         "-c:v", "libx264", "-preset", "ultrafast", "-g", "16", "-pix_fmt", "yuv420p", str(path)],
        capture_output=True, text=True,
    )
    assert run.returncode == 0, run.stderr
    return path


@needs_ffmpeg
def test_logos_and_menus_before_the_play_are_not_the_clip(tmp_path):
    # Two still screens, then play, in the stretch the fallback looks at.
    video = _video(tmp_path, [("still", 20), ("still", 25), ("play", 45)])
    start, end = fw.fallback_window(video, 0.0, 90.0, 30.0, 60.0)
    assert start >= 45.0 and end <= 90.0 and end - start == pytest.approx(30.0)


@needs_ffmpeg
def test_the_clip_ends_with_the_play_when_a_menu_follows(tmp_path):
    video = _video(tmp_path, [("play", 50), ("still", 30)])
    start, end = fw.fallback_window(video, 0.0, 80.0, 30.0, 60.0)
    # Even motion: the clip opens with the play, and no frame of the menu is in it.
    assert (start, end) == (0.0, 30.0)
    video = _video(tmp_path, [("still", 30), ("play", 33), ("still", 20)], name="late.mp4")
    start, end = fw.fallback_window(video, 0.0, 83.0, 30.0, 60.0)
    assert 30.0 < start and end <= 63.0 and end - start == pytest.approx(30.0)


@needs_ffmpeg
def test_a_talk_keeps_the_first_seconds_even_when_the_picture_moves(tmp_path):
    video = _video(tmp_path, [("still", 30), ("play", 50)])
    sidecar = video.with_suffix(".transcript_cache.json")
    sidecar.write_text(json.dumps({"version": 2, **_words(0, 80), "utterances": []}))
    assert fw.fallback_window(video, 0.0, 80.0, 30.0, 60.0) == (0.0, 30.0)


@needs_ffmpeg
def test_a_still_video_keeps_the_first_seconds(tmp_path):
    video = _video(tmp_path, [("still", 40), ("still", 40)])
    assert fw.fallback_window(video, 0.0, 80.0, 30.0, 60.0) == (0.0, 30.0)


@needs_ffmpeg
def test_the_whole_source_is_searched_and_the_clip_is_inside_the_play(tmp_path):
    # A recording that opens on still screens for longer than the fallback ever looked: play starts at 2:00.
    video = _video(tmp_path, [("still", 60), ("still", 60), ("play", 70), ("still", 30)])
    span = fw.fallback_span(video, 220.0, 30.0)
    assert span is not None
    assert 110.0 <= span[0] <= 120.0 and 190.0 <= span[1] <= 196.0
    start, end = fw.fallback_window(video, span[0], span[1], 30.0, 60.0)
    assert 120.0 <= start and end <= 190.0 and end - start == pytest.approx(30.0)


@needs_ffmpeg
def test_studio_logos_are_not_chapters(tmp_path):
    # Three logos on black with still screens between them, then a menu, then the play: the cards open nothing.
    reel = [("card", 4), ("still", 14), ("card", 3), ("still", 16), ("card", 4), ("still", 9), ("play", 40)]
    video = _video(tmp_path, reel)
    assert len(fw.title_cards(video, 0.0, 90.0)) == 3
    start, end = fw.fallback_window(video, 0.0, 90.0, 30.0, 60.0)
    assert start >= 50.0 and end <= 90.0 and end - start == pytest.approx(30.0)
    # Across the whole source: the opening is not kept for the sake of its "chapters".
    video = _video(tmp_path, reel[:-1] + [("still", 70), ("play", 80), ("still", 20)], name="long.mp4")
    span = fw.fallback_span(video, 220.0, 30.0)
    assert span is not None and span[0] >= 110.0 and span[1] <= 204.0


@needs_ffmpeg
def test_a_video_that_opens_on_chapters_keeps_its_opening(tmp_path):
    # Cards with footage after them, and more movement later on: the first chapter is still the clip.
    video = _video(tmp_path, [("card", 2), ("play", 23), ("card", 2), ("play", 23), ("card", 2), ("play", 150)])
    assert fw.fallback_span(video, 202.0, 30.0) is None
    start, end = fw.fallback_window(video, 0.0, 90.0, 30.0, 60.0)
    assert start == pytest.approx(0.0, abs=0.3) and end == pytest.approx(25.0, abs=0.3)


def _sound(tmp_path, parts):
    """``parts`` is ("music" | "play", seconds): a held tone, or bursts of noise four times a second."""
    inputs, labels = [], []
    for index, (kind, seconds) in enumerate(parts):
        source = (f"sine=f=220:d={seconds}:r=8000,volume=0.2" if kind == "music" else
                  f"anoisesrc=d={seconds}:r=8000:a=0.6:seed=7,volume='if(lt(mod(t,0.25),0.06),1,0.02)':eval=frame")
        inputs += ["-f", "lavfi", "-i", source]
        labels.append(f"[{index}:a]")
    path = tmp_path / "source.m4a"
    run = subprocess.run(
        ["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex",
         f"{''.join(labels)}concat=n={len(parts)}:v=0:a=1[a]", "-map", "[a]", "-c:a", "aac", str(path)],
        capture_output=True, text=True,
    )
    assert run.returncode == 0, run.stderr
    return path


@needs_ffmpeg
def test_with_sound_alone_the_stretch_is_where_the_sudden_sounds_are(tmp_path):
    audio = _sound(tmp_path, [("music", 150), ("play", 120), ("music", 60)])
    events = aw.sound_events(audio)
    assert events[:140].mean() < 0.3 and events[160:260].mean() > 2.0
    start, end = fw.fallback_span(audio, 330.0, 30.0)
    assert 140.0 <= start and end <= 275.0 and end - start == pytest.approx(90.0)


@needs_ffmpeg
def test_with_sound_alone_even_music_keeps_the_opening(tmp_path):
    assert fw.fallback_span(_sound(tmp_path, [("music", 240)]), 240.0, 30.0) is None
    assert fw.fallback_span(tmp_path / "missing.m4a", 240.0, 30.0) is None


@pytest.mark.usefixtures("fleece_clip")
@pytest.mark.asyncio
async def test_a_wordless_video_gives_a_clip_for_every_moment_that_was_seen(monkeypatch, tmp_path):
    from src.media import silent

    found = [{"range": [300.0, 340.0], "seen": "the wall falls", "stands": 9}, {"range": [90.0, 130.0], "seen": "one tips", "stands": 7}]
    monkeypatch.setattr(silent, "sparse", lambda words, duration, most=20: True)
    monkeypatch.setattr(silent, "moments", lambda path, title, most: found)
    monkeypatch.setattr(vs_mod, "ffprobe_video_size", lambda path: (1920, 1080))
    first, second = await VideoService._seen_moments(tmp_path / "v.mp4", {"words": []}, 600.0, 5, 30)
    assert first["source_ranges"] == [[300.0, 340.0]] and first["hook_type"] == "fallback" and first[silent.MOMENT_KEY] == {"seen": "the wall falls", "others": ["one tips"]}
    assert first["virality_score"] == 72 and second["start_time"] == "01:30" and not VideoService._fallback_from_opening([first, second])
    assert await VideoService._seen_moments(tmp_path / "v.mp4", {"words": []}, 600.0, 1, 30) == []

    def no_picture(path):
        raise RuntimeError("audio only")
    monkeypatch.setattr(vs_mod, "ffprobe_video_size", no_picture)
    assert await VideoService._seen_moments(tmp_path / "v.mp4", {"words": []}, 600.0, 5, 30) == []
    monkeypatch.setattr(vs_mod, "ffprobe_video_size", lambda path: (1920, 1080))
    monkeypatch.setattr(silent, "moments", lambda path, title, most: found[:1])
    assert await VideoService._seen_moments(tmp_path / "v.mp4", {"words": []}, 600.0, 5, 30) == [], "one clip is what it always gave"


@pytest.mark.asyncio
async def test_a_half_spoken_video_keeps_its_spoken_clips_and_gets_the_wordless_moments(monkeypatch, tmp_path):
    from src.media import silent

    words = [{"text": "so", "start": 1000 * t, "end": 1000 * t + 300} for t in range(0, 300)]          # talk in the first half, none in the second
    found = [{"range": [100.0, 140.0], "seen": "he explains it", "stands": 9}, {"range": [400.0, 440.0], "seen": "the glass is blown", "stands": 8}]
    monkeypatch.setenv("STORY_CUT", "on")
    monkeypatch.setattr(silent, "model_key", lambda: "k")
    monkeypatch.setattr(silent, "moments", lambda path, title, most: found)
    monkeypatch.setattr(vs_mod, "ffprobe_video_size", lambda path: (1920, 1080))
    data = {"words": words}
    seen = await VideoService._seen_moments(tmp_path / "v.mp4", data, 600.0, 5, 30)
    assert [segment["source_ranges"] for segment in seen] == [[[400.0, 440.0]]]
    spoken = [{"virality_score": 80, "text": "a"}, {"virality_score": 40, "text": "b"}, {"virality_score": 0, "hook_type": "fallback"}]
    assert [segment["virality_score"] for segment in VideoService._with_seen(spoken, seen, data, 600.0)] == [80, 64, 40]
    assert VideoService._with_seen(spoken, seen, {"words": words[:20]}, 600.0) == seen and VideoService._with_seen(spoken, [], data, 600.0) == spoken
    assert await VideoService._seen_moments(tmp_path / "v.mp4", {"words": words * 3}, 600.0, 5, 30) == []

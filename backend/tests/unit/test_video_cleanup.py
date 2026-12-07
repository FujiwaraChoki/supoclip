from pathlib import Path

import pytest

from src.services.video_service import VideoService
from src.clip_source_map import load_clip_source_ranges, save_clip_source_ranges
from src.media.common import (
    PAUSE_EDGE_PADDING_SECONDS,
    PAUSE_LEAD_IN_SECONDS,
    PAUSE_RETAINED_SILENCE_SECONDS,
    PAUSE_TAIL_SECONDS,
)
from src.media.ffmpeg import crossfade_fade_for_ranges, rendered_clip_duration
from src.media.render_ranges import resolve_render_ranges
from src.video_utils import (
    build_clip_keep_ranges,
    build_keep_ranges_from_source_ranges,
    create_optimized_clip,
    create_clips_from_segments,
    get_words_for_keep_ranges,
)


def test_build_clip_keep_ranges_removes_pauses_and_filler_words(monkeypatch):
    transcript_data = {
        "words": [
            {"text": "Hey", "start": 0, "end": 300},
            {"text": "um", "start": 300, "end": 500},
            {"text": "let's", "start": 1700, "end": 2100},
            {"text": "go", "start": 2100, "end": 2400},
        ],
        "language_code": "en",
    }
    monkeypatch.setattr(
        "src.media.timeline.load_cached_transcript_data",
        lambda _video_path: transcript_data,
    )

    keep_ranges = build_clip_keep_ranges(
        Path("/tmp/demo.mp4"),
        0.0,
        2.4,
        {
            "cut_long_pauses": True,
            "pause_threshold_ms": 900,
            "remove_filler_words": True,
            "filtered_words": [],
        },
    )

    # "um" counts as silence, so 0.3s -> 1.7s is one long pause. It is
    # compressed (keeping a breath before "let's") and the filler is cut with it.
    pad = PAUSE_EDGE_PADDING_SECONDS
    assert len(keep_ranges) == 2
    assert keep_ranges[0] == pytest.approx((0.0, 0.3))
    assert keep_ranges[1] == pytest.approx((1.7 - pad, 2.4))


def test_build_clip_keep_ranges_removes_boundary_silence(monkeypatch):
    transcript_data = {
        "words": [
            {"text": "Hello", "start": 1000, "end": 1300},
            {"text": "there", "start": 1300, "end": 1600},
        ]
    }
    monkeypatch.setattr(
        "src.media.timeline.load_cached_transcript_data",
        lambda _video_path: transcript_data,
    )

    keep_ranges = build_clip_keep_ranges(
        Path("/tmp/demo.mp4"),
        0.0,
        2.8,
        {
            "cut_long_pauses": True,
            "pause_threshold_ms": 900,
            "remove_filler_words": False,
            "filtered_words": [],
        },
    )

    # Leading and trailing dead air is trimmed to a short lead-in/tail.
    assert keep_ranges == pytest.approx(
        [(1.0 - PAUSE_LEAD_IN_SECONDS, 1.6 + PAUSE_TAIL_SECONDS)]
    )


def _keep_ranges_for(
    monkeypatch, words, clip_start, clip_end, language_code="en", **settings
):
    monkeypatch.setattr(
        "src.media.timeline.load_cached_transcript_data",
        lambda _video_path: {"words": words, "language_code": language_code},
    )
    return build_clip_keep_ranges(
        Path("/tmp/demo.mp4"),
        clip_start,
        clip_end,
        {
            "cut_long_pauses": True,
            "pause_threshold_ms": 700,
            "remove_filler_words": False,
            "filtered_words": [],
            **settings,
        },
    )


def test_long_pause_is_compressed_to_a_short_breath(monkeypatch):
    keep_ranges = _keep_ranges_for(
        monkeypatch,
        [
            {"text": "First", "start": 0, "end": 1000},
            {"text": "point.", "start": 1000, "end": 2000},
            {"text": "Second", "start": 4000, "end": 5000},
            {"text": "point.", "start": 5000, "end": 6000},
        ],
        0.0,
        6.0,
    )

    pad = PAUSE_EDGE_PADDING_SECONDS
    assert keep_ranges == pytest.approx([(0.0, 2.0 + pad), (4.0 - pad, 6.0)])

    # The junction crossfade only overlaps retained silence, never words, and
    # the audible silence left after the fade is about the target breath.
    fade = crossfade_fade_for_ranges(keep_ranges)
    assert 0 < fade <= pad
    assert 2 * pad - fade == pytest.approx(PAUSE_RETAINED_SILENCE_SECONDS)


def test_short_pause_below_threshold_is_kept(monkeypatch):
    keep_ranges = _keep_ranges_for(
        monkeypatch,
        [
            {"text": "Quick", "start": 0, "end": 1000},
            {"text": "beat.", "start": 1600, "end": 2600},
        ],
        0.0,
        2.6,
    )

    assert keep_ranges == [(0.0, 2.6)]


def test_captions_follow_compressed_pause_timeline(monkeypatch):
    words = [
        {"text": "First", "start": 0, "end": 1000},
        {"text": "point.", "start": 1000, "end": 2000},
        {"text": "Second", "start": 4000, "end": 5000},
        {"text": "point.", "start": 5000, "end": 6000},
    ]
    keep_ranges = _keep_ranges_for(monkeypatch, words, 0.0, 6.0)

    retimed = get_words_for_keep_ranges({"words": words}, keep_ranges)

    pad = PAUSE_EDGE_PADDING_SECONDS
    fade = crossfade_fade_for_ranges(keep_ranges)
    second_start = (2.0 + pad) - fade + pad
    assert [word["text"] for word in retimed] == ["First", "point.", "Second", "point."]
    assert retimed[2]["start"] == pytest.approx(second_start)
    # 2s of silence became ~0.2s of audible breath.
    assert retimed[2]["start"] - retimed[1]["end"] == pytest.approx(
        PAUSE_RETAINED_SILENCE_SECONDS
    )


def test_default_fillers_keep_meaningful_phrases(monkeypatch):
    keep_ranges = _keep_ranges_for(
        monkeypatch,
        [
            {"text": "This", "start": 0, "end": 300},
            {"text": "kind", "start": 300, "end": 600},
            {"text": "of", "start": 600, "end": 800},
            {"text": "thing,", "start": 800, "end": 1100},
            {"text": "uh,", "start": 1100, "end": 1400},
            {"text": "works.", "start": 1400, "end": 1800},
        ],
        0.0,
        1.8,
        cut_long_pauses=False,
        remove_filler_words=True,
    )

    assert keep_ranges == [(0.0, 1.1), (1.4, 1.8)]


def test_get_words_for_keep_ranges_retimes_words_into_output_timeline():
    transcript_data = {
        "words": [
            {"text": "first", "start": 0, "end": 300},
            {"text": "second", "start": 1000, "end": 1300},
            {"text": "third", "start": 1300, "end": 1600},
        ]
    }

    words = get_words_for_keep_ranges(
        transcript_data,
        [(0.0, 0.3), (1.0, 1.6)],
    )

    assert [word["text"] for word in words] == ["first", "second", "third"]
    assert [word["confidence"] for word in words] == [1.0, 1.0, 1.0]
    assert [word["start"] for word in words] == pytest.approx([0.0, 0.3, 0.6])
    assert [word["end"] for word in words] == pytest.approx([0.3, 0.6, 0.9])


def test_build_keep_ranges_from_source_ranges_recomputes_each_range(monkeypatch):
    calls: list[tuple[float, float]] = []

    def fake_build_clip_keep_ranges(_video_path, clip_start, clip_end, _settings):
        calls.append((clip_start, clip_end))
        return [(clip_start + 0.1, clip_end - 0.1)]

    monkeypatch.setattr(
        "src.media.timeline.build_clip_keep_ranges",
        fake_build_clip_keep_ranges,
    )

    keep_ranges = build_keep_ranges_from_source_ranges(
        Path("/tmp/demo.mp4"),
        [(10.0, 11.0), (13.0, 15.0)],
        {"cut_long_pauses": True},
    )

    assert calls == [(10.0, 11.0), (13.0, 15.0)]
    assert keep_ranges == [(10.1, 10.9), (13.1, 14.9)]


@pytest.mark.asyncio
async def test_create_single_clip_keeps_timing_fields_consistent(monkeypatch, tmp_path):
    async def fake_run_in_thread(_fn, *_args, **_kwargs):
        if _fn in (rendered_clip_duration, resolve_render_ranges):
            return _fn(*_args, **_kwargs)
        return True

    monkeypatch.setattr("src.services.video_service.run_in_thread", fake_run_in_thread)
    monkeypatch.setattr(
        "src.media.render_ranges.build_clip_keep_ranges",
        lambda *_args, **_kwargs: [(10.0, 11.0), (12.0, 14.0)],
    )

    clip = await VideoService.create_single_clip(
        video_path=Path("/tmp/demo.mp4"),
        segment={"start_time": "00:10", "end_time": "00:20", "text": "hello"},
        clip_index=0,
        output_dir=tmp_path,
        add_subtitles=False,
        cleanup_settings={"cut_long_pauses": True},
    )

    assert clip is not None
    # 3s of kept source, minus the crossfade that overlaps the two ranges.
    assert clip["duration"] == pytest.approx(3.0 - crossfade_fade_for_ranges([(10.0, 11.0), (12.0, 14.0)]))
    assert clip["start_time"] == "00:10"
    assert clip["end_time"] == "00:20"


def test_create_clips_from_segments_keeps_timing_fields_consistent(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(
        "src.media.render_ranges.build_clip_keep_ranges",
        lambda *_args, **_kwargs: [(10.0, 11.0), (12.0, 14.0)],
    )
    monkeypatch.setattr("src.video_utils.create_optimized_clip", lambda *_args, **_kwargs: True)

    clips = create_clips_from_segments(
        video_path=Path("/tmp/demo.mp4"),
        segments=[
            {
                "start_time": "00:10",
                "end_time": "00:20",
                "text": "hello",
                "relevance_score": 0.8,
                "reasoning": "test",
            }
        ],
        output_dir=tmp_path,
        add_subtitles=False,
        cleanup_settings={"cut_long_pauses": True},
    )

    assert len(clips) == 1
    assert clips[0]["duration"] == pytest.approx(3.0 - crossfade_fade_for_ranges([(10.0, 11.0), (12.0, 14.0)]))
    assert clips[0]["start_time"] == "00:10"
    assert clips[0]["end_time"] == "00:20"


def test_create_clips_from_segments_uses_source_ranges_when_recomputing_cleanup(
    monkeypatch, tmp_path
):
    captured: dict[str, object] = {}

    def fake_build_keep_ranges_from_source_ranges(
        _video_path, source_ranges, cleanup_settings
    ):
        captured["source_ranges"] = source_ranges
        captured["cleanup_settings"] = cleanup_settings
        return [(10.1, 10.9), (13.1, 14.9)]

    monkeypatch.setattr(
        "src.media.render_ranges.build_keep_ranges_from_source_ranges",
        fake_build_keep_ranges_from_source_ranges,
    )
    monkeypatch.setattr(
        "src.video_utils.create_optimized_clip", lambda *_args, **_kwargs: True
    )

    clips = create_clips_from_segments(
        video_path=Path("/tmp/demo.mp4"),
        segments=[
            {
                "start_time": "00:10",
                "end_time": "00:15",
                "source_ranges": [(10.0, 11.0), (13.0, 15.0)],
                "text": "hello",
                "relevance_score": 0.8,
                "reasoning": "test",
            }
        ],
        output_dir=tmp_path,
        add_subtitles=False,
        cleanup_settings={"cut_long_pauses": True},
    )

    assert len(clips) == 1
    assert captured["source_ranges"] == [(10.0, 11.0), (13.0, 15.0)]
    assert captured["cleanup_settings"] == {"cut_long_pauses": True}
    assert clips[0]["duration"] == pytest.approx(2.6 - crossfade_fade_for_ranges([(10.1, 10.9), (13.1, 14.9)]))


@pytest.mark.asyncio
async def test_apply_single_transition_copies_clip_source_map(monkeypatch, tmp_path):
    current_clip_path = tmp_path / "clip.mp4"
    current_clip_path.write_bytes(b"clip")
    save_clip_source_ranges(current_clip_path, [(10.0, 11.0), (12.0, 14.0)])

    clip_info = await VideoService.apply_single_transition(
        prev_clip_path=tmp_path / "prev.mp4",
        current_clip_info={
            "filename": "clip.mp4",
            "path": str(current_clip_path),
        },
        clip_index=1,
        output_dir=tmp_path,
    )

    transitioned_path = Path(clip_info["path"])
    assert load_clip_source_ranges(transitioned_path) == [(10.0, 11.0), (12.0, 14.0)]


def test_create_optimized_clip_fast_path_uses_keep_range_start(monkeypatch, tmp_path):
    captured: dict[str, object] = {}

    class _CompletedProcess:
        returncode = 0
        stderr = ""

    def fake_run(command, **_kwargs):
        captured["command"] = command
        return _CompletedProcess()

    monkeypatch.setattr("subprocess.run", fake_run)
    monkeypatch.setattr("src.video_utils.select_audio_stream_index", lambda _path: 1)

    success = create_optimized_clip(
        video_path=Path("/tmp/demo.mp4"),
        start_time=10.0,
        end_time=20.0,
        output_path=tmp_path / "clip.mp4",
        add_subtitles=False,
        output_format="original",
        keep_ranges=[(10.5, 20.0)],
    )

    assert success is True
    command = captured["command"]
    assert command[command.index("-ss") + 1] == "10.5"
    assert command[command.index("-t") + 1] == "9.5"
    assert "0:a:1" in command


def test_english_fillers_are_not_cut_from_other_languages(monkeypatch):
    # German "um" (preposition) and "er" ("he") are ordinary words.
    words = [
        {"text": "Er", "start": 0, "end": 300},
        {"text": "kommt", "start": 300, "end": 600},
        {"text": "um", "start": 600, "end": 800},
        {"text": "fünf,", "start": 800, "end": 1100},
        {"text": "äh,", "start": 1100, "end": 1400},
        {"text": "Uhr.", "start": 1400, "end": 1800},
    ]

    german = _keep_ranges_for(
        monkeypatch, words, 0.0, 1.8, language_code="de",
        cut_long_pauses=False, remove_filler_words=True,
    )
    assert german == [(0.0, 1.1), (1.4, 1.8)]

    unknown = _keep_ranges_for(
        monkeypatch, words, 0.0, 1.8, language_code=None,
        cut_long_pauses=False, remove_filler_words=True,
    )
    assert unknown == [(0.0, 1.8)]


def test_clip_of_only_filler_words_keeps_original_range(monkeypatch):
    keep_ranges = _keep_ranges_for(
        monkeypatch,
        [{"text": "um", "start": 1000, "end": 1200}],
        0.0,
        3.0,
        remove_filler_words=True,
    )

    assert keep_ranges == [(0.0, 3.0)]


# --- Silence at the edges of a selection --------------------------------------

PAUSES = {"cut_long_pauses": True, "pause_threshold_ms": 900, "remove_filler_words": False, "filtered_words": []}


def _words(monkeypatch, words):
    monkeypatch.setattr(
        "src.media.timeline.load_cached_transcript_data",
        lambda _video_path: {"language_code": "en", "words": [{"text": t, "start": a, "end": b} for t, a, b in words]},
    )


def test_one_stray_word_over_gameplay_does_not_become_the_clip(monkeypatch):
    # Gameplay with music and no commentary: the transcript holds one word in a 30 s selection.
    _words(monkeypatch, [("Sam.", 27000, 27600)])
    checked = []

    def action_everywhere(_path, gaps, _speech):
        checked.append(list(gaps))
        return [[gap] for gap in gaps]

    monkeypatch.setattr("src.media.timeline.active_gap_ranges", action_everywhere)
    assert build_clip_keep_ranges(Path("/tmp/demo.mp4"), 0.0, 30.0, PAUSES) == [(0.0, 30.0)]
    # The silence before the word and the one after it were both checked for action.
    assert checked == [[(0.0, 27.0), (27.6, 30.0)]]


def test_a_filler_in_the_silence_before_the_first_word_is_not_action(monkeypatch):
    # "Um ... so here is the thing": the um is loud, so the action check flags it. It is being removed, and
    # the silence after it goes with it instead of opening the clip.
    words = [("Um", 0, 400)] + [(f"w{i}", 2000 + i * 300, 2000 + i * 300 + 280) for i in range(40)]
    _words(monkeypatch, words)
    monkeypatch.setattr(
        "src.media.timeline.active_gap_ranges",
        lambda _p, gaps, _s: [[(0.0, 0.6)] if gap[0] == 0.0 else [] for gap in gaps],
    )
    ranges = build_clip_keep_ranges(Path("/tmp/demo.mp4"), 0.0, 14.0, {**PAUSES, "remove_filler_words": True})
    assert ranges == [(pytest.approx(2.0 - PAUSE_LEAD_IN_SECONDS), 14.0)]


def test_action_after_the_last_word_is_kept(monkeypatch):
    words = [(f"w{i}", i * 400, i * 400 + 350) for i in range(25)]                      # speech until 9.95 s
    _words(monkeypatch, words)
    monkeypatch.setattr(
        "src.media.timeline.active_gap_ranges",
        lambda _p, gaps, _s: [[(17.0, 20.0)] if gap[1] == 20.0 else [] for gap in gaps],
    )
    ranges = build_clip_keep_ranges(Path("/tmp/demo.mp4"), 0.0, 20.0, PAUSES)
    assert len(ranges) == 2
    (speech_start, speech_end), (action_start, action_end) = ranges
    assert speech_start == 0.0 and speech_end == pytest.approx(9.95 + PAUSE_TAIL_SECONDS)
    assert 16.5 < action_start < 17.0 and action_end == 20.0


def test_a_short_silence_at_the_edge_is_cut_without_a_look(monkeypatch):
    # Half a second cannot be judged (two frames are needed); it is trimmed as before, and nothing is decoded.
    words = [(f"w{i}", 500 + i * 300, 500 + i * 300 + 280) for i in range(20)]
    _words(monkeypatch, words)
    seen = []
    monkeypatch.setattr("src.media.timeline.active_gap_ranges", lambda _p, gaps, _s: seen.append(gaps) or [[] for _ in gaps])
    ranges = build_clip_keep_ranges(Path("/tmp/demo.mp4"), 0.0, 6.5, {**PAUSES, "pause_threshold_ms": 300})
    assert seen == [] and ranges[0][0] == pytest.approx(0.5 - PAUSE_LEAD_IN_SECONDS)


def test_action_before_the_first_word_is_kept_and_the_quiet_around_it_cut(monkeypatch):
    words = [(f"w{i}", 10000 + i * 400, 10000 + i * 400 + 350) for i in range(40)]      # speech from 10 s to 26 s
    _words(monkeypatch, words)
    monkeypatch.setattr(
        "src.media.timeline.active_gap_ranges",
        lambda _p, gaps, _s: [[(2.0, 5.0)] if gap[0] == 0.0 else [] for gap in gaps],
    )
    ranges = build_clip_keep_ranges(Path("/tmp/demo.mp4"), 0.0, 26.0, PAUSES)
    assert len(ranges) == 2
    (action_start, action_end), (speech_start, speech_end) = ranges
    assert 1.5 < action_start < 2.0 and 5.0 < action_end < 5.5       # the action, with a breath either side
    assert speech_start == pytest.approx(10.0 - PAUSE_LEAD_IN_SECONDS) and speech_end == 26.0


def test_still_silence_before_the_first_word_is_still_cut(monkeypatch):
    words = [(f"w{i}", 10000 + i * 400, 10000 + i * 400 + 350) for i in range(40)]
    _words(monkeypatch, words)
    monkeypatch.setattr("src.media.timeline.active_gap_ranges", lambda _p, gaps, _s: [[] for _ in gaps])
    assert build_clip_keep_ranges(Path("/tmp/demo.mp4"), 0.0, 26.0, PAUSES) == [
        (pytest.approx(10.0 - PAUSE_LEAD_IN_SECONDS), 26.0)
    ]

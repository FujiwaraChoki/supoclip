"""Exercise the selection and render paths with synthetic, local sources."""
import json
from pathlib import Path
import shutil
import subprocess
from unittest.mock import AsyncMock

import cv2
import numpy as np
import pytest

from src import ai
from src.clip_duration import clip_duration
from src.config import Config, set_config_override
from src.media import render_ranges, timeline
from src.media.highlights import Moment, action_windows, rank_moments, scan_moments, spoken_fallback
from src.media.scene_context import ContextAnalyzer, build_context_layout_plan
from src.media.transcription import _join_transcript_tokens
from src.services.video_service import VideoService


def test_flash_click_and_constant_noise_are_not_highlights():
    motion = np.full(140, 5.)
    motion[45:47] = 60
    audio = np.full(140, -24.)
    audio[98] = 0
    assert not rank_moments(audio, motion, keyframes=False)


def test_matching_movement_and_sound_beats_an_isolated_burst():
    audio = np.full(260, -65.)
    motion = np.zeros(260)
    audio[20:32] = -6
    motion[96:116] = 25
    audio[96:116] = -18
    moments = rank_moments(audio, motion, keyframes=False)
    assert len(moments) == 2
    assert 48 <= moments[0].time <= 58
    assert moments[0].motion and moments[0].sound
    assert not moments[1].motion


def test_distinct_action_windows_respect_speech_previous_picks_and_length():
    moments = [Moment(t, True, False, t - 5, t + 5) for t in (90, 12, 44, 101, 155)]
    cuts = action_windows(moments, 160, clip_duration("medium"), [(0, 30)], [(38, 50)], 5)
    assert [m.time for _, _, m in cuts] == [90, 155]
    assert all(51 <= a <= m.time < b <= 160 and 30 <= b - a <= 60 for a, b, m in cuts)
    assert len(action_windows(moments, 160, clip_duration(), [], [], 1)) == 1


def test_sparse_keyframe_clock_keeps_late_action():
    motion = np.zeros(900)
    motion[730:766:4] = 20
    moments = rank_moments(np.empty(0), motion, keyframes=True)
    assert len(moments) == 1
    assert 365 <= moments[0].time <= 383


def test_spoken_fallback_prefers_an_exchange_after_the_intro():
    lines = timeline.parse_transcript_lines(
        "[00:00 - 00:18] Speaker A: Here are the announcements.\n"
        "[00:20 - 00:28] Speaker A: How did the price fall so fast?\n"
        "[00:28 - 00:39] Speaker B: Two factories started producing the same part.\n"
        "[00:40 - 00:45] Speaker A: What will change next?"
    )
    start, end, text = spoken_fallback(lines, [], clip_duration("short"), 46)
    assert (start, end) == (20, 39)
    assert text.startswith("How") and text.endswith("part.")


def _validate(transcript, start="00:00", end="00:18", text="Some unrelated model output"):
    return ai._validate_segments(
        [ai.TranscriptSegment(start_time=start, end_time=end, text=text)],
        ai._parse_transcript_lines(transcript), ai._parse_transcript_spans(transcript), "short",
    )[0]


def test_keeps_complete_short_answer_without_crossing_cap_or_inventing_words():
    transcript = (
        "[00:00 - 00:18] Speaker A: What made the experiment work?\n"
        "[00:18 - 00:22] Speaker B: Changing the angle\n"
        "[00:22 - 00:24] Speaker B: by ten degrees.\n"
        "[00:24 - 00:28] Speaker A: What's next?"
    )
    result = _validate(transcript)
    assert result.end_time == "00:24"
    assert result.text.endswith("Changing the angle by ten degrees.")
    assert _validate(transcript.replace("00:24", "00:32")).end_time == "00:18"
    assert _validate(transcript.replace("Speaker B", "Speaker A")).end_time == "00:18"


def test_no_space_script_uses_the_actual_words_and_sentence_marks():
    source = "今天我们来看看这场比赛。"
    assert _validate("[00:00 - 00:18] " + source, text="这是错误的内容。").text == source
    assert _join_transcript_tokens(["今天", "我们", "来看看", "这场", "比赛。"]) == source
    assert timeline.word_ends_sentence("終わり。」")
    assert timeline.word_ends_sentence("كيف؟")


def test_repeated_passage_is_not_a_second_highlight():
    story = "For weeks I tried to make the machine work until one small change solved the entire problem."
    first = ai.TranscriptSegment(start_time="00:00", end_time="00:25", text=story)
    second = first.model_copy(update={"start_time": "03:00", "end_time": "03:30", "text": "Here it is. " + story})
    other = second.model_copy(update={"start_time": "04:00", "end_time": "04:21", "text": "A different story."})
    assert ai.dedupe_overlapping_segments([first, second, other]) == [first, other]


def test_action_before_and_after_speech_survives_cleanup(tmp_path, monkeypatch):
    source = tmp_path / "test.mp4"
    source.with_suffix(".transcript_cache.json").write_text(json.dumps({
        "words": [{"start": 6000, "end": 7000, "text": "Look!"}],
    }))
    monkeypatch.setattr(timeline, "active_gap_ranges", lambda *_: [[(1, 3)], [(10, 12)]])
    kept = timeline.build_clip_keep_ranges(source, 0, 15, {"cut_long_pauses": True})
    assert len(kept) == 3
    assert all(any(a <= t <= b for a, b in kept) for t in (1, 3, 6, 7, 10, 12))
    assert not any(a <= 9 <= b for a, b in kept)


def test_optional_replay_does_not_displace_payoff(tmp_path, monkeypatch):
    monkeypatch.setattr(render_ranges, "apply_segment_hook_teaser", lambda _, keep, seg: [(9, 13), *keep])
    seg = {"start_time": "00:00", "end_time": "00:29"}
    assert render_ranges.resolve_render_ranges(tmp_path / "test.mp4", seg, None, 30).keep_ranges == [(0, 29)]


def test_separated_motion_on_a_fixed_camera_keeps_both_sides():
    analyzer = ContextAnalyzer()
    samples = []
    for i in range(18):
        frame = np.zeros((180, 320, 3), np.uint8)
        for x in (20, 260):
            y = 35 + i % 2 * 32
            frame[y:y + 28, x:x + 34] = 230
        samples.append(analyzer.measure(frame, [], i / 3))
    assert build_context_layout_plan(samples, [], 6, .316)[0]["kind"] == "fit"


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_audio_only_scan_finds_the_event_on_the_original_clock(tmp_path):
    path = tmp_path / "stream.wav"
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=82",
        "-af", "volume=0:enable='not(between(t,56,64))'", str(path),
    ], check=True)
    moments = scan_moments(path, 82, picture=False)
    assert len(moments) == 1 and 56 <= moments[0].time <= 64
    assert moments[0].sound and not moments[0].motion


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
async def test_silent_upload_tracks_movement_and_freezes_selection_on_retry(tmp_path, monkeypatch):
    config = Config()
    config.highlight_review = True
    config.temp_dir = str(tmp_path)
    config.media_storage = "local"
    config.max_clips = 1
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    path = uploads / "movement.mp4"
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=0x15233b:s=640x360:r=12:d=50",
        "-f", "lavfi", "-i", "color=0xfacd52:s=78x106:r=12:d=50",
        "-filter_complex", "[0][1]overlay=x='48+(t-26)*30':y=122:enable='between(t,26,41)'",
        "-an", "-c:v", "libx264", "-preset", "ultrafast", "-g", "24", str(path),
    ], check=True)
    forbidden = AsyncMock(side_effect=AssertionError("unexpected provider call"))
    monkeypatch.setattr(VideoService, "generate_transcript", forbidden)
    monkeypatch.setattr(VideoService, "analyze_transcript", forbidden)
    checkpoint = {}

    async def save(patch):
        checkpoint.update(json.loads(json.dumps(patch)))

    set_config_override(config)
    try:
        args = ("upload://movement.mp4", "video_url")
        result = await VideoService.process_video_complete(*args, checkpoint_callback=save)
        assert result["transcript"] == ""
        segment, = result["segments"]
        assert segment["hook_type"] == "action" and not segment["text"]
        start, end = render_ranges.segment_bounds(segment)
        assert 0 < start <= 26 < 41 <= end <= 50
        assert (await VideoService.process_video_complete(*args, checkpoint=checkpoint))["segments"] == [segment]
        forbidden.assert_not_awaited()
        clip = await VideoService.create_single_clip(path, segment, 0, tmp_path, max_short_side=360)
        assert clip and Path(clip["path"]).exists()
        capture = cv2.VideoCapture(clip["path"])
        try:
            for second in (27, 33, 40):
                capture.set(cv2.CAP_PROP_POS_MSEC, (second - start) * 1000)
                ok, frame = capture.read()
                assert ok and frame.shape[0] > frame.shape[1]
                # A stationary centre crop would miss the first and last positions.
                assert (frame[:, :, 2] > 200).mean() > .055
        finally:
            capture.release()
    finally:
        set_config_override(None)


@pytest.mark.parametrize("width", [5, 9])
def test_movement_in_a_small_region_survives_pause_cleanup(width):
    from src.media.gap_activity import GAP_MOTION_THRESHOLD, _local_motion
    first = np.zeros((36, 64), np.uint8)
    second = first.copy()
    second[13:21, 17:17 + width] = 230
    assert second.mean() < GAP_MOTION_THRESHOLD
    assert _local_motion(first, second) >= GAP_MOTION_THRESHOLD


def test_action_pick_does_not_append_the_next_unrelated_sentence(tmp_path, monkeypatch):
    source = tmp_path / "source.mp4"
    source.with_suffix(".transcript_cache.json").write_text(json.dumps({
        "words": [{"start": 22800, "end": 23200, "text": "Next."}],
    }))
    monkeypatch.setattr(timeline, "ffprobe_duration", lambda _: 60)
    segment = {"start_time": "00:02", "end_time": "00:20", "hook_type": "action"}
    result = render_ranges.resolve_render_ranges(source, segment, {"cut_long_pauses": True}, 30)
    assert result.keep_ranges == [(2, 20)]
    assert result.text == ""


def test_spoken_caption_match_requires_changing_phrases_in_sync(monkeypatch):
    from src.media import source_captions as captions

    words = [
        {"text": f"line{i} answer{i}", "start": i + .4, "end": i + .6}
        for i in range(12)
    ]
    frames = list(range(12))
    monkeypatch.setattr(captions.shutil, "which", lambda _: "tesseract")

    def check(reader):
        monkeypatch.setattr(captions, "_read_caption", lambda _, frame, band: reader(frame))
        return captions.matches_spoken_captions(frames, (.75, .80), words, 12)

    assert check(lambda i: words[i]["text"].upper() if i else "")
    assert not check(lambda i: words[(i + 5) % 12]["text"])
    assert not check(lambda i: words[i]["text"] if i < 8 else "game over")
    assert not check(lambda i: "score 3")
    for word in words:
        word["text"] = "score 3"
    assert not check(lambda i: "score 3")
    monkeypatch.setattr(captions.shutil, "which", lambda _: None)
    assert not check(lambda i: pytest.fail("should skip unavailable OCR"))


def test_reported_reply_rewinds_to_the_request():
    words = [
        {"text": text, "start": i, "end": i + .8}
        for i, text in enumerate("Can you help? You know, explain this. And he said yes.".split())
    ]
    assert timeline._prefer_self_contained_start(words, 7, 7) == 0
    assert timeline._prefer_self_contained_start(words, 7, 7, max_rewind=3) == 7


@pytest.mark.parametrize("model, expected", [
    ("ollama:qwen3.8:27b", {"openai_reasoning_effort": "none", "temperature": 0}),
    ("ollama:other", None),
])
def test_local_reasoning_setting_is_model_specific(monkeypatch, model, expected):
    config = Config()
    config.highlight_review = True
    config.llm = model
    monkeypatch.setattr(ai, "get_config", lambda: config)
    monkeypatch.setattr(ai, "apply_settings_to_process_env", lambda _: None)
    monkeypatch.setattr(ai, "_transcript_agent", None)
    monkeypatch.setattr(ai, "_transcript_agent_signature", None)
    assert ai.get_transcript_agent().model_settings == expected


async def test_mixed_source_fills_speech_gap_and_reuses_cached_scores(tmp_path, monkeypatch):
    import src.services.video_service as service

    config = Config()
    config.highlight_review = True
    config.max_clips = 3
    config.fast_mode_max_clips = 3
    checkpoint = {
        "analysis": {
            "summary": "A demonstration",
            "most_relevant_segments": [{
                "start_time": "00:00", "end_time": "00:22", "text": "The first step.",
                "virality": {"total_score": 84, "hook_score": 22},
            }],
        },
    }
    monkeypatch.setattr(service, "scan_moments", lambda *a, **kw: [Moment(60, True, True, 52, 65)])
    params = dict(
        video_path=tmp_path / "example.mp4", runtime_config=config, processing_mode="fast",
        clip_length="short", file_duration=100, progress_callback=None, should_cancel=None,
        save_checkpoint=AsyncMock(), performance_context=None, cached_analysis_json=None,
        transcript="[00:00 - 00:22] The first step.\n[01:23 - 01:38] The result.",
    )
    select = VideoService._select_highlight_segments
    _, picks, _, _ = await select(**params, checkpoint=checkpoint)
    assert [pick["hook_type"] for pick in picks] == [None, "action"]
    assert picks[0]["virality_score"] == 84
    _, directed, _, _ = await select(**params, checkpoint=checkpoint, instructions="Find introductions")
    assert directed == picks[:1]
    params["cached_analysis_json"] = json.dumps({"most_relevant_segments": picks})
    _, restored, _, _ = await select(**params, checkpoint={})
    assert restored == picks

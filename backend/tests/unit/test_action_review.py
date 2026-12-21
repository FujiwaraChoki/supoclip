"""Cache hits, sparse commentary and explicit cleanup in the action path."""
import json
from unittest.mock import AsyncMock, Mock

import pytest

from src.config import Config
from src.media.highlights import Moment
from src.media.render_ranges import resolve_render_ranges
from src.services import video_service as service


def _selection(source, checkpoint):
    async def save(patch):
        # The live service updates this dictionary inside its save callback.
        checkpoint.update(patch)

    config = Config()
    config.highlight_review = True
    config.max_clips = 3
    config.fast_mode_max_clips = 3
    return {
        "video_path": source, "transcript": "[00:04 - 00:06] Wait!\n[00:56 - 00:58] Done!",
        "runtime_config": config, "processing_mode": "fast", "clip_length": "short",
        "file_duration": 80, "progress_callback": None, "should_cancel": None,
        "save_checkpoint": save, "performance_context": None, "cached_analysis_json": None,
        "checkpoint": checkpoint,
    }


def _draft():
    return {
        "start_time": "00:02", "end_time": "00:22", "text": "Wait!",
        "virality_score": 79, "opening_reviewed": True, "hook_type": "story",
    }


def _word(text, start, confidence=.98):
    return {"text": text, "start": start, "end": start + 400, "confidence": confidence}


def _source(tmp_path, words):
    source = tmp_path / "example.mp4"
    source.with_suffix(".transcript_cache.json").write_text(json.dumps({"words": words}))
    return source


@pytest.mark.parametrize("shared", [True, False])
async def test_review_uses_origin_before_checkpoint_write(tmp_path, monkeypatch, shared):
    source = _source(tmp_path, [_word("Wait!", 4500)])
    cache = {"most_relevant_segments": [_draft()]}
    checkpoint = {} if shared else {"analysis": cache}
    args = _selection(source, checkpoint)
    if shared:
        args["cached_analysis_json"] = json.dumps(cache)
    scan = Mock(return_value=[])
    review = AsyncMock(side_effect=lambda picks, *_: picks)
    monkeypatch.setattr(service, "scan_moments", scan)
    monkeypatch.setattr(service, "review_highlights", review)

    _, picks, _, _ = await service.VideoService._select_highlight_segments(**args)

    assert checkpoint["analysis"]["most_relevant_segments"] == [_draft()]
    assert picks == [_draft()]
    if shared:
        scan.assert_not_called()
        review.assert_not_awaited()
    else:
        scan.assert_called_once()
        review.assert_awaited_once()


@pytest.mark.parametrize("unreliable", [False, True])
async def test_both_primary_and_additional_reveals_keep_only_trusted_text(tmp_path, monkeypatch, unreliable):
    words = [_word("Wait!", 4500), _word("Done!", 56500)]
    if unreliable:
        words = [
            _word("noise", offset + i * 500, confidence=.05)
            for offset in (4500, 56500) for i in range(8)
        ]
    source = _source(tmp_path, words)
    monkeypatch.setattr(service, "scan_moments", lambda *a, **kw: [
        Moment(16, True, False, 2, 22, reveal=19),
        Moment(64, True, False, 52, 72, reveal=67),
    ])
    review = AsyncMock()
    monkeypatch.setattr(service, "review_highlights", review)
    args = _selection(source, {"analysis": {"most_relevant_segments": [_draft()]}})
    _, picks, _, _ = await service.VideoService._select_highlight_segments(**args)

    review.assert_not_awaited()
    assert [p["hook_type"] for p in picks] == ["action", "action"]
    assert [p["text"] for p in picks] == (["", ""] if unreliable else ["Wait!", "Done!"])
    for segment in picks:
        assert bool(segment.get("unreliable_action_speech")) == unreliable


def test_absent_words_on_action_are_treated_as_silent():
    segment = service._action_segment(80, 2, 22, Moment(16, True, False, 2, 22), {"words": None})
    assert segment["text"] == ""


@pytest.mark.parametrize("only_filtered", [False, True])
def test_explicit_filter_keeps_action_on_both_sides_of_a_call(tmp_path, only_filtered):
    words = [_word("Skip", 5000), _word("this!", 5500)]
    if not only_filtered:
        words.append(_word("Okay!", 15000))
    source = _source(tmp_path, words)
    segment = dict(_draft(), hook_type="action", text="Skip this!")
    cleanup = {"cut_long_pauses": True, "remove_filler_words": True, "filtered_words": ["skip this"]}
    resolved = resolve_render_ranges(source, segment, cleanup, 30)
    assert resolved.keep_ranges == [(2, 5), (5.9, 22)]
    assert resolved.text == ("" if only_filtered else "Okay!")


def test_unreliable_action_words_do_not_drive_edits_or_text(tmp_path):
    source = _source(tmp_path, [_word("Noise", 5000), _word("More", 6000)])
    segment = dict(_draft(), hook_type="action", unreliable_action_speech=True)
    resolved = resolve_render_ranges(source, segment, {"filtered_words": ["noise"]}, 30)
    assert resolved.keep_ranges == [(2, 22)]
    assert resolved.text == ""


def test_action_text_is_limited_to_the_audible_range(tmp_path):
    source = _source(tmp_path, [_word("Before", 5000), _word("After", 21500)])
    segment = dict(_draft(), hook_type="action", text="Before After")
    resolved = resolve_render_ranges(source, segment, {}, 15)
    assert resolved.keep_ranges == [(2, 17)]
    assert resolved.text == "Before"

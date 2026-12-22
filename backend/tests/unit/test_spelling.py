import copy
import json
import subprocess

import pytest

from src.clip_source_map import load_clip_caption_settings
from src.media.spelling import correct_caption_words
from src.services.video_service import VideoService


def test_literal_longest_matches_separated_cuts_and_speakers():
    source = [{"text": text, "start": i, "end": i + .8, "speaker": str(i)}
              for i, text in enumerate(["“C++”", "Supo", "clip.", "SUPo", "Clip!", "C++17"])]
    original = copy.deepcopy(source)
    updated, index = correct_caption_words(source, [
        {"find": "Supo", "replace": "Studio"},
        {"find": "Supo clip", "replace": "SupoClip"},
        {"find": "c++", "replace": "Some code"},
        {"find": "Studio", "replace": "not repeated"},
    ], breaks={2})
    assert [w["text"] for w in updated] == ["“Some", "code”", "Studio", "clip.", "SupoClip!", "C++17"]
    assert updated[0]["end"] == updated[1]["start"] == .4
    assert updated[4] == {"text": "SupoClip!", "start": 3, "end": 4.8, "speaker": "3"}
    assert index == [0, 0, 1, 2, 3, 5]
    assert source == original


def test_corrections_do_not_cross_the_selection_or_retime_a_partial_word():
    source = [{"text": word, "start": i, "end": i + .9} for i, word in enumerate(["one", "two", "three", "four"])]
    changes = [
        {"find": "one two", "replace": "outside"},
        {"find": "three four", "replace": "outside"},
        {"find": "two", "replace": "two words"},
        {"find": "three", "replace": "THREE"},
    ]
    words, indices = correct_caption_words(source, changes, selection=(1.3, 3))
    assert [w["text"] for w in words] == ["one", "two", "THREE", "four"]
    assert indices == [0, 1, 2, 3]


@pytest.mark.asyncio
async def test_real_clip_applies_account_spelling_and_position_without_mutating_shared_transcript(tmp_path):
    source = tmp_path / "source.mp4"
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=navy:s=640x480:d=4",
        "-f", "lavfi", "-i", "sine=duration=4", "-c:v", "libx264", "-c:a", "aac", str(source),
    ], check=True)
    transcript = source.with_suffix(".transcript_cache.json")
    data = {"version": 2, "utterances": [], "words": [
        {"text": word, "start": i * 900, "end": i * 900 + 700, "confidence": .99}
        for i, word in enumerate(["Test", "supo", "Clip", "now."])
    ]}
    transcript.write_text(json.dumps(data))
    segment = {"start_time": "00:00", "end_time": "00:04", "keep_ranges": [(0, 4)], "text": "Test supo Clip now."}
    info = await VideoService.create_single_clip(
        source, segment, 0, tmp_path, output_format="original",
        caption_preferences={"corrections": [{"find": "supo clip", "replace": "SupoClip"}], "position": .42},
    )
    assert info["text"] == "Test SupoClip now."
    saved = load_clip_caption_settings(tmp_path / info["filename"])
    assert saved["position_y"] == pytest.approx(.42, abs=.002)
    assert saved["corrected_words"][1] == {"start": .9, "end": 2.5, "text": "SupoClip"}
    assert saved["corrected_words"][2]["start"] == 2.7
    assert json.loads(transcript.read_text()) == data
    ordinary = await VideoService.create_single_clip(source, segment, 1, tmp_path, output_format="original")
    assert ordinary["text"] == "Test supo Clip now."
    assert "corrected_words" not in load_clip_caption_settings(tmp_path / ordinary["filename"])


def test_fx_spelling_preserves_cut_boundaries_and_distinct_word_ids():
    from src.media.spelling import correct_render_words

    words = [
        {"id": "a", "text": "Supo", "start": 0, "end": .7},
        {"id": "b", "text": "Clip", "start": 1, "end": 1.8},
        {"id": "c", "text": "welcome", "start": 2, "end": 2.8},
    ]
    corrected = correct_render_words(words, [
        {"find": "Supo Clip", "replace": "SupoClip"},
        {"find": "welcome", "replace": "welcome back"},
    ], [0, 1])
    assert [w["text"] for w in corrected] == ["Supo", "Clip", "welcome", "back"]
    assert len({w["id"] for w in corrected}) == 4
    assert corrected[-1]["end"] == words[-1]["end"]
    assert words[-1]["text"] == "welcome"

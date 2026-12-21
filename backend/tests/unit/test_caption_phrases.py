"""Default caption lines should stop before the next edit or reply."""
import json

from src.media.captions import _phrase_bounds, build_assemblyai_ass_subtitles


def _words(text):
    return [
        {"text": token, "start": n * .3, "end": n * .3 + .26}
        for n, token in enumerate(text.split())
    ]


def _phrases(words, breaks=(), widths=None):
    return _phrase_bounds(words, widths or [1] * len(words), 1, 10, 4, list(breaks), "en")


def test_dont_show_an_answer_during_the_question():
    words = _words("Who took it? Nobody knows.")
    assert _phrases(words) == [(0, 3), (3, 5)]
    assert _phrases(_words("本当ですか？ そう です。")) == [(0, 1), (1, 3)]


def test_speaker_gaps_and_source_jumps_work_without_punctuation():
    words = _words("First line second line third line last line")
    words[0]["speaker"] = words[1]["speaker"] = "A"
    words[2]["speaker"] = "B"
    for word in words[4:]:
        word["start"] += 1
        word["end"] += 1
    assert _phrases(words, breaks=[6]) == [(0, 2), (2, 4), (4, 6), (6, 8)]


def test_balance_the_last_two_lines_and_keep_an_article_with_its_noun():
    words = _words("We found the missing key")
    words[2]["text"] = " the"
    assert _phrases(words) == [(0, 2), (2, 5)]
    assert _phrases(words, widths=[3, 6, 2, 5, 15]) == [(0, 2), (2, 4), (4, 5)]
    assert _phrases([]) == []


def test_unplanned_highlight_jump_with_default_fades_does_not_preview_the_next_passage(tmp_path):
    source = tmp_path / "movie.mp4"
    words = [
        {"text": text, "start": start, "end": start + 240}
        for text, start in zip(["one", "two", "skip", "three", "four"], [0, 300, 3100, 6200, 6600])
    ]
    source.with_suffix(".transcript_cache.json").write_text(json.dumps({"words": words}))
    out = tmp_path / "captions.ass"
    assert build_assemblyai_ass_subtitles(
        source, 0, 7, 1080, 1920, out, keep_ranges=[(0, .6), (6, 7)]
    )
    lines = [s.lower() for s in out.read_text().splitlines() if s.startswith("Dialogue:")]
    assert len(lines) == 4
    assert all("skip" not in s for s in lines)
    assert "two" in lines[0] and "three" not in lines[0]
    assert "three" in lines[-1] and "two" not in lines[-1]

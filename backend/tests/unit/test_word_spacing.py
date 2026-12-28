"""Chinese, Japanese and Thai captions and clip texts have no space between their words."""

import json

import pytest

from src.clip_editor import caption_tokens
from src.media import captions
from src.media.render_ranges import _planned_text
from src.word_spacing import join_words, needs_space, split_words, written_text

# The same cases are in frontend/src/lib/fx/core/spacing.test.ts.
WRITTEN = [
    (["今", "天", "天", "气", "很", "好"], "今天天气很好"),
    (["我", "用", "iPhone", "拍", "了", "20", "张"], "我用 iPhone 拍了 20 张"),
    (["你好，", "OK？", "Let's", "go"], "你好，OK？Let's go"),
    (["he", "said", "「", "はい", "」", "twice"], "he said「はい」twice"),
    (["“你", "好”", "他", "说", "—", "对"], "“你好”他说—对"),
    (["人々", "が", "集まる"], "人々が集まる"),
    (["น้ำ", "กิน", "ดี"], "น้ำกินดี"),
    (["안녕하세요", "여러분"], "안녕하세요 여러분"),
    (["Where's", "the", "money?"], "Where's the money?"),
    (["wait", "—", "no"], "wait — no"),
    (["नमस्ते", "दोस्तों"], "नमस्ते दोस्तों"),
]


@pytest.mark.parametrize("words, text", WRITTEN)
def test_words_are_joined_the_way_their_script_is_written(words, text):
    assert join_words(words) == text
    assert written_text(" ".join(words)) == text
    assert written_text(text) == text


def test_text_without_such_a_script_is_returned_as_it_is():
    for text in ("two  spaces\nand a line", " padded ", "", None):
        assert written_text(text) == text


def test_split_words_undoes_the_joining():
    assert split_words("今天用iPhone拍，好！") == ["今", "天", "用", "iPhone", "拍，", "好！"]
    assert split_words("说“你好”吧「OK」") == ["说", "“你", "好”", "吧", "「OK」"]
    assert split_words("plain words, kept") == ["plain", "words,", "kept"]


def test_mixed_clip_text_gets_its_timed_words_back():
    timed = [{"text": text} for text in ("Open", "the", "door.", "今天", "很", "好。", "Bye")]
    assert caption_tokens("Open the door. 今天很好。Bye", timed) == [word["text"] for word in timed]
    # Text stored before this rule has a space between the words, and reads the same.
    assert caption_tokens("Open the door. 今天 很 好。 Bye", timed) == [word["text"] for word in timed]
    assert caption_tokens("Open iPhone 不错", timed) == ["Open", "iPhone", "不", "错"]


def _lines(tmp_path, texts, **options):
    words = [{"text": text, "start": i * 0.3, "end": i * 0.3 + 0.28} for i, text in enumerate(texts)]
    out = tmp_path / "captions.ass"
    assert captions.build_assemblyai_ass_subtitles(
        video_path=tmp_path / "clip.mp4", clip_start=0.0, clip_end=3.0, output_ass_path=out,
        video_width=1080, video_height=1920, caption_words=words, **options,
    )
    return [line.split(",,", 2)[-1] for line in out.read_text(encoding="utf-8").splitlines() if line.startswith("Dialogue")]


def _plain(line):
    import re
    return re.sub(r"\{[^}]*\}", "", line)


def test_caption_lines_keep_a_highlight_per_character_without_spaces(tmp_path):
    lines = _lines(tmp_path, ["今", "天", "很"])
    assert [_plain(line) for line in lines] == ["今天很"] * 3
    highlight = lines[0].split("今")[0].rsplit("\\c", 1)[1]
    assert [text for line in lines for text in "今天很" if line.split(text)[0].endswith("\\c" + highlight)] == ["今", "天", "很"]
    assert {_plain(line) for line in _lines(tmp_path, ["用", "iPhone", "拍"])} == {"用 iPhone 拍"}
    assert {_plain(line) for line in _lines(tmp_path, ["all", "of", "it"])} == {"all of it"}


def test_line_widths_count_only_the_spaces_that_are_drawn():
    assert captions.split_caption_chunk([100.0] * 4, [0.0] * 4, 400) == [(0, 4)]
    assert captions.split_caption_chunk([100.0] * 4, 20.0, 400) == [(0, 2), (2, 4)]


def test_planned_clip_text_keeps_the_spaces_of_other_scripts(tmp_path):
    video = tmp_path / "source.mp4"
    texts = ["今", "天", "讲", "machine", "learning", "吧"]
    video.with_suffix(".transcript_cache.json").write_text(json.dumps({
        "version": 1, "language_code": "zh", "text": "", "utterances": [],
        "words": [{"text": text, "start": i * 300, "end": i * 300 + 280} for i, text in enumerate(texts)],
    }), encoding="utf-8")
    assert _planned_text(video, [(0.0, 3.0)]) == "今天讲 machine learning 吧"


def test_needs_space_between_plain_words():
    assert needs_space("a", "b") and not needs_space("", "b")


def test_a_moment_in_a_script_without_spaces_has_enough_words():
    """Every clip of a Chinese or Japanese video was once left out as "fewer than three words"."""
    from src.ai import CompactTranscriptSegment, _parse_transcript_lines, _validate_segments
    from src.media.story import _found

    lines = _parse_transcript_lines("[00:00 - 00:20] 你现在算有两个故乡嘛对不对\n[00:20 - 00:40] 欢迎回来")
    chosen = CompactTranscriptSegment(start_time="00:00", end_time="00:40", relevance_score=0.9)
    assert [segment.text for segment in _validate_segments([chosen], lines, [])] == ["你现在算有两个故乡嘛对不对 欢迎回来"]
    words = [{"text": text} for text in ("你", "现在", "算", "有", "两", "个", "故", "乡")]
    assert _found("两个故乡", words, 0, 7) == (4, 7)

"""The word-level edge rules: what a clip gets when sentence units cannot place its edges.

``media.sentence_bounds`` places a highlight's edges. These rules still run for stored ranges that are
rendered again, for a clip with a cold-open teaser, for a planned clip over its cap and whenever the
sentence units are unavailable. Each test is one way such a clip used to open or close inside a sentence.

Synthetic transcripts only.
"""

import json

import pytest

from src.media import timeline
from src.media.common import CLIP_END_NEXT_WORD_GUARD_SECONDS

WORD = 0.30
GAP = 0.05
STEP = WORD + GAP
# What pause cleanup keeps on each side of a silence it cuts.
EDGE = timeline.PAUSE_EDGE_PADDING_SECONDS


def _sentences(spec, punctuate=True, lower_case=False):
    """Words for [(word count, silence after), ...]: sentence 3's fourth word is "S3w4" ("s3w4." when last)."""
    words, cursor = [], 0.0
    for number, (count, pause) in enumerate(spec, start=1):
        for position in range(1, count + 1):
            text = f"{'s' if lower_case or position > 1 else 'S'}{number}w{position}"
            if punctuate and position == count:
                text += "."
            words.append({
                "text": text, "start": int(round(cursor * 1000)), "end": int(round((cursor + WORD) * 1000)),
                "confidence": 0.99,
            })
            cursor += STEP
        cursor += pause
    return words


def _video(tmp_path, words):
    video = tmp_path / "source.mp4"
    video.with_suffix(".transcript_cache.json").write_text(
        json.dumps({"version": 2, "language_code": "en", "utterances": [], "words": words}), encoding="utf-8")
    return video


def _word(words, text):
    found = next(word for word in words if word["text"] == text)
    return found["start"] / 1000, found["end"] / 1000


def _spoken(video, ranges):
    return timeline.keep_ranges_transcript_text(video, ranges).split()


def _splits_a_word(words, ranges):
    edges = [edge for start, end in ranges for edge in (start, end)]
    return any(word["start"] / 1000 + 0.02 < edge < word["end"] / 1000 - 0.02 for edge in edges for word in words)


@pytest.fixture(autouse=True)
def _no_media(monkeypatch):
    # The sidecar stands in for a source file; its length is never the limit here.
    monkeypatch.setattr(timeline, "ffprobe_duration", lambda path: 10_000.0)


# --- the length cap -----------------------------------------------------------------------------


def test_the_cap_does_not_leave_one_word_of_the_next_sentence(tmp_path):
    # Pause cleanup cut the silence after sentence 18, so sentence 19 opens a new range. The cap falls
    # 0.7s into it: the clip used to end "... s18w10. S19w1".
    words = _sentences([(10, 0.0)] * 17 + [(10, 1.5)] + [(10, 0.0)] * 3)
    video = _video(tmp_path, words)
    finished = _word(words, "s18w10.")[1] + EDGE
    opening = _word(words, "S19w1")[0] - EDGE
    ranges = [(finished - 59.3, finished), (opening, opening + 6.0)]

    capped = timeline.clamp_keep_ranges_to_max_duration(video, ranges, 60.0)

    assert capped == [ranges[0]]
    assert _spoken(video, capped)[-1] == "s18w10."


def test_the_cap_backs_off_to_a_sentence_that_ended_before_a_pause_cut(tmp_path):
    # The cap falls ten words into a twenty-word sentence that began after a cut pause. The full stop
    # 3.8s of playing time earlier is inside the back-off, but in the range before.
    words = _sentences([(10, 0.0)] * 15 + [(10, 1.5)] + [(20, 0.0)] + [(10, 0.0)] * 2)
    video = _video(tmp_path, words)
    finished = _word(words, "s16w10.")[1] + EDGE
    opening = _word(words, "S17w1")[0] - EDGE
    ranges = [(0.0, finished), (opening, _word(words, "s17w20.")[1] + 0.3)]
    assert sum(end - start for start, end in ranges) > 60.0

    capped = timeline.clamp_keep_ranges_to_max_duration(video, ranges, 60.0)

    assert capped == [ranges[0]]
    assert _spoken(video, capped)[-1] == "s16w10."


def test_the_cap_ends_on_the_last_word_when_no_sentence_ended_close_enough(tmp_path):
    # A 16s cap backs off 4s at most. The full stop in the range before is further than that, so the
    # clip ends on the last whole word before the cap, as it does inside a single range.
    words = _sentences([(10, 1.5)] + [(60, 0.0)])
    video = _video(tmp_path, words)
    finished = _word(words, "s1w10.")[1] + EDGE
    opening = _word(words, "S2w1")[0] - EDGE
    ranges = [(0.0, finished), (opening, opening + 20.0)]

    capped = timeline.clamp_keep_ranges_to_max_duration(video, ranges, 16.0)

    assert len(capped) == 2 and capped[0] == ranges[0]
    assert sum(end - start for start, end in capped) <= 16.0
    assert not _splits_a_word(words, capped)
    assert not _spoken(video, capped)[-1].endswith(".")


def test_the_cap_drops_a_range_it_reaches_only_part_of_a_word_of(tmp_path):
    # The cap falls inside the first word after a cut pause: that sliver of a word is not played.
    words = _sentences([(10, 1.5)] + [(60, 0.0)])
    video = _video(tmp_path, words)
    finished = _word(words, "s1w10.")[1] + EDGE
    opening = _word(words, "S2w1")[0]
    ranges = [(0.0, finished), (opening - 0.4, opening + 20.0)]

    capped = timeline.clamp_keep_ranges_to_max_duration(video, ranges, finished + 0.55)

    assert capped == [ranges[0]]


def test_the_cap_without_a_transcript_still_cuts_at_the_cap(tmp_path):
    ranges = [(0.0, 40.0), (45.0, 90.0)]
    capped = timeline.clamp_keep_ranges_to_max_duration(tmp_path / "missing.mp4", ranges, 60.0)
    assert capped == [(0.0, 40.0), (45.0, 65.0)]


# --- the end of the clip ------------------------------------------------------------------------


def test_a_fragment_after_a_pause_cut_is_dropped_with_its_range(tmp_path):
    # The end label fell three words into a 40-word sentence, after a cut pause. The finished sentence is
    # in the range before, where the tail drop did not look: the clip grew 5.5s into the long sentence.
    words = _sentences([(10, 0.0)] * 4 + [(10, 1.5)] + [(40, 0.0)] + [(10, 0.0)])
    video = _video(tmp_path, words)
    finished = _word(words, "s5w10.")[1] + EDGE
    opening = _word(words, "S6w1")[0] - EDGE
    ranges = [(0.0, finished), (opening, _word(words, "s6w3")[1] + 0.05)]

    extended = timeline.extend_keep_ranges_to_sentence_boundary(video, ranges)

    assert extended == [ranges[0]]
    assert _spoken(video, extended)[-1] == "s5w10."


def test_a_long_stretch_after_a_pause_cut_is_not_a_fragment(tmp_path):
    # Fourteen words of the next sentence are part of the pick, not a scrap to drop. The clip keeps
    # them and ends on a whole word.
    words = _sentences([(10, 0.0)] * 4 + [(10, 1.5)] + [(40, 0.0)] + [(10, 0.0)])
    video = _video(tmp_path, words)
    finished = _word(words, "s5w10.")[1] + EDGE
    opening = _word(words, "S6w1")[0] - EDGE
    ranges = [(0.0, finished), (opening, _word(words, "s6w14")[1] + 0.02)]

    extended = timeline.extend_keep_ranges_to_sentence_boundary(video, ranges)

    assert extended[0] == ranges[0]
    assert _spoken(video, extended)[-1] == "s6w14"
    assert extended[-1][1] <= ranges[-1][1] + 0.4


def test_a_short_range_from_elsewhere_in_the_source_is_not_a_tail(tmp_path):
    # Two clips merged by hand: the second is six words of a long sentence, three sentences on from the
    # first. Speech was skipped between them, so it is a chosen piece and not the first clip's leftover.
    words = _sentences([(10, 0.0)] * 6 + [(40, 0.0)] + [(10, 0.0)])
    video = _video(tmp_path, words)
    ranges = [
        (0.0, _word(words, "s3w10.")[1] + 0.02),
        (_word(words, "S7w1")[0], _word(words, "s7w6")[1] + 0.02),
    ]

    extended = timeline.extend_keep_ranges_to_sentence_boundary(video, ranges)

    assert extended[0] == ranges[0]
    assert len(extended) == 2
    assert _spoken(video, extended)[-1] == "s7w6"
    assert extended[-1][1] <= ranges[-1][1] + 0.4


def test_a_fragment_after_a_cut_filler_is_still_dropped(tmp_path):
    # Cleanup removed "um," between the finished sentence and three words of the next one. A filler in
    # the cut is still a cleanup cut.
    words = _sentences([(10, 0.0)] * 5 + [(1, 0.0)] + [(40, 0.0)] + [(10, 0.0)])
    filler = next(word for word in words if word["text"] == "S6w1.")
    filler["text"] = "um,"
    video = _video(tmp_path, words)
    ranges = [(0.0, filler["start"] / 1000), (filler["end"] / 1000, _word(words, "s7w3")[1] + 0.05)]

    extended = timeline.extend_keep_ranges_to_sentence_boundary(video, ranges)

    assert len(extended) == 1
    assert _spoken(video, extended)[-1] == "s5w10."


def test_a_teaser_played_first_is_never_read_as_the_tail(tmp_path):
    words = _sentences([(10, 0.0)] * 3 + [(40, 0.0)])
    video = _video(tmp_path, words)
    body_end = _word(words, "s4w2")[1] + 0.05
    # [teaser, body]: the body's own range holds the finished sentence, so only its fragment goes.
    ranges = [(_word(words, "S3w1")[0], _word(words, "s3w10.")[1]), (0.0, body_end)]

    extended = timeline.extend_keep_ranges_to_sentence_boundary(video, ranges)

    assert extended[0] == ranges[0]
    assert _spoken(video, [extended[1]])[-1] == "s3w10."


def test_the_end_does_not_move_into_a_sentence_it_cannot_finish(tmp_path):
    # The label ends six seconds into a 40-word sentence with no full stop in reach. The clip used to
    # play 5.5s more of it and stop inside a word.
    words = _sentences([(10, 0.0)] * 5 + [(40, 0.0)] + [(10, 0.0)])
    video = _video(tmp_path, words)
    label_end = 23.0
    said_at_label = next(word for word in words if word["start"] / 1000 < label_end < word["end"] / 1000)

    extended = timeline.extend_keep_ranges_to_sentence_boundary(video, [(0.0, label_end)])

    assert not _splits_a_word(words, extended)
    assert _spoken(video, extended)[-1] == said_at_label["text"]
    # The word being said at the label is finished, clear of the next one.
    following = next(word for word in words if word["start"] > said_at_label["start"])
    assert said_at_label["end"] / 1000 <= extended[0][1] <= following["start"] / 1000 - CLIP_END_NEXT_WORD_GUARD_SECONDS + 1e-6


def test_stored_ranges_of_unpunctuated_speech_do_not_grow_when_rendered_again(tmp_path):
    # Speech transcribed without full stops has no sentence end to reach. Ranges stored on a pause
    # used to gain 5.5s every time the clip was rendered again.
    words = _sentences([(10, 1.0)] * 8, punctuate=False, lower_case=True)
    video = _video(tmp_path, words)
    stored = [(0.0, _word(words, "s3w10")[1] + 0.2)]

    assert timeline.extend_keep_ranges_to_sentence_boundary(video, stored) == stored


def test_a_sentence_that_finishes_in_reach_is_still_finished(tmp_path):
    words = _sentences([(10, 0.0)] * 6)
    video = _video(tmp_path, words)

    extended = timeline.extend_keep_ranges_to_sentence_boundary(video, [(0.0, _word(words, "s3w4")[1])])

    assert _spoken(video, extended)[-1] == "s3w10."


# --- the opening --------------------------------------------------------------------------------


def test_a_start_inside_a_sentence_goes_back_to_its_first_word_when_that_is_close(tmp_path):
    # Analysis lines used to break inside sentences, at least sixteen words in: further back than the
    # 3s the snap looked, so the clip opened mid-sentence.
    words = _sentences([(10, 0.0)] * 2 + [(30, 0.0)] + [(10, 0.0)] * 6)
    video = _video(tmp_path, words)
    label = float(int(_word(words, "S3w1")[0] + 4.5))

    snapped = timeline.snap_keep_ranges_to_sentence_start(video, [(label, 45.0)])

    assert _spoken(video, snapped)[0] == "S3w1"


def test_a_start_deep_inside_a_sentence_opens_on_the_next_one(tmp_path):
    words = _sentences([(10, 0.0)] * 2 + [(30, 0.0)] + [(10, 0.0)] * 6)
    video = _video(tmp_path, words)
    label = float(int(_word(words, "S3w1")[0] + 8.0))
    assert _word(words, "S4w1")[0] - label <= timeline.CLIP_START_SENTENCE_FORWARD_SECONDS

    snapped = timeline.snap_keep_ranges_to_sentence_start(video, [(label, 45.0)])

    assert _spoken(video, snapped)[0] == "S4w1"


def test_a_start_with_no_sentence_start_near_it_stays_on_a_whole_word(tmp_path):
    words = _sentences([(10, 0.0)] + [(80, 0.0)] + [(10, 0.0)])
    video = _video(tmp_path, words)
    label = float(int(_word(words, "S2w1")[0] + 12.0))

    snapped = timeline.snap_keep_ranges_to_sentence_start(video, [(label, 45.0)])

    assert not _splits_a_word(words, snapped)
    assert abs(snapped[0][0] - label) <= 1.0


def _hesitation(first_text, after_pause_text, punctuate):
    """Twenty words of context, then "... w4 <0.9s pause> w5 ..." inside one sentence."""
    words = _sentences([(10, 0.0)] * 2, punctuate=punctuate, lower_case=not punctuate)
    cursor = words[-1]["end"] / 1000 + GAP
    for position in range(1, 13):
        if position == 5:
            cursor += 0.9
        text = {1: first_text, 5: after_pause_text}.get(position, f"t{position}")
        if punctuate and position == 12:
            text += "."
        words.append({"text": text, "start": int(round(cursor * 1000)), "end": int(round((cursor + WORD) * 1000)),
                      "confidence": 0.99})
        cursor += STEP
    following = _sentences([(10, 0.0)] * 6, punctuate=punctuate, lower_case=not punctuate)
    for word in following:
        words.append({**word, "text": f"x{word['text']}", "start": word["start"] + int(cursor * 1000),
                      "end": word["end"] + int(cursor * 1000)})
    return words


def test_a_breath_inside_a_written_sentence_is_not_an_opening(tmp_path):
    # "The thing is ... that nobody checks." A lower-case word after a short pause carries the sentence on.
    words = _hesitation("Opening", "that", punctuate=True)
    video = _video(tmp_path, words)
    label = float(int(_word(words, "that")[0]))

    snapped = timeline.snap_keep_ranges_to_sentence_start(video, [(label, label + 30.0)])

    assert _spoken(video, snapped)[0] == "Opening"


def test_a_capital_after_a_pause_still_opens_a_sentence(tmp_path):
    words = _hesitation("Opening", "Then", punctuate=True)
    video = _video(tmp_path, words)
    label = float(int(_word(words, "Then")[0]))

    snapped = timeline.snap_keep_ranges_to_sentence_start(video, [(label, label + 30.0)])

    assert _spoken(video, snapped)[0] == "Then"


def test_a_pause_is_still_the_opening_in_speech_without_punctuation(tmp_path):
    words = _hesitation("opening", "that", punctuate=False)
    video = _video(tmp_path, words)
    label = float(int(_word(words, "that")[0]))

    snapped = timeline.snap_keep_ranges_to_sentence_start(video, [(label, label + 30.0)])

    assert _spoken(video, snapped)[0] == "that"

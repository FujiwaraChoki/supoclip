"""Reviewed clip edges on a source downloaded in sections, from the analysis to the render.

Synthetic transcripts only. Each test takes a segment through the pipeline's own functions (the edge
review, the move onto the source's timeline, section planning, the stitched transcript, localization, the
render's ranges) and checks which words the clip plays and which seconds of the source they come from.
"""

import copy
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src import ai, youtube_source
from src.config import Config, set_config_override
from src.media import render_ranges, sentence_bounds
from src.segment_edges import (
    EDGE_KEY,
    EDGE_OFFSET_KEY,
    LOCAL_WINDOW_CUTS_KEY,
    LOCAL_WINDOW_KEY,
    local_window_cuts,
    reviewed_edges,
)
from src.services import video_service
from src.services.video_service import VideoService
from src.source_range import SourceRange, restored_segment, shift_segment
from src.youtube_source import (
    build_time_map,
    load_time_map,
    localize_segment,
    materialize_clip_source,
    merge_ranges,
    ranges_from_segments,
    save_time_map,
    shift_transcript,
)

VIDEO_ID = "abcdefghijk"
URL = f"https://www.youtube.com/watch?v={VIDEO_ID}"
PADDING = 10.0
NUMBERS = ["one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve"]

# Three scenes of one video, minutes apart. [(speaker, sentence, start seconds, seconds per word)]
HARBOUR = [
    *[("A", f"Boat {NUMBERS[k]} left the pier before the sun was up.", 96.0 + 5 * k, 0.3) for k in range(10)],
    # Still being said when the harbour clip's padded section ends, at 02:30.
    ("A", "Down at the harbour the boats were already waiting for the tide to turn.", 147.0, 0.5),
]
LONG_OPENING = (
    "The first thing my grandmother taught me about cooking for a crowd was that you always start the onions "
    "long before anyone is hungry because the smell alone will bring every single person to the table."
)
KITCHEN = [
    ("A", "Nobody in this kitchen ever measures anything.", 296.0, 0.5),
    ("A", LONG_OPENING, 300.0, 0.5),                                                     # 300.0 - 317.9
    ("A", "It changed how I cook forever.", 318.5, 0.4),
    ("A", "Salt goes in before the water boils.", 321.4, 0.4),
    ("A", "Butter waits until the very last minute.", 324.8, 0.4),
    ("A", "Nothing ever burns that way.", 328.0, 0.4),                                   # ends 329.92
    ("A", "So why does everybody I know keep adding the salt at the very end then?", 331.5, 0.5),   # ends 338.9
    ("B", "Because that is how their mothers did it and nobody ever asked.", 339.4, 0.5),           # ends 345.3
    ("A", "Anyway that is the whole secret.", 346.5, 0.4),
    ("A", "Now let me show you the stove.", 350.0, 0.4),
]
GARDEN = [
    # Half said when the garden clip's padded section begins, at 08:20.
    ("B", "By the end of August the tomatoes were finally ripe.", 497.5, 0.5),
    *[("B", f"Row {NUMBERS[k]} of the garden needed water every single morning.", 504.0 + 5 * k, 0.3)
      for k in range(12)],
]
STORY = HARBOUR + KITCHEN + GARDEN
STORY_SECONDS = 600.0
# What the analysis picked. The kitchen pick is labelled inside its long opening sentence and inside a
# question: the rules open it 12 s earlier and close it 13.3 s later, on the answer.
HARBOUR_PICK = {"start_time": "01:50", "end_time": "02:20"}
KITCHEN_PICK = {"start_time": "05:12", "end_time": "05:32"}
GARDEN_PICK = {"start_time": "08:30", "end_time": "09:00"}
KITCHEN_EDGES = [300.0, 345.3]
KITCHEN_TEXT = " ".join(text for _speaker, text, _start, _pace in KITCHEN[1:8])
# What the kitchen clip plays from a section fetched for its labels alone (05:02-05:42): that section begins
# inside the long opening sentence and ends inside the answer, and the clip takes neither half.
KITCHEN_WHOLE_SENTENCES = " ".join(text for _speaker, text, _start, _pace in KITCHEN[2:7])
KITCHEN_WHOLE_PLAYED = [pytest.approx((318.4, 339.25), abs=0.002)]


def _words(sentences, shift=0.0):
    words = []
    for speaker, text, start, pace in sentences:
        for position, token in enumerate(text.split()):
            begin = start + position * pace + shift
            words.append({
                "text": token, "start": int(round(begin * 1000)), "end": int(round((begin + pace * 0.8) * 1000)),
                "confidence": 0.99, "speaker": speaker,
            })
    return words


def _transcript(sentences, shift=0.0):
    return {"version": 2, "language_code": "en", "utterances": [], "words": _words(sentences, shift)}


def _audio(directory: Path, sentences, shift=0.0, name="audio") -> Path:
    """An audio path with its word sidecar (the file itself is never read)."""
    directory.mkdir(parents=True, exist_ok=True)
    audio = directory / f"{name}.m4a"
    audio.with_suffix(".transcript_cache.json").write_text(json.dumps(_transcript(sentences, shift)), encoding="utf-8")
    return audio


def _said_between(sentences, start, end):
    """The words of ``sentences`` whose middle is inside ``start``-``end`` (source seconds)."""
    return " ".join(
        word["text"] for word in _words(sentences) if start * 1000 <= (word["start"] + word["end"]) / 2 <= end * 1000
    )


@pytest.fixture
def sections(tmp_path, monkeypatch):
    """The real section planner and stitcher, with the downloads and ffmpeg replaced."""
    config = Config()
    config.temp_dir = str(tmp_path / "temp")
    config.youtube_proxy_url = "http://user-session-{session}:pass@gw.example:823"
    config.youtube_proxy_country = ""
    config.youtube_pot_provider_url = ""
    config.youtube_section_padding_seconds = PADDING
    config.youtube_source_cache = True
    config.media_storage = "local"
    config.hook_first_teaser = False
    config.clip_edge_review = True
    config.clip_edge_listen = "off"
    set_config_override(config)
    state = SimpleNamespace(config=config, requested=[], seam=0.0)

    def download(_url, _video_id, start, end, dest, **_kwargs):
        state.requested.append((start, end))
        dest.write_bytes(b"section")
        # A section starts on a frame: a little after where the one before it ended.
        return dest, start + (state.seam if len(state.requested) > 1 else 0.0), end

    def assemble(slices, dest):
        time_map = build_time_map([(start, end) for _piece, start, end in slices])
        save_time_map(dest, time_map)
        return time_map

    monkeypatch.setattr(youtube_source, "download_section_file", download)
    monkeypatch.setattr(youtube_source, "assemble_timeline", assemble)
    monkeypatch.setattr(sentence_bounds, "_audio_levels", lambda *_args, **_kwargs: None)
    sentence_bounds._INDEX_CACHE.clear()
    try:
        yield state
    finally:
        set_config_override(None)
        sentence_bounds._INDEX_CACHE.clear()


@pytest.fixture
def review(monkeypatch):
    """The edge review with the model's answer scripted: {clip number: (opening id, closing id)}."""
    answer = {}

    async def fake(_clips):
        return dict(answer)

    monkeypatch.setattr(ai, "review_clip_edges", fake)
    return answer


async def _reviewed(audio: Path, picks):
    return await VideoService._review_segment_edges([dict(pick) for pick in picks], audio, "auto")


def _materialize(segments, audio: Path, duration=STORY_SECONDS) -> Path:
    return materialize_clip_source(URL, VIDEO_ID, segments, duration=duration, audio_path=audio)


def _play(render: Path, segment):
    """(words the clip plays, source seconds they come from), as the task renders a segment."""
    time_map = load_time_map(render)
    local = localize_segment(segment, time_map) if time_map else segment
    resolved = render_ranges.resolve_render_ranges(render, local, None, 60.0)
    played = time_map.to_original_ranges(resolved.keep_ranges) if time_map else resolved.keep_ranges
    return resolved.text, [(round(start, 3), round(end, 3)) for start, end in played]


# --- section planning --------------------------------------------------------------------------------


def test_sections_are_planned_around_the_reviewed_edges_and_not_around_a_pair_that_cannot_be_trusted():
    labels = {"start_time": "05:12", "end_time": "05:32"}
    assert ranges_from_segments([labels]) == [(312.0, 332.0)]
    # The reviewed first word starts before the label and the last one ends after it. The range stays on
    # whole seconds, as labels are, so every label still falls on a whole second of the stitched file.
    assert ranges_from_segments([{**labels, EDGE_KEY: KITCHEN_EDGES}]) == [(300.0, 346.0)]
    assert ranges_from_segments([{**labels, EDGE_KEY: [299.4, 345.0]}]) == [(299.0, 345.0)]
    # Edges inside the labels (a pick that opens and closes on action) do not shrink the download.
    assert ranges_from_segments([{**labels, EDGE_KEY: [315.0, 330.0]}]) == [(312.0, 332.0)]
    # A hook teaser is still fetched, and explicit ranges still decide alone.
    hooked = {**labels, EDGE_KEY: KITCHEN_EDGES, "hook_start_time": "05:20", "hook_end_time": "05:24"}
    assert ranges_from_segments([hooked]) == [(300.0, 346.0), (320.0, 324.0)]
    assert ranges_from_segments([{**labels, EDGE_KEY: KITCHEN_EDGES, "source_ranges": [[400.0, 420.0]]}]) == [(400.0, 420.0)]
    # A pair on another timeline, or one that is not two real times, never widens or moves a download.
    for bad in ([30.0, 75.3], [1300.0, 1345.3], [300.0, 2000.0], [345.3, 300.0], [float("nan"), 345.3],
                [300.0, float("inf")], ["300", "345.3"], [300.0], [300.0, None], [True, 345.3], "300-345", 7, None, {}):
        assert ranges_from_segments([{**labels, EDGE_KEY: bad}]) == [(312.0, 332.0)], bad


def test_stored_edges_count_only_when_they_are_two_times_next_to_their_labels():
    segment = {EDGE_KEY: [300.0, 345.3]}
    assert reviewed_edges(segment, 312.0, 332.0) == (300.0, 345.3)
    assert reviewed_edges(segment, 312, 332) == (300.0, 345.3)
    assert reviewed_edges({EDGE_KEY: (300, 345)}, 312.0, 332.0) == (300.0, 345.0)
    # No labels to hold the pair against, or labels the pair plays nothing of.
    assert reviewed_edges(segment, None, 332.0) is None
    assert reviewed_edges(segment, 332.0, 312.0) is None
    assert reviewed_edges(segment, 345.3, 360.0) is None
    assert reviewed_edges(segment, 280.0, 300.0) is None
    # Further outside the labels than a review can put an edge.
    assert reviewed_edges({EDGE_KEY: [281.9, 345.3]}, 312.0, 332.0) is None
    assert reviewed_edges({EDGE_KEY: [300.0, 362.1]}, 312.0, 332.0) is None
    assert reviewed_edges({EDGE_KEY: [282.0, 362.0]}, 312.0, 332.0) == (282.0, 362.0)
    for bad in (None, [], [1.0], [1.0, 2.0, 3.0], ["1", "2"], [2.0, 1.0], [1.0, 1.0], [-1.0, 2.0],
                [float("nan"), 2.0], [1.0, float("inf")], [False, True], {"start": 1.0}, "1,2", 12.5):
        assert reviewed_edges({EDGE_KEY: bad}, 0.0, 10.0) is None, bad
    assert reviewed_edges(None, 0.0, 10.0) is None and reviewed_edges({}, 0.0, 10.0) is None


# --- the whole path ----------------------------------------------------------------------------------


async def test_an_unmoved_review_past_the_padding_is_downloaded_and_cut_on_its_own_words(tmp_path, sections, review):
    audio = _audio(tmp_path / "source", STORY)
    segments = await _reviewed(audio, [HARBOUR_PICK, KITCHEN_PICK, GARDEN_PICK])
    kitchen = segments[1]
    # The model changed nothing: the labels stay, and the edges the rules resolved are pinned. They sit
    # 12 s before the first label and 13.3 s after the last one, both past the 10 s a section is padded by.
    assert (kitchen["start_time"], kitchen["end_time"]) == ("05:12", "05:32")
    assert kitchen[EDGE_KEY] == pytest.approx(KITCHEN_EDGES)

    render = _materialize(segments, audio)

    needed = merge_ranges(ranges_from_segments(segments), padding=PADDING, duration=STORY_SECONDS)
    assert needed[1] == (290.0, 356.0)
    time_map = load_time_map(render)
    assert time_map.covered_local_range(290.0, 356.0) is not None
    text, played = _play(render, kitchen)
    assert text == KITCHEN_TEXT
    assert played == [pytest.approx((299.9, 345.65), abs=0.002)]
    # The other clips of the same file still play their own scenes.
    assert _play(render, segments[0])[0].startswith("Boat four left the pier")
    assert _play(render, segments[2])[0].startswith("Row two of the garden")


async def test_a_part_of_a_long_video_moves_its_reviewed_edges_onto_the_source_with_the_labels(tmp_path, sections, review):
    # The part 01:00-11:00 is analysed on its own timeline: every word is 60 s earlier there.
    part = SourceRange(60, 660.0, 3600.0)
    audio = _audio(tmp_path / "part", STORY, shift=-60.0)
    save_time_map(audio, part.time_map())
    picked = await _reviewed(audio, [{"start_time": "00:50", "end_time": "01:20"},
                                     {"start_time": "04:12", "end_time": "04:32"},
                                     {"start_time": "07:30", "end_time": "08:00"}])
    assert picked[1][EDGE_KEY] == pytest.approx([240.0, 285.3])

    segments = [shift_segment(segment, part.start) for segment in picked]

    kitchen = segments[1]
    assert (kitchen["start_time"], kitchen["end_time"]) == ("05:12", "05:32")
    assert kitchen[EDGE_KEY] == pytest.approx(KITCHEN_EDGES) and kitchen[EDGE_OFFSET_KEY] == 60
    render = _materialize(segments, audio, duration=part.source_duration)
    text, played = _play(render, kitchen)
    assert text == KITCHEN_TEXT
    assert played == [pytest.approx((299.9, 345.65), abs=0.002)]
    # A plan read back for a retry keeps the pair as it is: it carries the record of its move.
    again = restored_segment(json.loads(json.dumps(kitchen)), part.start)
    assert again[EDGE_KEY] == pytest.approx(KITCHEN_EDGES) and again[EDGE_OFFSET_KEY] == 60


async def test_without_a_review_a_clip_never_reads_on_into_the_section_stitched_in_next_to_it(tmp_path, sections):
    # No stored edges (the review is off, or failed): sections are the labels and their padding, and the
    # rules run on the stitched transcript, where the harbour's last words run straight into the kitchen's.
    audio = _audio(tmp_path / "source", STORY)
    segments = [dict(HARBOUR_PICK), dict(KITCHEN_PICK), dict(GARDEN_PICK)]
    render = _materialize(segments, audio)
    time_map = load_time_map(render)
    assert [(span.original_start, span.original_end) for span in time_map.spans] == [
        (100.0, 150.0), (302.0, 342.0), (500.0, 550.0)]
    local = localize_segment(segments[1], time_map)
    assert local[LOCAL_WINDOW_KEY] == [50.0, 90.0]
    # Read without its window, the kitchen clip opens in the harbour section and closes in the garden one.
    across = sentence_bounds.sentence_bounds(render, 60.0, 80.0, 60.0)
    assert across[0] < 50.0 and across[1] > 90.0

    text, played = _play(render, segments[1])

    # Inside its own section, and on whole sentences: not from the section's first frame (the middle of the
    # long opening sentence) to its last (the middle of the answer).
    assert played == KITCHEN_WHOLE_PLAYED
    assert text == KITCHEN_WHOLE_SENTENCES
    assert "harbour" not in text and "tomatoes" not in text


async def test_reviewed_edges_the_file_does_not_hold_fall_back_to_the_labels_inside_their_own_section(tmp_path, sections, review):
    audio = _audio(tmp_path / "source", STORY)
    segments = await _reviewed(audio, [HARBOUR_PICK, KITCHEN_PICK, GARDEN_PICK])
    # A file that was fetched for the labels only (as every file was before the edges were planned in).
    render = _materialize([{key: value for key, value in segment.items() if key != EDGE_KEY} for segment in segments], audio)
    local = localize_segment(segments[1], load_time_map(render))
    assert EDGE_KEY not in local and local[LOCAL_WINDOW_KEY] == [50.0, 90.0]

    text, played = _play(render, segments[1])

    assert played == KITCHEN_WHOLE_PLAYED
    assert text == KITCHEN_WHOLE_SENTENCES


async def test_sections_that_meet_a_few_frames_apart_still_hold_the_reviewed_edges(tmp_path, sections, review, monkeypatch):
    # The kitchen section is fetched in windows, and each piece starts 0.1 s after the one before it ended,
    # which the cache accepts as covered. The reviewed clip crosses the first seam, at 05:20.
    sections.seam = 0.1
    monkeypatch.setattr(youtube_source, "SECTION_WINDOW_SECONDS", 30)
    audio = _audio(tmp_path / "source", KITCHEN)
    segments = await _reviewed(audio, [KITCHEN_PICK])
    render = _materialize(segments, audio)
    time_map = load_time_map(render)
    assert [(span.original_start, span.original_end) for span in time_map.spans] == [
        (290.0, 320.0), (320.1, 350.0), (350.1, 356.0)]
    local = localize_segment(segments[0], time_map)
    assert local[EDGE_KEY] == pytest.approx([10.0, 55.2])
    assert local[LOCAL_WINDOW_KEY] == pytest.approx([0.0, 65.8])

    text, played = _play(render, segments[0])

    assert text == KITCHEN_TEXT
    assert played[0][0] == pytest.approx(299.9, abs=0.002) and played[-1][1] == pytest.approx(345.65, abs=0.002)


# A hundred words without a full stop: the whole transcript divides them after every fortieth (at 03:40 and
# 04:00). A section that starts at 03:50 holds only the last forty, which are one sentence there.
RUN_ON = " ".join(["so", *(NUMBERS[k % 12] for k in range(98)), "done."])
LECTURE = [
    ("A", "Welcome back to the lecture.", 190.0, 0.4),
    ("A", RUN_ON, 200.0, 0.5),                                               # 200.0 - 249.9
    ("A", "Next comes the part everybody remembers.", 251.0, 0.4),           # ends 253.32
    ("A", "Then the room went completely quiet.", 254.0, 0.4),               # ends 256.32
    ("A", "Nobody said a word for minutes.", 257.0, 0.4),                    # ends 259.32
    ("A", "After that we all went home.", 261.0, 0.4),
]


async def test_reviewed_words_are_found_when_a_section_divides_a_long_sentence_at_other_words(tmp_path, sections, review):
    audio = _audio(tmp_path / "source", LECTURE)
    segments = await _reviewed(audio, [{"start_time": "04:01", "end_time": "04:18"}])
    lecture = segments[0]
    # Reviewed on the whole transcript: the clip opens where the run-on sentence was divided, at 04:00.
    assert lecture[EDGE_KEY] == pytest.approx([240.0, 259.32])
    render = _materialize(segments, audio)
    time_map = load_time_map(render)
    assert [(span.original_start, span.original_end) for span in time_map.spans] == [(230.0, 270.0)]
    local = localize_segment(lecture, time_map)
    assert local[EDGE_KEY] == pytest.approx([10.0, 29.32]) and local[LOCAL_WINDOW_KEY] == [0.0, 40.0]
    # No sentence starts on the reviewed first word in this file, and the labels alone would open the clip
    # on the section's first frame: ten seconds earlier, in the middle of the run-on sentence.
    assert sentence_bounds.units_at(sentence_bounds.unit_index_for(render), 10.0, 29.32) is None
    assert sentence_bounds.sentence_bounds(render, 11.0, 28.0, 60.0, window=(0.0, 40.0))[0] == 0.0

    text, played = _play(render, lecture)

    # The reviewed words are found as words: the clip opens on the first sentence that starts after the
    # reviewed opening (the sentence it sits in began long before) and closes on the reviewed last word.
    assert text == " ".join(sentence for _speaker, sentence, _start, _pace in LECTURE[2:5])
    assert played == [pytest.approx((250.9, 259.67), abs=0.002)]


# --- plans saved before the edges moved with the labels ------------------------------------------------

# A part that starts 10 s into the video. One sentence every 5 s: an edge left on the part's timeline is a
# real sentence edge on the source's too, two sentences early.
LAPS_SECONDS = 600.0
LAPS = [("A", f"Lap {k} around the old track took three minutes.", 5.0 * k, 0.4) for k in range(120)]
LAPS_PART = SourceRange(10, 310.0, LAPS_SECONDS)


def _laps(first, last):
    return " ".join(text for _speaker, text, _start, _pace in LAPS[first:last + 1])


def _legacy_plan():
    """A final plan as it was saved before: labels on the source's timeline, edges still on the part's."""
    return [
        # The review changed nothing: the analysis' labels, and the edges the rules resolved (laps 14-17).
        {"start_time": "01:10", "end_time": "01:29", "text": "", "edge_seconds": [60.0, 78.52]},
        # The review moved the opening one sentence earlier and wrote both labels from the edges (laps 13-17).
        {"start_time": "01:05", "end_time": "01:28", "text": "", "edge_seconds": [55.0, 78.52]},
    ]


def test_a_plan_read_back_uses_reviewed_edges_only_when_they_are_known_to_be_on_the_source():
    unmoved, moved = _legacy_plan()
    # No record of a move, and labels that do not prove where the pair is: it is dropped, not guessed.
    assert EDGE_KEY not in restored_segment(unmoved, 10)
    # Both labels are the whole seconds of the pair, 10 s on: it is still on the part's timeline.
    repaired = restored_segment(moved, 10)
    assert repaired[EDGE_KEY] == pytest.approx([65.0, 88.52]) and repaired[EDGE_OFFSET_KEY] == 10.0
    assert moved["edge_seconds"] == [55.0, 78.52]
    # Read back again, nothing moves a second time.
    assert restored_segment(repaired, 10) is repaired
    assert restored_segment(json.loads(json.dumps(repaired)), 10)[EDGE_KEY] == pytest.approx([65.0, 88.52])
    # A record that says anything else than this part's start is not trusted.
    for record in (0, 20, -10, "10", None, float("nan"), True):
        assert EDGE_KEY not in restored_segment({**repaired, EDGE_OFFSET_KEY: record}, 10), record
    assert EDGE_KEY not in restored_segment({**unmoved, "edge_seconds": [float("nan"), 78.52]}, 10)
    assert EDGE_KEY not in restored_segment({**moved, "edge_seconds": "55-78"}, 10)
    # Nothing to check: a part that starts at 0 was never moved, and a segment without edges is left alone.
    assert restored_segment(unmoved, 0) is unmoved
    plain = {"start_time": "01:10", "end_time": "01:29", "source_ranges": [[70.0, 89.0]]}
    assert restored_segment(plain, 10) is plain


def test_shifting_a_segment_records_the_move_and_drops_a_pair_it_cannot_trust():
    shifted = shift_segment({"start_time": "01:00", "end_time": "01:19", "edge_seconds": [60.0, 78.52]}, 10)
    assert (shifted["start_time"], shifted["end_time"]) == ("01:10", "01:29")
    assert shifted[EDGE_KEY] == pytest.approx([70.0, 88.52]) and shifted[EDGE_OFFSET_KEY] == 10
    for bad in ([float("nan"), 78.52], ["60", "78.52"], [78.52, 60.0], [60.0], None, "x", [600.0, 700.0]):
        result = shift_segment({"start_time": "01:00", "end_time": "01:19", "edge_seconds": bad}, 10)
        assert (result["start_time"], result["end_time"]) == ("01:10", "01:29"), bad
        assert EDGE_KEY not in result and EDGE_OFFSET_KEY not in result, bad
        json.dumps(result, allow_nan=False)


@pytest.fixture
def part_pipeline(sections, monkeypatch, tmp_path):
    """``process_video_complete`` for a part of a YouTube video, up to the plan it hands to the renderer."""
    monkeypatch.setattr(video_service, "async_get_youtube_video_info", AsyncMock(return_value={"duration": LAPS_SECONDS}))
    monkeypatch.setattr(video_service, "persist_cache_sidecar", lambda *_: None)
    monkeypatch.setattr(video_service, "cleanup_downloaded_files", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(video_service, "MediaStorage", lambda: SimpleNamespace(save_source_metadata=lambda *_: None))
    monkeypatch.setattr(video_service, "build_clip_signal_summary", lambda *_: None)
    monkeypatch.setattr(VideoService, "prepare_source", AsyncMock(side_effect=lambda path: path))
    monkeypatch.setattr(VideoService, "_get_file_duration", staticmethod(lambda _path: LAPS_PART.length))
    monkeypatch.setattr(VideoService, "_drop_static_segments", staticmethod(lambda _path, segments, **_kwargs: segments))
    monkeypatch.setattr(VideoService, "generate_transcript", AsyncMock(side_effect=AssertionError("transcribed again")))
    monkeypatch.setattr(VideoService, "analyze_transcript", AsyncMock(side_effect=AssertionError("analysed again")))

    def part_audio(dest: Path) -> Path:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"audio")
        save_time_map(dest, LAPS_PART.time_map())
        return dest

    monkeypatch.setattr(video_service, "download_range_audio",
                        lambda _url, _video_id, _part, dest, **_kwargs: part_audio(dest))
    monkeypatch.setattr(video_service, "cut_audio_range", lambda _source, dest, _part, **_kwargs: part_audio(dest))
    saved = {}

    async def run(checkpoint, *, full_file: Path | None = None):
        monkeypatch.setattr(video_service, "cached_full_media", lambda *_: full_file)

        async def save(patch):
            saved.update(copy.deepcopy(patch))

        return await VideoService.process_video_complete(
            URL, "youtube", task_id="task1", max_video_duration=7200, source_range=LAPS_PART,
            checkpoint=copy.deepcopy(checkpoint), checkpoint_callback=save,
        )

    return SimpleNamespace(run=run, saved=saved)


def _part_checkpoint(segments):
    """What a part's run leaves behind: its transcript on the part's own timeline, and the final plan."""
    return {
        "transcript": "[00:00 - 05:00] the laps",
        "transcript_data": _transcript(LAPS, shift=-float(LAPS_PART.start)),
        "analysis": {"summary": "Laps", "key_topics": ["laps"], "most_relevant_segments": copy.deepcopy(segments)},
        "segments": copy.deepcopy(segments),
    }


async def test_a_retry_or_unlock_from_a_plan_saved_before_the_fix_plays_the_picked_sentences(part_pipeline):
    # Read as they are, both stored pairs are sentence edges of the stitched file: 10 s early (laps 12-15, 11-15).
    result = await part_pipeline.run(_part_checkpoint(_legacy_plan()))

    unmoved, moved = result["segments_to_render"]
    assert EDGE_KEY not in unmoved
    assert moved[EDGE_KEY] == pytest.approx([65.0, 88.52]) and moved[EDGE_OFFSET_KEY] == 10.0
    assert (moved["start_time"], moved["end_time"]) == ("01:05", "01:28")
    render = Path(result["video_path"])
    assert load_time_map(render) is not None
    assert _play(render, unmoved)[0] == _laps(14, 17)
    assert _play(render, moved)[0] == _laps(13, 17)
    # The plan is saved as it was rendered, so the next retry reads the same edges and moves nothing again.
    assert part_pipeline.saved["segments"] == result["segments_to_render"]

    again = await part_pipeline.run({**_part_checkpoint(_legacy_plan()), "segments": part_pipeline.saved["segments"]})

    assert again["segments_to_render"] == result["segments_to_render"]
    assert _play(Path(again["video_path"]), again["segments_to_render"][1])[0] == _laps(13, 17)


async def test_a_plan_saved_before_the_fix_plays_the_picked_sentences_from_a_full_file_too(part_pipeline, tmp_path):
    # A cached full download: no sections and no localization, the stored pair goes straight to the render.
    full = tmp_path / "full.mp4"
    full.write_bytes(b"video")

    result = await part_pipeline.run(_part_checkpoint(_legacy_plan()), full_file=full)

    render = Path(result["video_path"])
    assert load_time_map(render) is None and render.samefile(full)
    unmoved, moved = result["segments_to_render"]
    assert EDGE_KEY not in unmoved and moved[EDGE_KEY] == pytest.approx([65.0, 88.52])
    assert _play(render, unmoved) == (_laps(14, 17), [pytest.approx((69.9, 88.87), abs=0.002)])
    assert _play(render, moved) == (_laps(13, 17), [pytest.approx((64.9, 88.87), abs=0.002)])


async def test_a_fresh_part_run_moves_the_edges_once_and_a_retry_from_its_plan_keeps_them(part_pipeline, review, monkeypatch):
    # The candidates of a first run, on the part's timeline (60-79 s there is 70-89 s of the video).
    candidates = [{"start_time": "01:00", "end_time": "01:19", "text": "", "edge_seconds": [60.0, 78.52]}]
    checkpoint = _part_checkpoint([])
    checkpoint.update(segments=None, candidates=candidates)
    checkpoint["analysis"]["most_relevant_segments"] = [{"start_time": "01:00", "end_time": "01:19", "text": ""}]

    first = await part_pipeline.run(checkpoint)

    segment = first["segments_to_render"][0]
    assert (segment["start_time"], segment["end_time"]) == ("01:10", "01:29")
    assert segment[EDGE_KEY] == pytest.approx([70.0, 88.52]) and segment[EDGE_OFFSET_KEY] == 10
    assert _play(Path(first["video_path"]), segment)[0] == _laps(14, 17)

    retry = await part_pipeline.run({**checkpoint, "segments": part_pipeline.saved["segments"]})

    assert retry["segments_to_render"] == first["segments_to_render"]
    assert _play(Path(retry["video_path"]), retry["segments_to_render"][0])[0] == _laps(14, 17)


async def test_the_task_renders_each_clip_on_the_stitched_files_own_timeline(tmp_path):
    from tests.unit.test_task_service import build_clip_result, build_task_service

    # What the pipeline hands the task: a file stitched from two sections, and the plan on the source's timeline.
    render = tmp_path / "render.mp4"
    render.write_bytes(b"video")
    save_time_map(render, build_time_map([(100.0, 150.0), (290.0, 355.3)]))
    segments = [
        {**HARBOUR_PICK, "text": "harbour"},
        {**KITCHEN_PICK, "text": "kitchen", EDGE_KEY: list(KITCHEN_EDGES), EDGE_OFFSET_KEY: 60},
    ]
    service = build_task_service()
    service.config.temp_dir = str(tmp_path)
    service.task_repo.load_source_metadata = AsyncMock(return_value={})
    # An unlocked preview: the first clip was made by the preview, the unlock renders what is left of the plan.
    service.checkpoint_repo.get = AsyncMock(return_value={"completed_positions": [1]})
    rendered = []

    async def create(video_path, segment, index, *_args, **_kwargs):
        rendered.append((Path(video_path), index, segment))
        return build_clip_result()

    service.video_service.create_single_clip = create
    service.video_service.process_video_complete = AsyncMock(return_value={
        "clips": [], "segments_to_render": segments, "segments": segments, "video_path": str(render),
        "summary": "S", "key_topics": [], "transcript": "T", "analysis_json": "{}",
    })

    await service.process_task(task_id="task-1", url=URL, source_type="youtube")

    assert [(path, index) for path, index, _segment in rendered] == [(render, 1)]
    local = rendered[0][2]
    # 05:12-05:32 of the video is 01:12-01:32 of the file; so are the reviewed words and the stretch they are in.
    assert (local["start_time"], local["end_time"]) == ("01:12", "01:32")
    assert local[EDGE_KEY] == pytest.approx([60.0, 105.3])
    assert local[LOCAL_WINDOW_KEY] == pytest.approx([50.0, 115.3])
    assert EDGE_OFFSET_KEY not in local
    # The plan itself stays on the source's timeline.
    assert segments[1][EDGE_KEY] == KITCHEN_EDGES and LOCAL_WINDOW_KEY not in segments[1]


# --- one bad pair never fails a task ---------------------------------------------------------------------


@pytest.mark.parametrize("bad", [
    [float("nan"), float("nan")], [float("inf"), 345.3], ["300.0", "345.3"], [345.3, 300.0], [300.0],
    [300.0, 345.3, 1.0], [None, None], "300-345", 300.0, {"start": 300.0, "end": 345.3}, [True, False],
])
async def test_a_malformed_pair_is_ignored_on_every_step_and_the_labels_are_used(tmp_path, sections, bad):
    audio = _audio(tmp_path / "source", STORY)
    part_segment = {"start_time": "04:12", "end_time": "04:32", EDGE_KEY: bad}

    shifted = shift_segment(part_segment, 60)
    assert (shifted["start_time"], shifted["end_time"]) == ("05:12", "05:32") and EDGE_KEY not in shifted
    kitchen = {**KITCHEN_PICK, EDGE_KEY: bad}
    assert ranges_from_segments([kitchen]) == [(312.0, 332.0)]
    assert restored_segment(kitchen, 60).get(EDGE_KEY) is None
    render = _materialize([dict(HARBOUR_PICK), kitchen, dict(GARDEN_PICK)], audio)
    local = localize_segment(kitchen, load_time_map(render))
    assert EDGE_KEY not in local

    text, played = _play(render, kitchen)

    assert played == KITCHEN_WHOLE_PLAYED
    assert text == KITCHEN_WHOLE_SENTENCES
    # On a full file the pair reaches the render as stored: it resolves the labels there too.
    full = _audio(tmp_path / "full", STORY, name="full")
    resolved = render_ranges.resolve_render_ranges(full, kitchen, None, 60.0)
    assert resolved.text == KITCHEN_TEXT


def test_edges_that_are_not_numbers_name_no_sentence(tmp_path):
    index = sentence_bounds.unit_index_for(_audio(tmp_path, KITCHEN))
    assert sentence_bounds.units_at(index, 300.0, 345.3) == (2, 8)
    for first, last in ((float("nan"), 345.3), (300.0, float("nan")), (float("inf"), float("inf"))):
        assert sentence_bounds.units_at(index, first, last) is None
        assert sentence_bounds._units_for_edge_words(index, first, last) is None


def test_a_stitched_transcript_keeps_only_the_words_of_its_own_stretch_when_asked(tmp_path, sections):
    time_map = build_time_map([(100.0, 150.0), (302.0, 342.0), (500.0, 550.0)])
    render = tmp_path / "render.mp4"
    render.with_suffix(".transcript_cache.json").write_text(
        json.dumps(shift_transcript(_transcript(STORY), time_map)), encoding="utf-8")
    whole = sentence_bounds.unit_index_for(render)
    stretch = sentence_bounds.unit_index_for(render, (50.0, 90.0))
    assert " ".join(word.text for word in stretch.words) == _said_between(KITCHEN, 302.0, 342.0)
    assert len(whole.words) > len(stretch.words)
    assert stretch.language == whole.language == "en"
    # Each reading is cached on its own, and nothing is spoken in a stretch the file does not have.
    assert sentence_bounds.unit_index_for(render, (50.0, 90.0)) is stretch
    assert sentence_bounds.unit_index_for(render) is whole
    assert sentence_bounds.unit_index_for(render, (200.0, 300.0)) is None


def test_the_stretch_of_a_stitched_file_is_the_run_of_pieces_that_follow_each_other():
    time_map = build_time_map([(100.0, 150.0), (150.1, 170.0), (302.0, 342.0), (500.0, 550.0)])
    # Two pieces that meet within the tolerance are one stretch; the next one is another part of the video.
    assert time_map.contiguous_local_range(110.0, 140.0) == pytest.approx((0.0, 69.9))
    assert time_map.contiguous_local_range(145.0, 160.0) == pytest.approx((0.0, 69.9))
    assert time_map.contiguous_local_range(312.0, 332.0) == pytest.approx((69.9, 109.9))
    # Labels that reach past their stretch still name it; labels the file holds nothing of name none.
    assert time_map.contiguous_local_range(330.0, 400.0) == pytest.approx((69.9, 109.9))
    assert time_map.contiguous_local_range(200.0, 250.0) is None
    assert build_time_map([]).contiguous_local_range(0.0, 10.0) is None


# --- many videos -----------------------------------------------------------------------------------------

FILLER = ("alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo lima mike november oscar papa quebec "
          "romeo sierra tango uniform victor whiskey xray yankee zulu market garden river stone window paper").split()
OPENERS = ["And", "But", "So", "Because", "Yeah", "He", "She", "They", "We", "I", "The", "This", "That", "When", "If"]


def _talk(rng, seconds):
    """A made-up talk: sentences of every length (some far too long), pauses, three voices, a few questions."""
    sentences, clock, speaker = [], rng.uniform(0.0, 3.0), "A"
    while clock < seconds - 30:
        count = max(1, int(rng.lognormvariate(2.5, 0.65)))
        pace = rng.choice([0.22, 0.3, 0.4, 0.5])
        if rng.random() < 0.25:
            speaker = rng.choice("ABC")
        tokens = [rng.choice(OPENERS)] + [rng.choice(FILLER) for _ in range(count - 1)]
        tokens[-1] += rng.choice([".", ".", ".", ".", "?", "!"])
        sentences.append((speaker, " ".join(tokens), round(clock, 2), pace))
        clock += count * pace + rng.choice([0.05, 0.1, 0.3, 0.6, 0.9, 1.4, 2.8, 6.0])
    return sentences


async def test_clips_of_many_made_up_videos_stay_in_their_own_section_and_match_the_full_file(tmp_path, sections, review):
    import random

    from src.media.timeline import seconds_to_mmss

    rng = random.Random(706)
    reviewed_clips = same_as_full = 0
    for video in range(24):
        seconds = rng.choice([300, 600, 900])
        audio = _audio(tmp_path / f"video-{video}", _talk(rng, seconds))
        picks = []
        for _ in range(rng.randint(2, 5)):
            start = rng.randint(5, seconds - 100)
            picks.append({"start_time": seconds_to_mmss(start), "end_time": seconds_to_mmss(start + rng.randint(12, 75)), "text": ""})
        # One video in four is not reviewed: its clips are cut from their labels alone.
        segments = await _reviewed(audio, picks) if video % 4 else [dict(pick) for pick in picks]
        needed = merge_ranges(ranges_from_segments(segments), padding=PADDING, duration=float(seconds))
        time_map = build_time_map(needed)
        render = tmp_path / f"video-{video}" / "render.mp4"
        save_time_map(render, time_map)
        youtube_source.copy_transcript_sidecar(audio, render, time_map)
        for segment in segments:
            start, end = youtube_source.parse_clock(segment["start_time"]), youtube_source.parse_clock(segment["end_time"])
            if EDGE_KEY in segment:
                # Whatever the review stores, every reader accepts.
                assert reviewed_edges(segment, start, end) is not None, segment
            local = localize_segment(segment, time_map)
            window = local[LOCAL_WINDOW_KEY]
            stitched = render_ranges.resolve_render_ranges(render, local, None, 60.0)
            # Inside its own stretch of the file, so one unbroken piece of the video and nothing of another.
            assert stitched.keep_ranges, segment
            assert all(window[0] <= a < b <= window[1] for a, b in stitched.keep_ranges), (segment, stitched.keep_ranges)
            played = time_map.to_original_ranges(stitched.keep_ranges)
            assert all(later[0] - earlier[1] < 0.2 and later[0] >= earlier[0] for earlier, later in zip(played, played[1:])), segment
            if EDGE_KEY in local:
                full = render_ranges.resolve_render_ranges(audio, segment, None, 60.0)
                reviewed_clips += 1
                same_as_full += stitched.text == full.text and len(played) == len(full.keep_ranges) and all(
                    abs(a[0] - b[0]) < 0.003 and abs(a[1] - b[1]) < 0.003 for a, b in zip(played, full.keep_ranges))
    # A reviewed clip plays from a stitched file what it plays from the full one. The few that differ sit where
    # a section divides a very long sentence at other words than the whole transcript does.
    assert reviewed_clips > 40
    assert same_as_full >= 0.95 * reviewed_clips, (same_as_full, reviewed_clips)


# --- a correction recorded for the stitched file -----------------------------------------------------------

# Two scenes minutes apart, speech without a break in both: whatever second a time names, a word is next to it.
STATION = [("A", f"Train {NUMBERS[k]} left the old station a few minutes late again.", 26.5 + 4.5 * k, 0.3) for k in range(11)]
CHOIR = [("B", f"Choir {NUMBERS[k]} sang the whole song twice before the long break.", 452.5 + 4 * k, 0.3) for k in range(12)]
STATION_PICK = {"start_time": "00:36", "end_time": "01:06"}
CHOIR_PICK = {"start_time": "07:41", "end_time": "08:11"}


@pytest.fixture
def word_fixes():
    """Corrections live in the process (``transcription.register_word_fixes``): none before, none left behind."""
    from src.media import transcription

    def clear():
        with transcription._WORD_FIX_LOCK:
            transcription._WORD_FIXES.clear()
            transcription._WORD_FIX_ORIGINS.clear()
            transcription._WORD_FIX_GENERATION.clear()

    clear()
    yield transcription
    clear()


async def test_a_word_correction_on_the_stitched_file_does_not_move_a_reviewed_clip_into_the_next_section(
        tmp_path, sections, review, word_fixes):
    audio = _audio(tmp_path / "source", STATION + CHOIR)
    segments = await _reviewed(audio, [STATION_PICK, CHOIR_PICK])
    station = segments[0]
    stored = tuple(station[EDGE_KEY])
    assert stored == pytest.approx((35.5, 65.74))
    render = _materialize(segments, audio, duration=900.0)
    time_map = load_time_map(render)
    assert [(span.original_start, span.original_end) for span in time_map.spans] == [(25.0, 76.0), (450.0, 502.0)]
    local = localize_segment(station, time_map)
    assert local[EDGE_KEY] == pytest.approx([10.5, 40.74]) and local[LOCAL_WINDOW_KEY] == [0.0, 51.0]
    station_text = " ".join(sentence for _speaker, sentence, _start, _pace in STATION[2:9])
    # Read on the file's own clock, the pair as stored (source seconds) names no sentence, and the labels
    # are resolved: the right clip.
    assert sentence_bounds.sentence_bounds(render, 11.0, 41.0, 60.0, edges=stored) == pytest.approx((10.4, 41.09))
    assert _play(render, station) == (station_text, [pytest.approx((35.4, 66.09), abs=0.002)])
    # The second listen at a cut corrects a word of this file. From then on reviewed edges are looked up as
    # words, a third of a second either side of their times, and in a file full of speech two words are
    # there: one 25 s into the station scene, one in the choir's. A clip cut on those opens late, stops the
    # first scene in the middle of a sentence where its section ends, and plays on with the second.
    choir_word = next(word for word in sentence_bounds.unit_index_for(render).words if word.text == "Choir")
    assert word_fixes.register_word_fixes(
        render, {(int(round(choir_word.start * 1000)), int(round(choir_word.end * 1000)), "Choir"): {"start": choir_word.start + 0.05}})
    assert word_fixes.word_fix_generation(render) == 1
    across = sentence_bounds.sentence_bounds(render, 11.0, 41.0, 60.0, edges=stored)
    assert across[0] > 30.0 and across[1] > 51.0

    text, played = _play(render, station)

    # The pair is mapped onto the file with the labels, so the words looked up are the clip's own.
    assert text == station_text
    assert played == [pytest.approx((35.4, 66.09), abs=0.002)]
    # The choir clip of the same file is its own scene too.
    choir_text, choir_played = _play(render, segments[1])
    assert choir_text.startswith("Choir three sang") and "Train" not in choir_text
    assert len(choir_played) == 1 and 450.0 <= choir_played[0][0] < choir_played[0][1] <= 502.0


# --- sentences a section's own edges cut --------------------------------------------------------------------

# A question the clip's end label falls into, and an answer that is still being given 10 s after that label,
# where the clip's section ends. The next section of the file starts with six seconds without a word.
WORKSHOP = [
    ("A", "First you sand the board until it feels like glass.", 100.0, 0.4),
    ("A", "Then you wipe away every bit of dust.", 105.0, 0.4),
    ("A", "Only after that does the oil go on.", 110.0, 0.4),
    ("A", "So how long should the first coat dry before the second one?", 117.0, 0.5),      # ends 122.9
    ("B", "At least a full day and two is better when it's cold.", 123.4, 0.5),             # ends 129.3
    ("A", "Good to know.", 131.5, 0.4),
]
YARD = [("C", f"Plank {NUMBERS[k]} was stacked behind the shed for the winter.", 296.0 + 4 * k, 0.3) for k in range(8)]
WORKSHOP_PICK = {"start_time": "01:40", "end_time": "01:58"}
YARD_PICK = {"start_time": "05:00", "end_time": "05:20"}


def _stitched(tmp_path, sentences, pieces, name="render"):
    """A stitched file's sidecar and timeline for ``pieces`` of the source [(start, end)]."""
    time_map = build_time_map(pieces)
    render = tmp_path / f"{name}.mp4"
    save_time_map(render, time_map)
    render.with_suffix(".transcript_cache.json").write_text(
        json.dumps(shift_transcript(_transcript(sentences), time_map)), encoding="utf-8")
    return render, time_map


def test_a_clip_does_not_close_on_an_answer_its_section_cuts_off(tmp_path, sections):
    audio = _audio(tmp_path / "source", WORKSHOP + YARD)
    # On the whole video the clip takes the short answer in.
    full = render_ranges.resolve_render_ranges(audio, dict(WORKSHOP_PICK), None, 60.0)
    assert full.text.endswith("is better when it's cold.")
    # Not reviewed (the review is off, or the plan is older than it): the section is the labels and 10 s.
    segments = [dict(WORKSHOP_PICK), dict(YARD_PICK)]
    render = _materialize(segments, audio, duration=600.0)
    time_map = load_time_map(render)
    assert [(span.original_start, span.original_end) for span in time_map.spans] == [(90.0, 128.0), (290.0, 330.0)]
    local = localize_segment(segments[0], time_map)
    assert local[LOCAL_WINDOW_KEY] == [0.0, 38.0]
    # In the stitched file the answer stops after nine words and six silent seconds follow: to the rules that
    # is a line someone finished, and it is inside the clip's own section.
    index = sentence_bounds.unit_index_for(render)
    first, last = sentence_bounds.resolve_units(index, 10.0, 28.0, 60.0)
    assert index.unit(last).text == "At least a full day and two is better" and index.unit(last).end < 38.0
    assert sentence_bounds.section_cuts(index, (0.0, 38.0)) == (None, last)

    text, played = _play(render, segments[0])

    assert text == " ".join(sentence for _speaker, sentence, _start, _pace in WORKSHOP[:4])
    assert played == [pytest.approx((99.9, 123.25), abs=0.002)]
    # The yard clip, whose section ends on a finished sentence, is left as the rules cut it.
    assert _play(render, segments[1])[0] == " ".join(sentence for _speaker, sentence, _start, _pace in YARD[1:6])


def test_only_a_sentence_still_being_said_at_a_sections_edge_counts_as_cut(tmp_path, sections):
    render, _time_map = _stitched(tmp_path, WORKSHOP + YARD, [(90.0, 128.0), (290.0, 330.0)])
    index = sentence_bounds.unit_index_for(render)
    answer = next(unit.id for unit in index.units if unit.text.startswith("At least"))
    # The workshop section ends inside the answer; the yard section begins in silence and ends on a full stop.
    assert sentence_bounds.section_cuts(index, (0.0, 38.0)) == (None, answer)
    assert sentence_bounds.section_cuts(index, (38.0, 78.0)) == (None, None)
    # A section that begins inside a sentence: its first words are in lower case.
    begun, _ = _stitched(tmp_path, WORKSHOP, [(101.0, 128.0)], name="begun")
    begun_index = sentence_bounds.unit_index_for(begun)
    assert sentence_bounds.section_cuts(begun_index, (0.0, 27.0))[0] == 1
    assert begun_index.unit(1).text == "the board until it feels like glass."
    # Speech that stopped well before the section's end was not cut by it, full stop or not.
    trailing = [("A", "Nobody ever told me why", 100.0, 0.4), ("A", "We left it there.", 90.0, 0.4)]
    paused, _ = _stitched(tmp_path, trailing, [(85.0, 106.0)], name="paused")
    assert sentence_bounds.section_cuts(sentence_bounds.unit_index_for(paused), (0.0, 21.0)) == (None, None)
    # A transcript without punctuation gives no way to tell, and nothing is named.
    bare = [(speaker, text.rstrip(".?"), start, pace) for speaker, text, start, pace in WORKSHOP]
    plain, _ = _stitched(tmp_path, bare, [(101.0, 128.0)], name="plain")
    assert sentence_bounds.section_cuts(sentence_bounds.unit_index_for(plain), (0.0, 27.0)) == (None, None)
    # A window the file has no words in.
    assert sentence_bounds.section_cuts(index, (200.0, 240.0)) == (None, None)


def test_a_cut_sentence_stays_when_the_clip_would_lose_most_of_its_pick_without_it(tmp_path, sections):
    # One sentence fills the pick and is still being said where the section ends: there is no finished
    # sentence late enough to close on, so the clip keeps its rough end instead of shrinking to a few seconds.
    lecture = [
        ("A", "Welcome back everybody.", 100.0, 0.4),
        ("A", " ".join(["and", *(NUMBERS[k % 12] for k in range(70)), "done."]), 103.0, 0.5),   # 103.0 - 138.9
    ]
    render, time_map = _stitched(tmp_path, lecture, [(92.0, 130.0)])
    pick = {"start_time": "01:42", "end_time": "02:00"}
    local = localize_segment(pick, time_map)
    assert local[LOCAL_WINDOW_KEY] == [0.0, 38.0]

    resolved = render_ranges.resolve_render_ranges(render, local, None, 60.0)

    played = time_map.to_original_ranges(resolved.keep_ranges)
    assert played[-1][1] > 102.0 + 0.6 * 18.0
    assert all(0.0 <= start < end <= 38.0 for start, end in resolved.keep_ranges)


# One sentence still being said when the section begins, two whole ones, one still being said when it ends.
# [(speaker, sentence, start, seconds per word)] on the source's clock; the section is 03:20-03:42.
BRIDGE_HEAD = " ".join(["Everyone", *NUMBERS, *NUMBERS[:11], "ended."])          # 196.0 - 208.4
BRIDGE_TAIL = " ".join(["Years", *NUMBERS, *NUMBERS[:6], "done."])               # 215.0 - 224.9
BRIDGE = [
    ("A", BRIDGE_HEAD, 196.0, 0.5),
    ("A", "Then the ferry finally came back.", 209.0, 0.4),                       # ends 211.32
    ("A", "Nobody missed the bridge after that.", 212.0, 0.4),                    # ends 214.32
    ("A", BRIDGE_TAIL, 215.0, 0.5),
]


def test_both_cut_edges_together_must_leave_most_of_the_pick(tmp_path, sections):
    render, _time_map = _stitched(tmp_path, BRIDGE, [(200.0, 222.0)])
    index = sentence_bounds.unit_index_for(render)
    assert [unit.text.split()[0] for unit in index.units] == ["eight", "Then", "Nobody", "Years"]
    assert sentence_bounds.section_cuts(index, (0.0, 22.0)) == (1, 4)
    # The pick 00:01-00:21 of this file: 7 s of it are the cut opening sentence, 6 s the cut closing one.
    # Taken one at a time each edge leaves 60 %; together they would leave the 5.3 s in between.
    assert sentence_bounds._clear_of_section_cuts(index, (1, 4), (0.0, 22.0), 1.0, 21.0) == (1, 3)
    # With room for both (a pick that is mostly the two whole sentences), both edges move.
    assert sentence_bounds._clear_of_section_cuts(index, (1, 4), (0.0, 22.0), 8.0, 16.0) == (2, 3)
    # Only the opening fits: the cut closing sentence is half of this pick.
    assert sentence_bounds._clear_of_section_cuts(index, (1, 4), (0.0, 22.0), 9.0, 22.0) == (2, 4)
    # A half sentence that is no part of the pick goes without counting against it: the pick ends at 00:14.
    assert sentence_bounds._clear_of_section_cuts(index, (1, 4), (0.0, 22.0), 0.0, 14.0) == (1, 3)
    # An end that is the source's own is no cut, whatever is said there; the same for a beginning.
    assert sentence_bounds._clear_of_section_cuts(index, (1, 4), (0.0, 22.0), 8.0, 16.0, (True, False)) == (2, 4)
    assert sentence_bounds._clear_of_section_cuts(index, (1, 4), (0.0, 22.0), 8.0, 16.0, (False, True)) == (1, 3)
    assert sentence_bounds._clear_of_section_cuts(index, (1, 4), (0.0, 22.0), 8.0, 16.0, (False, False)) == (1, 4)

    # Through the render's own call, for the first pick: the clip closes on the last whole sentence and
    # still opens where its section begins.
    cut_in, cut_out = sentence_bounds.sentence_bounds(render, 1.0, 21.0, 60.0, window=(0.0, 22.0))
    assert cut_in == 0.0 and cut_out == pytest.approx(14.67, abs=0.002)
    # A reviewed clip is cut on its reviewed words, wherever its section's edges fall.
    reviewed = sentence_bounds.sentence_bounds(render, 1.0, 21.0, 60.0, edges=(0.0, 21.9), window=(0.0, 22.0))
    assert reviewed == (0.0, 22.0)


def test_a_section_that_begins_with_the_source_or_ends_with_it_cuts_no_sentence_there(tmp_path, sections):
    # A video that opens in the middle of a line, as a transcript writes it: in lower case.
    opening = [
        ("A", "and that is how the whole thing started for us back then.", 0.4, 0.4),     # ends 5.12
        ("A", "We had one camera and no plan.", 6.0, 0.4),
        ("A", "It took a year to finish.", 9.0, 0.4),
        ("A", "Nobody believed it would work.", 12.0, 0.4),
        ("A", "Then the first video went out.", 15.0, 0.4),
        ("A", "Everything changed that week.", 18.0, 0.4),
    ]
    audio = _audio(tmp_path / "opening", opening)
    pick = {"start_time": "00:00", "end_time": "00:16"}
    render = _materialize([pick], audio, duration=600.0)
    time_map = load_time_map(render)
    assert time_map.source_duration == 600.0
    local = localize_segment(pick, time_map)
    assert local[LOCAL_WINDOW_KEY] == [0.0, 26.0] and local[LOCAL_WINDOW_CUTS_KEY] == [False, True]
    assert _play(render, pick)[0].startswith("and that is how the whole thing started")
    # The same words where a section begins in the middle of a video: the clip opens on the next sentence.
    later_pick = {"start_time": "01:40", "end_time": "01:56"}
    cut, cut_map = _stitched(tmp_path, [(s, t, at + 100.0, pace) for s, t, at, pace in opening], [(100.0, 126.0)], name="cut")
    assert localize_segment(later_pick, cut_map)[LOCAL_WINDOW_CUTS_KEY] == [True, True]
    assert _play(cut, later_pick)[0].startswith("We had one camera")

    # A video whose last line has no full stop, said until the video ends. The workshop section reaches the
    # end of the video: the answer is the end of what was said, and the clip takes it.
    ending = [*WORKSHOP[:4], ("B", "At least a full day and two is better", 123.4, 0.5)]            # ends 127.8
    audio = _audio(tmp_path / "ending", ending)
    render = _materialize([dict(WORKSHOP_PICK)], audio, duration=128.0)
    time_map = load_time_map(render)
    assert [(span.original_start, span.original_end) for span in time_map.spans] == [(90.0, 128.0)]
    assert time_map.source_duration == 128.0
    local = localize_segment(WORKSHOP_PICK, time_map)
    assert local[LOCAL_WINDOW_CUTS_KEY] == [True, False]
    assert _play(render, dict(WORKSHOP_PICK))[0].endswith("At least a full day and two is better")
    # The same file without the video's length on record (written before it was, or a live stream): its end
    # counts as a cut, and the clip closes on the question.
    save_time_map(render, build_time_map([(90.0, 128.0)]))
    sentence_bounds._INDEX_CACHE.clear()
    assert localize_segment(WORKSHOP_PICK, load_time_map(render))[LOCAL_WINDOW_CUTS_KEY] == [True, True]
    assert _play(render, dict(WORKSHOP_PICK))[0].endswith("before the second one?")


def test_the_timeline_records_the_sources_length_and_old_or_broken_records_mean_unknown(tmp_path):
    from dataclasses import replace

    media = tmp_path / "render.mp4"
    plain = build_time_map([(100.0, 150.0), (302.0, 342.0)])
    assert plain.source_duration is None and plain.stretch_cuts(110.0, 140.0) == (True, True)
    save_time_map(media, plain)
    assert "source_duration" not in json.loads(youtube_source.timeline_path(media).read_text())
    assert load_time_map(media) == plain
    known = replace(build_time_map([(0.0, 50.0), (302.0, 342.0)]), source_duration=342.0)
    save_time_map(media, known)
    loaded = load_time_map(media)
    assert loaded == known and loaded.source_duration == 342.0
    # The first stretch begins with the source, the last one ends with it; the join between them is a cut.
    assert loaded.stretch_cuts(10.0, 40.0) == (False, True)
    assert loaded.stretch_cuts(312.0, 332.0) == (True, False)
    assert loaded.stretch_cuts(100.0, 200.0) == (True, True)       # nothing of it in the file
    # A section that stops a second short of the end is cut; one within a few frames of it is not.
    assert replace(known, source_duration=343.0).stretch_cuts(312.0, 332.0) == (True, True)
    assert replace(known, source_duration=342.1).stretch_cuts(312.0, 332.0) == (True, False)
    for bad in ("342", None, True, float("nan"), float("inf"), -5.0, 0, [342.0]):
        payload = json.loads(youtube_source.timeline_path(media).read_text())
        payload["source_duration"] = bad
        youtube_source.timeline_path(media).write_text(json.dumps(payload))
        again = load_time_map(media)
        assert again is not None and again.spans == known.spans and again.source_duration is None, bad
    # What a localized segment carries is read as two cuts unless it is two real booleans.
    assert local_window_cuts({LOCAL_WINDOW_CUTS_KEY: [False, True]}) == (False, True)
    for bad in (None, [], [False], [0, 1], ["false", "true"], [False, True, True], "ft", {}):
        assert local_window_cuts({LOCAL_WINDOW_CUTS_KEY: bad}) == (True, True), bad
    assert local_window_cuts({}) == (True, True) and local_window_cuts(None) == (True, True)

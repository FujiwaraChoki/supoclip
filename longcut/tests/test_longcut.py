from pathlib import Path

import pytest

from longcut import cli, metadata, render, subtitles
from longcut.plan import Cut, Window, from_model, problems, repair
from longcut.timeline import segments_for, to_output, total_duration
from longcut.units import Unit, Word, build_units, format_units, words_from_transcript


def sentences(count: int, seconds: float = 10.0) -> list[Unit]:
    """Synthetic units, each `seconds` long with a 0.5 s gap."""
    units = []
    for index in range(count):
        start = index * (seconds + 0.5)
        units.append(Unit(id=index + 1, start=start, end=start + seconds, text=f"Sentence {index + 1}.",
                          first_word=index, last_word=index))
    return units


def cut(ranges, chapters=None, thumb=None) -> Cut:
    return Cut(title="A title", description="What you get.", ranges=list(ranges),
               chapters=chapters or [(ranges[0][0], "Start")], thumbnail_unit=thumb or ranges[0][0], reason="ok")


# --- units


def test_words_from_transcript_converts_milliseconds_and_skips_blanks():
    words = words_from_transcript({"words": [{"text": "hi", "start": 1000, "end": 1500}, {"text": " ", "start": 0, "end": 1}]})
    assert words == [Word("hi", 1.0, 1.5)]


def test_build_units_breaks_on_sentence_end_and_long_pause():
    words = [Word("Hello", 0, 0.4), Word("there.", 0.5, 0.9), Word("one", 1.0, 1.2), Word("two", 1.3, 1.5),
             Word("three", 1.6, 1.8), Word("after", 4.0, 4.3), Word("pause", 4.4, 4.8)]
    units = build_units(words)
    assert [u.text for u in units] == ["Hello there.", "one two three", "after pause"]
    assert units[1].start == 1.0 and units[1].end == 1.8
    assert format_units(units).splitlines()[0] == "[1] 00:00 Hello there."


def test_build_units_caps_run_on_sentences_at_a_clause_mark():
    words = [Word(f"w{i}," if i == 20 else f"w{i}", i * 1.0, i * 1.0 + 0.8) for i in range(60)]
    units = build_units(words, max_seconds=30)
    assert units[0].text.endswith("w20,")
    assert all(u.end - u.start <= 31 for u in units)


# --- plan repair


def test_repair_grows_a_short_continuous_cut_to_the_minimum():
    units = sentences(100)  # 10.5 s per unit
    window = Window(300, 600, "continuous")
    [fixed] = repair([cut([(10, 15)])], units, window)
    assert 300 - 2 <= fixed.seconds(units) <= 600
    assert fixed.ranges[0][0] == 10


def test_repair_shrinks_a_long_cut_from_the_end():
    units = sentences(100)
    window = Window(120, 300, "continuous")
    [fixed] = repair([cut([(1, 80)])], units, window)
    assert fixed.seconds(units) <= 302
    assert fixed.ranges[0][0] == 1


def test_repair_joins_ranges_in_continuous_mode_and_resolves_overlap():
    units = sentences(100)
    window = Window(100, 400, "continuous")
    first, second = repair([cut([(1, 10), (12, 20)]), cut([(15, 40)])], units, window)
    assert first.ranges == [(1, 20)]
    assert second.ranges[0][0] > 20
    assert not (first.unit_ids() & second.unit_ids())
    assert problems([first, second], units, window, 2) == []


def test_repair_keeps_stitched_ranges_and_drops_too_short_ones():
    units = sentences(100)
    window = Window(60, 400, "stitched")
    [fixed] = repair([cut([(1, 5), (8, 8), (20, 30)])], units, window)
    assert fixed.ranges == [(1, 5), (20, 30)]


def test_repair_moves_first_chapter_and_bad_thumbnail_inside():
    units = sentences(100)
    [fixed] = repair([cut([(10, 40)], chapters=[(15, "Part A"), (90, "Outside"), (25, "Part B")], thumb=99)],
                     units, Window(60, 600, "continuous"))
    assert fixed.chapters == [(10, "Part A"), (25, "Part B")]
    assert fixed.thumbnail_unit in fixed.unit_ids()


def test_problems_report_count_shortfall():
    units = sentences(20)
    assert problems([], units, Window(60, 120, "continuous"), 2)[0].startswith("Only 0")


# --- timeline, chapters, subtitles


def test_segments_pad_without_reaching_neighbours_and_map_time():
    units = sentences(10)
    segments = segments_for([(2, 3), (6, 6)], units, source_duration=200)
    assert segments[0].start >= units[0].end and segments[0].end <= units[3].start
    assert segments[1].offset == pytest.approx(segments[0].duration, abs=1e-3)
    assert to_output(segments, units[5].start) == pytest.approx(segments[1].offset + units[5].start - segments[1].start)
    assert to_output(segments, units[4].start) is None
    assert total_duration(segments) == pytest.approx(sum(s.duration for s in segments))


def test_chapters_start_at_zero_and_need_three_for_youtube():
    units = sentences(100, seconds=5.0)  # 5.5 s apart: unit 41 starts too soon after unit 40
    c = cut([(1, 60)], chapters=[(1, "Intro"), (20, "Middle"), (40, "End"), (41, "Too close")])
    segments = segments_for(c.ranges, units, 2000)
    placed = metadata.chapter_times(c, units, segments, total_duration(segments))
    assert [t for _, t in placed] == ["Intro", "Middle", "End"]
    assert placed[0][0] == 0.0
    assert metadata.youtube_chapters(placed).startswith("00:00 Intro")
    assert metadata.youtube_chapters(placed[:2]) is None


def test_cues_shift_to_output_time_and_wrap_to_two_lines():
    words = [Word(f"word{i}", 100 + i * 0.4, 100 + i * 0.4 + 0.3) for i in range(30)]
    segments = segments_for([(1, 1)], [Unit(1, 100, 112, "x", 0, 29)], 500)
    cues = subtitles.build_cues(words, segments)
    assert cues[0].start == pytest.approx(0.25, abs=0.01)
    assert all(len(cue.lines) <= 2 and all(len(line) <= 42 for line in cue.lines) for cue in cues)
    assert all(a.end <= b.start for a, b in zip(cues, cues[1:]))
    srt = subtitles.to_srt(cues)
    assert srt.startswith("1\n00:00:00,250 --> ")
    ass = subtitles.to_ass(cues, 1920, 1080)
    assert "PlayResX: 1920" in ass and ass.count("Dialogue:") == len(cues)


# --- render command


def test_output_size_never_upscales_and_stays_even():
    assert render.output_size(1920, 1080, 1080) == (1920, 1080)
    assert render.output_size(1280, 720, 1080) == (1280, 720)
    assert render.output_size(1080, 1920, 1080) == (1920, 1080)  # vertical source, filled to 16:9
    assert render.output_size(1080, 1920, 1080, "crop") == (1076, 606)  # cropping can't go taller
    assert render.output_size(640, 360, 1080) == (640, 360)


def test_stitched_command_has_one_input_per_range_and_unique_blur_labels():
    units = sentences(20)
    segments = segments_for([(1, 3), (8, 10)], units, 300)
    command = render.build_command(Path("in.mp4"), segments, Path("out.mp4"), source_size=(1080, 1920),
                                   size=(1920, 1080), fit="blur", has_audio=True)
    assert command.count("-i") == 2
    graph = command[command.index("-filter_complex") + 1]
    assert "[bgsrc0]" in graph and "[bgsrc1]" in graph
    assert "concat=n=2:v=1:a=1[vj][aj]" in graph


def test_single_range_without_audio_maps_video_only():
    units = sentences(20)
    command = render.build_command(Path("in.mp4"), segments_for([(1, 3)], units, 300), Path("out.mp4"),
                                   source_size=(1920, 1080), size=(1920, 1080), fit="blur", has_audio=False)
    assert "-c:a" not in command and command[command.index("-map") + 1] == "[v0]"


# --- CLI


def test_cli_rejects_max_over_twenty_minutes_and_min_over_max():
    with pytest.raises(SystemExit):
        cli.parse_args(["x.mp4", "--max", "21"])
    with pytest.raises(SystemExit):
        cli.parse_args(["x.mp4", "--min", "10", "--max", "8"])
    args = cli.parse_args(["x.mp4", "--min", "8", "--max", "20", "--mode", "stitched", "--subtitles"])
    assert (args.min_minutes, args.max_minutes, args.mode, args.subtitles) == (8, 20, "stitched", True)


def test_auto_count_scales_with_length():
    assert cli.auto_count(600, 300, 900) == 1
    assert cli.auto_count(3 * 3600, 300, 900) == 5
    assert cli.auto_count(3600, 300, 900) == 2


# --- evaluation


def test_from_model_clamps_scores_and_sums_total():
    from longcut.plan import PlanOut

    output = PlanOut.model_validate({"source_credit": "", "cuts": [{
        "title": "T", "description": "D", "ranges": [{"first_unit": 1, "last_unit": 5}],
        "chapters": [{"unit": 1, "title": "Start"}], "thumbnail_unit": 2, "reason": "r",
        "hashtags": [" Flow Podcast ", ""], "intro": "  Uma   abertura. ", "score": {"hook": 30, "retention": -4, "value": 18, "standalone": 20, "verdict": "  Strong   story. "},
    }]})
    (parsed,) = from_model(output)
    assert parsed.scores == {"hook": 25, "retention": 0, "value": 18, "standalone": 20}
    assert parsed.total_score == 63 and parsed.verdict == "Strong story."


def test_summary_carries_the_score_or_none():
    units = sentences(10)
    scored = cut([(1, 5)])
    scored.scores, scored.verdict = {"hook": 20, "retention": 15, "value": 22, "standalone": 18}, "Good."
    segs = segments_for(scored.ranges, units, units[-1].end)
    info = metadata.summary(1, scored, units, segs, total_duration(segs), {})
    assert info["score"] == {"total": 75, "hook": 20, "retention": 15, "value": 22, "standalone": 18, "verdict": "Good."}
    assert metadata.summary(1, cut([(1, 5)]), units, segs, 1.0, {})["score"] is None


def test_prompt_asks_for_the_evaluation():
    from longcut.planner import system_prompt

    prompt = system_prompt(Window(300, 900, "continuous"), 3, None)
    for part in ("hook", "retention", "value", "standalone", "verdict"):
        assert part in prompt


def test_summary_credits_the_original_video_in_the_description():
    units = sentences(10)
    segs = segments_for([(3, 6)], units, units[-1].end)
    info = metadata.summary(1, cut([(3, 6)]), units, segs, total_duration(segs), {},
                            source_link="https://youtu.be/Gd6aSyT2NqE", channel="Flow Podcast")
    start = int(segs[0].start)
    assert info["source_link"] == f"https://www.youtube.com/watch?v=Gd6aSyT2NqE&t={start}s"
    assert "🎥 Vídeo original: https://youtu.be/Gd6aSyT2NqE\nCanal: Flow Podcast" in info["description"]
    assert "Trecho selecionado a partir do vídeo original." in info["description"]
    with_cc = metadata.summary(1, cut([(1, 2), (5, 6)]), units, segs, total_duration(segs), {},
                               source_link="https://youtu.be/Gd6aSyT2NqE", license="Creative Commons Atribuição (CC BY)")
    assert "Licença: Creative Commons Atribuição (CC BY)" in with_cc["description"]
    assert "reorganizados por tema" in with_cc["description"] and "Todos os direitos" not in with_cc["description"]
    assert metadata.summary(1, cut([(3, 6)]), units, segs, 1.0, {})["source_link"] is None

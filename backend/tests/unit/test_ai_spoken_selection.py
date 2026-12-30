"""Highlights from a source that is only partly speech.

A transcript of gameplay, a vlog or event footage has passages where people
talk and stretches where a few words are spread over long silences. The model
reads the words only, so a clip cut from scattered lines is mostly picture it
never saw. These tests cover what the analysis does about that.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src import ai
from src.spoken_passages import build_speech_map

TALK = "This sentence about the garden project runs at an ordinary speaking pace today."


def _label(seconds: int) -> str:
    minutes, secs = divmod(seconds, 60)
    return f"{minutes:02d}:{secs:02d}"


def _talk(start: int, end: int, step: int = 5) -> list[str]:
    return [f"[{_label(at)} - {_label(at + step)}] Speaker A: {TALK}" for at in range(start, end, step)]


def _scattered(start: int, end: int, every: int = 10) -> list[str]:
    return [f"[{_label(at)} - {_label(at + 2)}] Speaker B: Whoa, look there!" for at in range(start, end, every)]


def _partly_spoken(minutes_of_talk_each_side: int = 2) -> str:
    """Talk, then three minutes of scattered lines, then talk again."""
    talk = minutes_of_talk_each_side * 60
    return "\n".join(_talk(0, talk) + _scattered(talk + 8, talk + 170) + _talk(talk + 180, 2 * talk + 180))


def _pick(start: str, end: str, total: int = 60, title: str = "A grounded title") -> ai.CompactTranscriptSegment:
    quarter = total // 4
    return ai.CompactTranscriptSegment(
        start_time=start,
        end_time=end,
        hook_title=title,
        virality=ai.CompactViralityAnalysis(
            hook_score=quarter, engagement_score=quarter, value_score=quarter,
            shareability_score=total - 3 * quarter, total_score=total,
        ),
    )


def _analysis(*picks: ai.CompactTranscriptSegment) -> SimpleNamespace:
    return SimpleNamespace(output=ai.CompactTranscriptAnalysis(
        most_relevant_segments=list(picks), summary="Summary.", key_topics=["topic"],
    ))


def _ranking(prompt: str, order: list[str], fragments: tuple[str, ...] = ()) -> SimpleNamespace:
    """Rank the candidates of a rerank prompt by their start labels, best first."""
    starts = [line.split("time: ")[1].split(" - ")[0] for line in prompt.splitlines() if line.startswith("time: ")]
    ranked = [start for start in order if start in starts] + [start for start in starts if start not in order]
    return SimpleNamespace(output=ai.CandidateRanking(ranking=[
        ai.RankedCandidate(candidate_id=starts.index(start), score=90 - 5 * place, stands_alone=start not in fragments)
        for place, start in enumerate(ranked)
    ]))


def _install(monkeypatch, analyses, rerank=None):
    """Answer each analysis call in turn; record every prompt."""
    prompts: list[str] = []
    answers = list(analyses)

    async def run(prompt: str):
        prompts.append(prompt)
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    rerank_prompts: list[str] = []

    async def run_rerank(prompt: str):
        rerank_prompts.append(prompt)
        return rerank(prompt)

    monkeypatch.setattr(ai, "get_transcript_agent", lambda clip_length="auto": SimpleNamespace(run=AsyncMock(side_effect=run)))
    if rerank is None:
        monkeypatch.setattr(ai, "get_rerank_agent", lambda: (_ for _ in ()).throw(AssertionError("no comparison expected")))
    else:
        monkeypatch.setattr(ai, "get_rerank_agent", lambda: SimpleNamespace(run=AsyncMock(side_effect=run_rerank)))
    monkeypatch.setattr(ai, "get_config", lambda: SimpleNamespace(max_clips=10, llm="test:model"))
    return prompts, rerank_prompts


def _transcript_part(prompt: str) -> str:
    return prompt.split("Transcript:\n", 1)[1]


async def test_ordinary_spoken_source_is_analysed_exactly_as_before(monkeypatch):
    transcript = "\n".join(_talk(0, 420))
    prompts, _ = _install(monkeypatch, [_analysis(_pick("00:30", "01:00", 70), _pick("03:00", "03:30", 80))])

    result = await ai.get_most_relevant_parts_by_transcript(transcript, clip_signals="- [00:30 - 00:35] score=2.0: hint")

    # One call, the unchanged prompt, no comparison, the model's own order.
    assert prompts == [ai.build_transcript_analysis_prompt(
        transcript, clip_signals="- [00:30 - 00:35] score=2.0: hint", standard=True)]
    assert "Where the speech is" not in prompts[0]
    assert [segment.start_time for segment in result.most_relevant_segments] == ["03:00", "00:30"]
    assert [segment.virality.total_score for segment in result.most_relevant_segments] == [80, 70]


async def test_partly_spoken_source_tells_the_model_where_the_speech_is(monkeypatch):
    signals = "\n".join([
        "Deterministic clip-worthiness signals to consider before ranking:",
        "- [00:30 - 00:35] score=3.0: question/hook; inside the first passage",
        "- [02:48 - 02:50] score=7.0: short punchy line; a scattered line",
        "- [05:10 - 05:15] score=2.0: question/hook; inside the second passage",
    ])
    picks = [_pick(_label(start), _label(start + 30), 80 - index) for index, start in enumerate((0, 40, 80, 300, 340))]
    prompts, _ = _install(monkeypatch, [_analysis(*picks)], rerank=lambda prompt: _ranking(prompt, []))

    await ai.get_most_relevant_parts_by_transcript(_partly_spoken(), clip_signals=signals)

    assert len(prompts) == 1  # five clips carried by speech fill the budget: no second look
    assert "People talk continuously only in these passages: [00:00 - 02:00], [05:00 - 07:00]." in prompts[0]
    assert "carried by what is said" in prompts[0]
    # A signal on a scattered line would invite a clip built around a fragment.
    assert "inside the first passage" in prompts[0] and "inside the second passage" in prompts[0]
    assert "a scattered line" not in prompts[0]


async def test_scattered_first_pass_is_replaced_by_clips_from_sustained_speech(monkeypatch):
    first_pass = _analysis(
        _pick("02:08", "02:40", 85, "Scattered lines one"),
        _pick("03:08", "03:40", 80, "Scattered lines two"),
        _pick("00:10", "00:40", 60, "Talk in the first passage"),
    )
    second_look = _analysis(
        _pick("05:00", "05:30", 70, "Talk in the second passage"),
        _pick("06:00", "06:30", 65, "More talk in the second passage"),
        _pick("01:00", "01:30", 62, "More talk in the first passage"),
    )
    prompts, rerank_prompts = _install(
        monkeypatch, [first_pass, second_look],
        rerank=lambda prompt: _ranking(prompt, ["02:08", "05:00", "00:10", "06:00", "01:00", "03:08"]),
    )

    result = await ai.get_most_relevant_parts_by_transcript(_partly_spoken())

    # The second look reads only sustained speech that no carried clip uses yet.
    assert len(prompts) == 2
    offered = _transcript_part(prompts[1])
    assert "Whoa, look there!" not in offered
    assert "[00:10 - 00:15]" not in offered and "[00:40 - 00:45]" in offered
    assert "[02:00" not in offered and "[05:00 - 05:05]" in offered
    assert "\n\n" in offered  # a blank line where something is left out
    assert "Choose 1-4 segments total." in prompts[1]
    assert "holds only the passages of the video where people talk continuously" in prompts[1]
    # Every candidate is compared in one call, with the scattered ones marked.
    assert len(rerank_prompts) == 1
    assert rerank_prompts[0].count("candidate_id:") == 6
    assert rerank_prompts[0].count("speech: sparse (about 25% of this clip is spoken)") == 2
    # Four clips that speech carries replace the two that it does not, even the one ranked first.
    starts = [segment.start_time for segment in result.most_relevant_segments]
    assert starts == ["05:00", "00:10", "06:00", "01:00"]
    scores = [segment.virality.total_score for segment in result.most_relevant_segments]
    assert scores == sorted(scores, reverse=True)


async def test_scattered_clips_stay_when_nothing_better_exists(monkeypatch):
    first_pass = _analysis(_pick("02:08", "02:40", 85), _pick("00:10", "00:40", 60))
    prompts, _ = _install(
        monkeypatch, [first_pass, _analysis()], rerank=lambda prompt: _ranking(prompt, ["02:08", "00:10"]),
    )

    result = await ai.get_most_relevant_parts_by_transcript(_partly_spoken())

    assert len(prompts) == 2
    # Still two clips, the one speech carries first, and scores follow the order.
    assert [segment.start_time for segment in result.most_relevant_segments] == ["00:10", "02:08"]
    scores = [segment.virality.total_score for segment in result.most_relevant_segments]
    assert scores == sorted(scores, reverse=True)


async def test_failed_second_look_keeps_the_first_pass(monkeypatch):
    first_pass = _analysis(_pick("02:08", "02:40", 85), _pick("00:10", "00:40", 60))
    prompts, _ = _install(
        monkeypatch, [first_pass, ValueError("schema failure")],
        rerank=lambda prompt: _ranking(prompt, ["00:10", "02:08"]),
    )

    result = await ai.get_most_relevant_parts_by_transcript(_partly_spoken())

    assert len(prompts) == 2
    assert [segment.start_time for segment in result.most_relevant_segments] == ["00:10", "02:08"]


async def test_fragments_the_comparison_rejects_give_way_to_standalone_clips(monkeypatch):
    # Both first-pass clips sit in sustained speech, but one is a run of disconnected lines.
    first_pass = _analysis(_pick("00:10", "00:40", 80, "Disconnected lines"), _pick("01:00", "01:30", 70))
    second_look = _analysis(_pick("05:00", "05:30", 60), _pick("06:00", "06:30", 55))
    _install(
        monkeypatch, [first_pass, second_look],
        rerank=lambda prompt: _ranking(prompt, ["01:00", "05:00", "06:00", "00:10"], fragments=("00:10",)),
    )

    result = await ai.get_most_relevant_parts_by_transcript(_partly_spoken())

    assert [segment.start_time for segment in result.most_relevant_segments] == ["01:00", "05:00", "06:00"]


async def test_a_first_pass_with_no_usable_clip_still_gets_the_second_look(monkeypatch):
    prompts, _ = _install(
        monkeypatch, [_analysis(), _analysis(_pick("05:00", "05:30", 70), _pick("00:10", "00:40", 60))],
        rerank=lambda prompt: _ranking(prompt, ["05:00", "00:10"]),
    )

    result = await ai.get_most_relevant_parts_by_transcript(_partly_spoken())

    assert "Choose 1-5 segments total." in prompts[1]
    assert [segment.start_time for segment in result.most_relevant_segments] == ["05:00", "00:10"]


async def test_word_timings_decide_where_the_speech_is(monkeypatch):
    # The line labels say people talk throughout; the word timings show a silent middle.
    transcript = "\n".join(_talk(0, 420))
    words = []
    for second in list(range(0, 120)) + list(range(128, 290, 10)) + list(range(300, 420)):
        words += [{"start": second * 1000 + offset, "end": second * 1000 + offset + 300} for offset in (0, 500)]
    first_pass = _analysis(_pick("02:10", "02:40", 85), _pick("00:10", "00:40", 60))
    second_look = _analysis(_pick("05:00", "05:30", 70))
    prompts, _ = _install(
        monkeypatch, [first_pass, second_look], rerank=lambda prompt: _ranking(prompt, ["02:10", "05:00", "00:10"]),
    )

    result = await ai.get_most_relevant_parts_by_transcript(transcript, spoken_words=words)

    assert "People talk continuously only in these passages: [00:00 - 01:59], [05:00 - 06:59]." in prompts[0]
    assert [segment.start_time for segment in result.most_relevant_segments] == ["05:00", "00:10"]


async def test_long_partly_spoken_source_puts_clips_carried_by_speech_first(monkeypatch):
    # 20 minutes: two windows, compared in the rerank as before; no second look.
    transcript = _partly_spoken(minutes_of_talk_each_side=9)
    first = _analysis(_pick("09:08", "09:40", 90, "Scattered lines"), _pick("01:00", "01:30", 70))
    second = _analysis(_pick("13:00", "13:30", 75), _pick("16:00", "16:30", 65))
    prompts, rerank_prompts = _install(
        monkeypatch, [first, second], rerank=lambda prompt: _ranking(prompt, ["09:08", "13:00", "01:00", "16:00"]),
    )

    result = await ai.get_most_relevant_parts_by_transcript(transcript)

    assert len(prompts) == 2 and all("one window" in prompt for prompt in prompts)
    # Each window is told about its own passages only.
    assert "these passages: [00:00 - 09:00]." in prompts[0]
    assert "these passages: [12:00 - 21:00]." in prompts[1]
    assert len(rerank_prompts) == 1
    starts = [segment.start_time for segment in result.most_relevant_segments]
    assert starts == ["13:00", "01:00", "16:00", "09:08"]
    scores = [segment.virality.total_score for segment in result.most_relevant_segments]
    assert scores == sorted(scores, reverse=True)


async def test_an_already_short_source_is_left_alone(monkeypatch):
    transcript = "\n".join(_talk(0, 10) + _scattered(18, 50))
    prompts, _ = _install(monkeypatch, [_analysis(_pick("00:00", "00:50", 60))])

    await ai.get_most_relevant_parts_by_transcript(transcript, source_duration=52)

    assert len(prompts) == 1 and "Where the speech is" not in prompts[0]


def test_ranking_puts_candidates_that_do_not_stand_alone_last():
    candidates = [ai.TranscriptSegment(start_time=f"0{index}:00", end_time=f"0{index}:30", text="Some words here.") for index in range(3)]
    ranking = ai.CandidateRanking(ranking=[
        ai.RankedCandidate(candidate_id=1, score=90, stands_alone=False),
        ai.RankedCandidate(candidate_id=0, score=80),
        ai.RankedCandidate(candidate_id=2, score=60),
    ])
    fragments: list[ai.TranscriptSegment] = []

    ranked = ai.apply_candidate_ranking(candidates, ranking, fragments)

    assert [segment.start_time for segment in ranked] == ["00:00", "02:00", "01:00"]
    assert [segment.virality.total_score for segment in ranked] == [80, 60, 60]
    assert fragments == [candidates[1]]


def test_a_ranking_without_the_verdict_keeps_its_order():
    candidates = [ai.TranscriptSegment(start_time=f"0{index}:00", end_time=f"0{index}:30", text="Some words here.") for index in range(2)]
    ranking = ai.CandidateRanking.model_validate({"ranking": [{"candidate_id": 1, "score": 90}, {"candidate_id": 0, "score": 70}]})

    ranked = ai.apply_candidate_ranking(candidates, ranking)

    assert [segment.start_time for segment in ranked] == ["01:00", "00:00"]


def test_a_clip_of_scattered_lines_never_displaces_an_overlapping_spoken_one():
    speech = build_speech_map(ai._parse_transcript_lines(_partly_spoken()))
    scattered = ai.TranscriptSegment(
        start_time="01:45", end_time="02:40", text="Some words here.",
        virality=ai.ViralityAnalysis(hook_score=25, engagement_score=25, value_score=20, shareability_score=20, total_score=90),
    )
    spoken = ai.TranscriptSegment(start_time="01:30", end_time="02:00", text="Some words here.")

    assert ai.dedupe_overlapping_segments([scattered, spoken]) == [scattered]
    assert ai.dedupe_overlapping_segments([scattered, spoken], speech_map=speech) == [spoken]


def test_second_look_transcript_leaves_out_used_lines_and_runs_too_short_for_a_clip():
    speech = build_speech_map(ai._parse_transcript_lines(_partly_spoken()))
    passages = speech.sustained_passages(15)

    # A clip at 00:10-01:50 leaves ten seconds on each side of the first passage: too short to offer.
    offered = ai._unused_sustained_transcript(_partly_spoken(), passages, [(10, 110), (330, 360)], 15)

    lines = [line[:15] for line in offered.splitlines() if line]
    assert lines[0] == "[05:00 - 05:05]" and lines[5] == "[05:25 - 05:30]"
    assert lines[6] == "[06:00 - 06:05]" and lines[-1] == "[06:55 - 07:00]"
    assert offered.count("\n\n") == 1

"""A hook title is held against the lines of its own clip before it is burned in."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src import ai, hook_titles
from src.hook_titles import ReviewedTitle, SpokenLine, TitledClip, TitleReview


def _talk(title: str) -> TitledClip:
    """Thirty seconds that two people talk through."""
    return TitledClip(
        title,
        (
            SpokenLine(0.0, 9.0, "We have to drive back to the harbor tonight and find a buyer for the boat."),
            SpokenLine(9.0, 10.0, "Nobody there knows us, so we can walk in, sell it and be gone before morning."),
            SpokenLine(19.0, 11.0, "And if the first buyer says no, there are three more on the same street."),
        ),
        30.0,
    )


def _sparse(title: str, last_line: str = "Left side, left side.") -> TitledClip:
    """Forty seconds of play with three short callouts."""
    return TitledClip(
        title,
        (
            SpokenLine(1.0, 1.0, "Here we go."),
            SpokenLine(17.0, 2.0, "Oh no, the bridge is out."),
            SpokenLine(33.0, 2.0, last_line),
        ),
        40.0,
    )


def test_speech_share_tells_talk_from_scattered_callouts():
    assert hook_titles.speech_share(_talk("x")) > 0.9
    assert hook_titles.speech_share(_sparse("x")) < 0.3
    assert not hook_titles.title_findings(_talk("x")).thin_speech
    assert hook_titles.title_findings(_sparse("x")).thin_speech


def test_one_long_line_over_a_silence_is_not_counted_as_speech_throughout():
    clip = TitledClip("x", (SpokenLine(0.0, 30.0, "Wait for it."),), 30.0)
    assert hook_titles.speech_share(clip) < 0.15


def test_support_follows_inflections_and_ignores_small_words():
    speech = "We have to drive back to the harbor and find a buyer for the boat."
    assert hook_titles.title_support("Driving to the harbor to find buyers", speech) == 1.0
    assert hook_titles.title_support("A storm sinks the yacht", speech) == 0.0
    assert hook_titles.title_support("Is it on?", speech) == 1.0


def test_support_reads_writing_without_spaces():
    speech = "今日は港に戻って船を売る相手を探します"
    assert hook_titles.title_support("港に戻って船を売る", speech) == 1.0
    assert hook_titles.title_support("山で熊に出会った話", speech) < 0.5


def test_a_reframed_title_over_full_speech_is_left_to_the_review():
    # None of its content words are spoken, and that alone is no reason to drop a headline.
    assert hook_titles.settle_title(_talk("Selling stolen goods quietly")) == "Selling stolen goods quietly"


def test_where_little_is_said_a_title_must_be_made_of_it():
    assert hook_titles.settle_title(_sparse("Jumping the river and surviving")) is None
    assert hook_titles.settle_title(_sparse("Bridge out on the left side")) == "Bridge out on the left side"
    # Its words, but printed as the line the viewer still waits seventeen seconds for.
    assert hook_titles.settle_title(_sparse("The bridge is out")) is None


def test_a_title_that_prints_a_later_line_is_found_with_its_time():
    clip = TitledClip(
        "They are selling the boat tonight",
        (
            SpokenLine(0.0, 5.0, "You will not believe what the harbor master told me this morning."),
            SpokenLine(5.0, 8.0, "I asked him about the two brothers and he just started laughing at me."),
            SpokenLine(13.0, 4.0, "He said they are selling the boat tonight."),
            SpokenLine(17.0, 8.0, "So I went straight down there with everything I had saved up."),
        ),
        25.0,
    )
    copy = hook_titles.late_copy(clip)
    assert copy is not None
    assert " ".join(copy.words) == "they are selling the boat tonight"
    assert 13.0 < copy.at < 15.0
    # Full speech: the review rewrites it; code alone does not drop it.
    assert hook_titles.settle_title(clip) == clip.title


def test_a_title_over_the_line_being_spoken_is_not_a_later_line():
    clip = TitledClip(
        "Did we already sell the boat?",
        (
            SpokenLine(0.5, 2.0, "Did we already sell the boat?"),
            SpokenLine(4.0, 9.0, "Because I counted the money twice last night and it does not add up at all."),
            SpokenLine(13.0, 7.0, "Somebody in this room is going to have to explain that to me."),
        ),
        20.0,
    )
    assert hook_titles.copied_line(clip) is not None
    assert hook_titles.late_copy(clip) is None


def test_a_sparse_clip_whose_title_gives_its_one_line_away_goes_without():
    clip = TitledClip(
        "Why I keep losing the keys",
        (SpokenLine(0.0, 2.0, "Oh, that explains it."), SpokenLine(7.5, 1.5, "I keep losing the keys.")),
        9.0,
    )
    findings = hook_titles.title_findings(clip)
    assert findings.thin_speech and findings.late_copy is not None and findings.gives_away
    assert hook_titles.settle_title(clip) is None


def test_review_prompt_shows_timed_lines_and_what_was_measured():
    late = TitledClip(
        "They are selling the boat tonight",
        (
            SpokenLine(0.0, 12.0, "You will not believe what the harbor master told me about the two brothers today."),
            SpokenLine(12.0, 5.0, "He said they are selling the boat tonight."),
            SpokenLine(17.0, 8.0, "So I went straight down there with everything I had saved up."),
        ),
        25.0,
    )
    prompt = hook_titles.build_title_review_prompt([_talk("Back to the harbor"), _sparse("The bridge is out"), late])
    assert "CLIP 1 (30 seconds long" in prompt and "TITLE: Back to the harbor" in prompt
    assert "[0:09] Nobody there knows us" in prompt
    assert "CLIP 2 (40 seconds long" in prompt and "mostly without speech" in prompt.split("CLIP 2")[1].split("CLIP 3")[0]
    assert "mostly without speech" not in prompt.split("CLIP 2")[0]
    note = prompt.split("CLIP 3")[1]
    assert 'prints "they are selling the boat tonight" word for word' in note and "at 0:13" in note
    assert "The creator asked" not in prompt
    steered = hook_titles.build_title_review_prompt([_talk("Back to the harbor")], "Titles as questions")
    assert steered.endswith("Titles as questions")


def test_review_system_prompt_asks_for_evidence_and_keeps_the_language_rule():
    prompt = hook_titles.build_title_review_system_prompt()
    assert "first write the evidence" in prompt
    assert "exact spoken language and script" in prompt
    assert list(ReviewedTitle.model_fields) == [
        "clip", "evidence", "payoff", "gives_away", "misheard", "verdict", "title"]
    assert not any(field.is_required() is False for field in ReviewedTitle.model_fields.values())


def _sanitize(raw, source_text=None):
    return ai.sanitize_hook_title(raw, source_text=source_text)


def _decision(
    clip: int, verdict: str, title: str = "", *, payoff: str = "", gives_away: bool = False, misheard: tuple[str, ...] = (),
) -> ReviewedTitle:
    return ReviewedTitle(clip=clip, evidence="checked", payoff=payoff, gives_away=gives_away,
                         misheard=list(misheard), verdict=verdict, title=title)


def test_review_keeps_rewrites_and_withholds():
    clips = [_talk("Leaving the harbor with the boat"), _talk("Back to the harbor"), _talk("The boat sinks")]
    review = TitleReview(titles=[
        _decision(1, "rewritten", '"Driving back to the harbor to sell the boat."'),
        _decision(2, "accurate"),
        _decision(3, "none"),
    ])
    assert hook_titles.apply_title_review(clips, review, _sanitize) == [
        "Driving back to the harbor to sell the boat", "Back to the harbor", None,
    ]


def test_a_clip_the_review_left_out_keeps_its_title():
    clips = [_talk("Back to the harbor"), _talk("Four buyers on one street")]
    review = TitleReview(titles=[_decision(2, "accurate")])
    assert hook_titles.apply_title_review(clips, review, _sanitize) == [
        "Back to the harbor", "Four buyers on one street",
    ]


def test_a_rewrite_is_held_to_the_same_checks():
    cyrillic = TitledClip(
        "Победа в последнюю секунду",
        (SpokenLine(0.0, 10.0, "Мы выиграли в последнюю секунду, никто не верил, что мы успеем, а мы успели."),
         SpokenLine(10.0, 10.0, "Это был самый длинный раунд за весь турнир, и он закончился вот так."),),
        20.0,
    )
    review = TitleReview(titles=[
        _decision(1, "rewritten", "Jumping the river and surviving"),  # not what the sparse clip says
        _decision(2, "rewritten", "A win in the last second"),  # not the clip's language
        _decision(3, "rewritten", "   "),
    ])
    clips = [_sparse("Bridge out on the left side"), cyrillic, _talk("Back to the harbor")]
    assert hook_titles.apply_title_review(clips, review, _sanitize) == [None, None, None]


def test_a_title_the_review_calls_accurate_against_its_own_evidence_is_withheld():
    review = TitleReview(titles=[
        # Tells the last line in other words, twenty seconds early.
        _decision(1, "accurate", payoff="three more on the same street", gives_away=True),
        # The first line states it: nothing is given away.
        _decision(2, "accurate", payoff="find a buyer for the boat", gives_away=True),
        _decision(3, "accurate", misheard=("harper",)),
        # The word it names is not in the title.
        _decision(4, "accurate", misheard=("harper",)),
    ])
    clips = [_talk("A whole street of buyers"), _talk("We need a buyer tonight"), _talk("Back to the harper"), _talk("Back to the harbor")]
    assert hook_titles.apply_title_review(clips, review, _sanitize) == [
        None, "We need a buyer tonight", None, "Back to the harbor",
    ]


def test_a_rewrite_neither_prints_a_later_line_nor_keeps_a_misheard_word():
    review = TitleReview(titles=[
        _decision(1, "rewritten", "Three more on the same street"),
        _decision(2, "rewritten", "Driving to the harper tonight", misheard=("harper",)),
        _decision(3, "rewritten", "Driving to the harbor tonight", misheard=("harper tonight",)),
        # Shares four everyday words with a later line without being that line.
        _decision(4, "rewritten", "What happens if the first buyer says he wants us arrested"),
    ])
    clips = [_talk("x y"), _talk("x y"), _talk("x y"), _talk("x y")]
    titles = hook_titles.apply_title_review(clips, review, _sanitize)
    assert titles[:3] == [None, None, "Driving to the harbor tonight"]
    assert titles[3]


def test_a_title_word_the_video_spells_differently_is_noted_for_the_review():
    lines = [{"text": text} for text in (
        "Now we fight Malrek again.", "I hate Malrek so much.", "Is that Malrek over there?", "Come on, Malrik!",
        "You mark the map and then we leave.",
    )]
    names = hook_titles.SourceNames(lines)
    (note,) = names.doubts("Malrik gets me every time")
    assert '"Malrik"; the whole video says that 1 time(s) and "Malrek" 3 times' in note
    assert names.doubts("Malrek gets me every time") == ()
    assert names.doubts("Mark the map and leave") == ()  # ordinary words, however rare
    clip = TitledClip("Malrik again", _talk("").lines, 30.0, (note,))
    assert f"NOTE: {note}" in hook_titles.build_title_review_prompt([clip])


_TRANSCRIPT = "\n".join([
    "[00:00 - 00:09] We have to drive back to the harbor tonight and find a buyer for the boat.",
    "[00:09 - 00:19] Nobody there knows us, so we can walk in, sell it and be gone before morning.",
    "[00:19 - 00:30] And if the first buyer says no, there are three more on the same street.",
    "[01:01 - 01:02] Here we go.",
    "[01:17 - 01:19] Oh no, the bridge is out.",
    "[01:33 - 01:35] Left side, left side.",
])


def _segments(first_title: str, second_title: str):
    return [
        ai.TranscriptSegment(start_time="00:00", end_time="00:30", text="spoken text here", hook_title=first_title),
        ai.TranscriptSegment(start_time="01:01", end_time="01:35", text="spoken text here", hook_title=second_title),
    ]


def _review_agent(monkeypatch, review=None, error=None):
    run = AsyncMock(side_effect=error) if error else AsyncMock(return_value=SimpleNamespace(output=review))
    monkeypatch.setenv("HOOK_TITLE_REVIEW", "on")
    monkeypatch.setattr(ai, "get_hook_title_agent", lambda: SimpleNamespace(run=run))
    return run


@pytest.mark.asyncio
async def test_the_review_corrects_a_title_that_says_the_opposite(monkeypatch):
    run = _review_agent(monkeypatch, TitleReview(titles=[
        _decision(1, "rewritten", "Driving back to the harbor to sell the boat"),
        _decision(2, "accurate"),
    ]))
    lines = ai._parse_transcript_lines(_TRANSCRIPT)
    segments = _segments("Taking the boat out of the harbor", "Bridge out on the left side")

    reviewed = await ai.review_hook_titles(segments, lines)

    assert [segment.hook_title for segment in reviewed] == [
        "Driving back to the harbor to sell the boat", "Bridge out on the left side",
    ]
    assert [(segment.start_time, segment.end_time) for segment in reviewed] == [("00:00", "00:30"), ("01:01", "01:35")]
    prompt = run.await_args.args[0]
    assert "TITLE: Taking the boat out of the harbor" in prompt and "[0:16] Oh no, the bridge is out." in prompt


@pytest.mark.asyncio
async def test_a_title_no_sparse_line_backs_never_reaches_the_review(monkeypatch):
    run = _review_agent(monkeypatch, TitleReview(titles=[_decision(1, "accurate")]))
    lines = ai._parse_transcript_lines(_TRANSCRIPT)

    reviewed = await ai.review_hook_titles(_segments("Back to the harbor", "Jumping the river and surviving"), lines)

    assert [segment.hook_title for segment in reviewed] == ["Back to the harbor", None]
    prompt = run.await_args.args[0]
    assert "CLIP 2" not in prompt and "Jumping the river" not in prompt


@pytest.mark.asyncio
async def test_a_failed_review_keeps_the_titles_code_let_through(monkeypatch):
    _review_agent(monkeypatch, error=RuntimeError("model unavailable"))
    lines = ai._parse_transcript_lines(_TRANSCRIPT)

    reviewed = await ai.review_hook_titles(
        _segments("Taking the boat out of the harbor", "Jumping the river and surviving"), lines
    )

    assert [segment.hook_title for segment in reviewed] == ["Taking the boat out of the harbor", None]


@pytest.mark.asyncio
async def test_review_switched_off_makes_no_model_call(monkeypatch):
    run = _review_agent(monkeypatch, TitleReview(titles=[]))
    monkeypatch.setenv("HOOK_TITLE_REVIEW", "off")
    lines = ai._parse_transcript_lines(_TRANSCRIPT)

    reviewed = await ai.review_hook_titles(_segments("Back to the harbor", "Jumping the river and surviving"), lines)

    assert [segment.hook_title for segment in reviewed] == ["Back to the harbor", None]
    run.assert_not_awaited()


@pytest.mark.asyncio
async def test_untitled_clips_are_not_reviewed(monkeypatch):
    run = _review_agent(monkeypatch, TitleReview(titles=[]))
    lines = ai._parse_transcript_lines(_TRANSCRIPT)
    segments = _segments("x", "y")
    for segment in segments:
        segment.hook_title = None

    assert await ai.review_hook_titles(segments, lines) == segments
    run.assert_not_awaited()


@pytest.mark.asyncio
async def test_analysis_returns_reviewed_titles(monkeypatch):
    analysis = ai.CompactTranscriptAnalysis(
        most_relevant_segments=[
            ai.CompactTranscriptSegment(start_time="00:00", end_time="00:30", hook_title="Taking the boat out of the harbor"),
        ],
        summary="A plan to sell a boat.",
        key_topics=["boat"],
    )
    transcript_agent = SimpleNamespace(run=AsyncMock(return_value=SimpleNamespace(output=analysis)))
    monkeypatch.setattr(ai, "get_transcript_agent", lambda clip_length="auto": transcript_agent)
    run = _review_agent(monkeypatch, TitleReview(titles=[
        _decision(1, "rewritten", "Driving back to the harbor to sell the boat"),
    ]))

    result = await ai.get_most_relevant_parts_by_transcript(_TRANSCRIPT, instructions="Short titles")

    assert [segment.hook_title for segment in result.most_relevant_segments] == [
        "Driving back to the harbor to sell the boat",
    ]
    assert run.await_args.args[0].endswith("Short titles")

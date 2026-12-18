"""Generated headlines follow the speech in each clip, including after a rewrite."""

from types import SimpleNamespace

import pytest

from src import ai
from src.workflows import prompts, recap, schemas, series, trailer
from src.workflows.assembly import Beat, RecapCut, TrailerBeat, TrailerCut
from src.workflows.durations import clip_budget, part_budget, trailer_budget
from src.workflows.partition import PartitionResult
from src.workflows.units import build_units

from workflow_planner_fakes import chapter, make_outline, plan_context, plan_input, story_data


def _assert_language_rule(text: str):
    assert "exact spoken language and script" in text
    assert "Never translate into English" in text
    assert "Never mix languages unless the speaker does in that segment" in text


def test_highlight_title_instructions_and_read_only_rerank():
    _assert_language_rule(ai.build_transcript_system_prompt())
    assert "in the transcript's language" in ai.build_transcript_analysis_prompt(transcript="Тест")
    assert "Never translate, rewrite or return titles" in ai.candidate_rerank_system_prompt
    assert "hook_title" not in ai.RankedCandidate.model_fields


def test_workflow_title_prompts_including_topic_rerank():
    budget = clip_budget("auto")
    locate = SimpleNamespace(counts=[], does_not_count=[], canonical="Games", interpretation="Games")
    for prompt in (
        prompts.topic_extract_system("Ukrainian", locate, budget),
        prompts.topic_rerank_system("Ukrainian", "Games"),
        prompts.series_retitle_system("Ukrainian"),
        prompts.recap_final_cut_system("Ukrainian", budget),
        prompts.trailer_titles_system("Ukrainian"),
    ):
        _assert_language_rule(prompt)


@pytest.mark.parametrize(("schema", "field"), [
    (ai.TranscriptSegment, "hook_title"),
    (schemas.TopicMoment, "hook_title"),
    (schemas.TopicRank, "title"),
    (schemas.SeriesPartDraft, "title"),
    (schemas.SeriesDraft, "series_title"),
    (schemas.SeriesCopy, "series_title"),
    (schemas.SeriesFix, "new_title"),
    (schemas.PartCopy, "title"),
    (schemas.RecapDraft, "title"),
    (schemas.RecapFinalCut, "title"),
    (schemas.TrailerDraft, "title_candidates"),
    (schemas.TrailerTitles, "titles"),
])
def test_title_field_descriptions(schema, field):
    _assert_language_rule(schema.model_json_schema()["properties"][field]["description"])


def test_highlights_repair_only_the_translated_title_from_the_actual_spoken_lines():
    transcript = (
        "[00:00 - 00:25] Speaker A: Ми виграли останній раунд! До кінця залишалася секунда.\n"
        "[00:25 - 00:50] Speaker B: Мы выиграли в последнюю секунду.\n"
        "[00:50 - 01:15] Speaker A: We won the last round."
    )
    lines = ai._parse_transcript_lines(transcript)
    titles = ["How we won the round", "Победа в последнюю секунду", "Our last round"]
    segments = [
        ai.TranscriptSegment(
            start_time=line["start_time"], end_time=line["end_time"],
            text="We won the last round.", hook_title=title,
        )
        for line, title in zip(lines, titles)
    ]
    validated = ai._validate_segments(segments, lines, ai._parse_transcript_spans(transcript))
    assert [segment.hook_title for segment in validated] == [
        "Ми виграли останній раунд!", titles[1], titles[2],
    ]


@pytest.mark.parametrize(("title", "speech"), [
    ("Как работает Wi-Fi", "Вот как работает Wi-Fi в поезде."),
    ("Game over", "Ми почули слова Game over і зрозуміли, що гру закінчено."),
    ("La dernière seconde", "Nous avons gagné à la dernière seconde."),
    ("2026?", "Может быть в следующем году."),
    ("No clear evidence", "123..."),
    (None, "Ще один раунд."),
])
def test_preserve_spoken_language_and_ambiguous_titles(title, speech):
    assert ai.hook_title_for_speech(title, speech) == title


def test_excerpt_respects_the_overlay_budget():
    speech = "Почему мы выиграли финальный раунд за несколько секунд до конца игры"
    title = ai.hook_title_for_speech("How we won", speech)
    assert title and speech.startswith(title)
    assert len(title) <= ai.HOOK_TITLE_MAX_CHARS
    assert len(title.split()) <= ai.HOOK_TITLE_MAX_WORDS


def test_series_repairs_before_prefixing_and_keeps_the_plan_in_sync():
    phrase = "Ми виграли останній раунд"
    data = story_data(1, texts={1: phrase}, language="uk")
    pi = plan_input(plan_context("series", data), make_outline(chapters=[chapter(1)]), language="uk")
    parts = PartitionResult(parts=[(1, 1)], skips_by_part=[[]], notes=[], relaxed=False, seconds=[2])
    segments, plan = series._segments(
        pi, parts, [series._Copy(title="How we won")], "Перемога", part_budget("auto")
    )
    assert segments[0]["hook_title"] == f"Частина 1: {phrase}"
    assert segments[0]["workflow_meta"]["title"] == plan["parts"][0]["title"] == phrase


def test_short_english_words_cannot_bypass_recap_and_trailer_grounding():
    index = build_units(story_data(1, texts={1: "Мы выиграли последний раунд"}, language="ru"), "")
    beat = Beat("point", "", (1, 1), (1, 1), "full", 1)
    cut = RecapCut([beat], seconds=2)
    teaser = TrailerCut([TrailerBeat("cold_open", 1, 1)], seconds=2, budget=trailer_budget("auto"))
    assert recap.title_problem("How we won", cut, index, "ru")
    assert not trailer.title_is_heard("How we won", index, teaser)
    assert recap.title_problem("Мы выиграли раунд", cut, index, "ru") is None
    assert trailer.title_is_heard("Мы выиграли раунд", index, teaser)

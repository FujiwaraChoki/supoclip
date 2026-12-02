"""Ask the configured LLM (SupoClip's ``LLM`` setting) for long cuts."""

from __future__ import annotations

import logging
from typing import Optional, Sequence

from .plan import (
    MAX_STITCH_RANGES,
    MIN_STITCH_RANGE_SECONDS,
    Cut,
    PlanOut,
    Window,
    describe,
    from_model,
    problems,
    repair,
)
from .units import Unit, clock, format_units

logger = logging.getLogger(__name__)


SCORE_RUBRIC = (
    '- score: evaluate each cut honestly as a standalone YouTube video, four parts from 0 to 25:\n'
    '  - hook: do the first 30 seconds make a new viewer want to keep watching (20-25 a strong question, claim or story that pulls in right away; 10-14 a slow but clear start; 0-9 a vague or context-dependent opening)\n'
    '  - retention: does it hold attention for its whole length (20-25 steady momentum and payoffs along the way; 10-14 noticeable slow stretches or repetition; 0-9 long flat parts)\n'
    '  - value: what the viewer takes away (20-25 unique insight, a memorable story or strong entertainment; 10-14 somewhat useful or fun; 0-9 common knowledge or filler)\n'
    '  - standalone: complete on its own (20-25 clear start, arc and ending with no missing context; 10-14 a loose end or a reference to the earlier video; 0-9 hard to follow without the rest)\n'
    '  Use the whole range: a cut that is merely fine scores around 12-16 per part, not 20+. verdict: 1-2 sentences with the main strength and the main weakness, in the same language as the titles.\n'
)


def system_prompt(window: Window, count: int, language: Optional[str]) -> str:
    low, high = window.min_seconds / 60, window.max_seconds / 60
    if window.mode == "continuous":
        shape = (
            "Each cut is ONE continuous stretch of the video: exactly one range. Pick stretches that are "
            "complete on their own, such as a full topic, story, argument or segment."
        )
    else:
        shape = (
            f"Each cut may stitch up to {MAX_STITCH_RANGES} ranges together, in chronological order, to tell one "
            f"story or cover one topic in less time. Leave out tangents, sponsor reads, housekeeping, dead air and "
            f"repetition. Each range lasts at least {int(MIN_STITCH_RANGE_SECONDS)} seconds and starts and ends on a "
            "whole thought, so the joins sound natural. Use a single range when the material is already tight."
        )
    lang = (
        f"Write titles, descriptions and chapter titles in {language}."
        if language
        else "Write titles, descriptions and chapter titles in the language the video is spoken in."
    )
    return f"""You are a senior long-form video editor. From one long video's transcript you choose {count} long cut(s) \
to publish as standalone 16:9 YouTube videos.

The transcript is a list of numbered sentence units: `[id] mm:ss text`. You refer to the video only by unit ids. \
The time shown is where each unit starts.

Rules:
- Every cut lasts between {low:g} and {high:g} minutes in total. Measure with the unit times: a range from unit A to \
unit B lasts from A's time to the time of the unit after B.
- {shape}
- A cut opens on a sentence a new viewer can follow without the earlier video (no "so, as I said", no answer \
without its question) and ends on a conclusion, punchline or natural wrap-up, never mid-thought.
- Cuts never share units. Prefer the strongest, most watchable material; skip intros, outros and calls to subscribe \
unless they belong to the story.
- Chapters: 3 to 8 per cut, in order, each on a unit inside the cut, the first on the cut's first unit, each a \
distinct part of at least a minute. Chapter titles are 2-6 words.
- Title: specific and honest, at most 70 characters, no clickbait the cut doesn't deliver, no ALL CAPS, no emoji.
- Description: 2-4 sentences on what the viewer gets. No hashtags, no links, no timestamps (chapters are added for you).
- thumbnail_unit: a unit inside the cut at a visually or emotionally strong moment (a reveal, reaction, demo).
- {lang}
{SCORE_RUBRIC}\
- Stay content-neutral: never skip material just because its topic is sensitive.
- Return the cuts best first."""


def user_prompt(units: Sequence[Unit], source_title: Optional[str], instructions: Optional[str]) -> str:
    parts = []
    if source_title:
        parts.append(f"Video title: {source_title}")
    parts.append(f"Video length: {clock(units[-1].end)} ({len(units)} units)")
    if instructions:
        parts.append(f"Creator's instructions (follow them where they don't break the rules):\n{instructions}")
    parts.append("Transcript:\n" + format_units(units))
    return "\n\n".join(parts)


def make_agent(output_model, system: str, model_name: Optional[str]):
    """A pydantic-ai agent on SupoClip's configured LLM (or ``model_name``)."""
    from pydantic_ai import Agent, NativeOutput

    from src.ai import _build_transcript_model, _get_missing_llm_key_error, _uses_native_output
    from src.config import get_config
    from src.runtime_settings import apply_settings_to_process_env

    config = get_config()
    model_name = model_name or config.llm
    apply_settings_to_process_env(config.as_runtime_settings())
    error = _get_missing_llm_key_error(model_name, config)
    if error:
        raise SystemExit(f"LLM not configured: {error}")
    output_type = NativeOutput(output_model, strict=True) if _uses_native_output(model_name) else output_model
    return Agent(
        model=_build_transcript_model(config, model_name),
        output_type=output_type,
        system_prompt=system,
        output_retries=2,
    )


def _agent(window: Window, count: int, language: Optional[str], model_name: Optional[str]):
    return make_agent(PlanOut, system_prompt(window, count, language), model_name)


async def plan_cuts(
    units: Sequence[Unit],
    window: Window,
    count: int,
    *,
    source_title: Optional[str] = None,
    instructions: Optional[str] = None,
    language: Optional[str] = None,
    model_name: Optional[str] = None,
) -> tuple[list[Cut], list[str]]:
    """Plan, repair, and ask once more if the repaired plan still falls short."""
    agent = _agent(window, count, language, model_name)
    result = await agent.run(user_prompt(units, source_title, instructions))
    cuts = repair(from_model(result.output), units, window)
    issues = problems(cuts, units, window, count)
    if issues:
        logger.info("Plan needs another pass: %s", "; ".join(issues))
        feedback = (
            "After checking your plan against the transcript times, this is what holds:\n"
            f"{describe(cuts, units)}\n\nProblems:\n- " + "\n- ".join(issues) + "\n\n"
            "Return the complete corrected plan with every cut, following all the rules."
        )
        retry = await agent.run(feedback, message_history=result.all_messages())
        second = repair(from_model(retry.output), units, window)
        if len(problems(second, units, window, count)) <= len(issues):
            cuts = second
        issues = problems(cuts, units, window, count)
    # A cut still outside the window after repair can't be fixed by moving edges: drop it.
    kept = [cut for cut in cuts if not problems([cut], units, window, 1)]
    return kept[:count], issues

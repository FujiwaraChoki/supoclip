"""Ask the configured LLM (SupoClip's ``LLM`` setting) for long cuts."""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any, Awaitable, Callable, Optional, Sequence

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
            "whole thought, so the joins sound natural. Use a single range when the material is already tight. When a range "
            "opens a new part of the story, start a chapter on its first unit, so the curation is visible."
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
- Chapters (each one also becomes an on-screen title card, "1. Title"): 3 to 8 per cut, in order, each on a unit inside the cut, the first on the cut's first unit, each a \
distinct part of at least a minute. Chapter titles are 2-6 words.
- Title: specific and honest, at most 70 characters, no clickbait the cut doesn't deliver, no ALL CAPS, no emoji.
- Description: exactly 2 sentences, in the third person, naming the speaker when the title or transcript says \
who it is: who explains or discusses what, and what the viewer takes from it. Example of the style: "O professor \
Mario Sergio Cortella explica por que ter acesso a dados não significa saber algo de verdade. Ele discute o \
impacto da tecnologia e como a sabedoria dos mais velhos nos ajuda a filtrar o que realmente importa." No \
hashtags, links, emoji or timestamps: the channel credit, link and chapters are added for you.
- hashtags: 3 to 5, specific to the cut (the channel or podcast name first when known, then the speaker and the \
topics), lowercase, no spaces or accents, for example flowpodcast, cortella, filosofia.
- intro: the opening text shown on screen before the cut starts, presenting its theme to a new viewer. One \
sentence, at most 80 characters, no emoji, no quotes, for example "Cortella explica por que informação não é \
conhecimento".
- source_credit: one sentence, in the language of the titles, saying what the original video is and whose it \
is, for the description. Use only facts from the original video details, the title and the transcript; leave \
out any part you don't know (an event, a year) rather than guess, and return an empty string if you know too \
little. A talk or lecture: 'Palestra "<talk title>", de <speaker>, no <event> <year> do <channel>.', for \
example 'Palestra "Ética e Vergonha na Cara", de Clóvis de Barros Filho, no Seminário de Pauta 2015 do \
SindpdSP.' A podcast episode or interview: 'Entrevista de <guest> ao <podcast or channel>.', for example \
'Entrevista de Mario Sergio Cortella ao Flow Podcast.' Other videos: the same idea in a few words. No links, \
no emoji, no license.
- thumbnail_unit: a unit inside the cut at a visually or emotionally strong moment (a reveal, reaction, demo).
- {lang}
{SCORE_RUBRIC}\
- Stay content-neutral: never skip material just because its topic is sensitive.
- Return the cuts best first."""


def user_prompt(
    units: Sequence[Unit], source_title: Optional[str], instructions: Optional[str], music_block: str = "",
    channel: Optional[str] = None, source_details: str = "",
) -> str:
    parts = []
    if source_title:
        parts.append(f"Video title: {source_title}")
    if channel:
        parts.append(f"Channel or podcast: {channel}")
    if source_details:
        parts.append(source_details)
    parts.append(f"Video length: {clock(units[-1].end)} ({len(units)} units)")
    if instructions:
        parts.append(f"Creator's instructions (follow them where they don't break the rules):\n{instructions}")
    if music_block:
        parts.append(music_block)
    parts.append("Transcript:\n" + format_units(units))
    return "\n\n".join(parts)


# Busy or flaky providers: these answers are worth waiting for and trying again.
TRANSIENT_STATUSES = {408, 409, 425, 429, 500, 502, 503, 504, 529}


def retry_delays() -> tuple[float, ...]:
    """Seconds to wait before each new try (LONGCUT_RETRY_DELAYS, comma-separated)."""
    raw = os.getenv("LONGCUT_RETRY_DELAYS", "10,30,60,120")
    try:
        return tuple(float(x) for x in raw.split(",") if x.strip())
    except ValueError:
        return (10.0, 30.0, 60.0, 120.0)


def normalize_model_name(name: Optional[str]) -> Optional[str]:
    """``google-gla:`` is pydantic-ai's deprecated spelling of ``google:``."""
    name = (name or "").strip()
    if not name:
        return None
    provider, _, model = name.partition(":")
    return f"google:{model}" if provider.strip().lower() == "google-gla" and model else name


def is_transient(error: BaseException) -> bool:
    kind = type(error).__name__
    if kind == "ModelHTTPError":
        return getattr(error, "status_code", None) in TRANSIENT_STATUSES
    # A ModelAPIError that isn't an HTTP answer is a connection problem or timeout.
    return kind == "ModelAPIError" or isinstance(error, (asyncio.TimeoutError, ConnectionError))


def _describe(error: BaseException) -> str:
    status = getattr(error, "status_code", None)
    return f"HTTP {status}" if status else type(error).__name__


def make_agent(output_model, system: str, model_name: Optional[str]):
    """A pydantic-ai agent on SupoClip's configured LLM (or ``model_name``)."""
    from pydantic_ai import Agent, NativeOutput

    from src.ai import _build_transcript_model, _get_missing_llm_key_error, _uses_native_output
    from src.config import get_config
    from src.runtime_settings import apply_settings_to_process_env

    config = get_config()
    model_name = normalize_model_name(model_name or config.llm) or config.llm
    apply_settings_to_process_env(config.as_runtime_settings())
    error = _get_missing_llm_key_error(model_name, config)
    if error:
        raise SystemExit(f"LLM not configured: {error}")
    output_type = NativeOutput(output_model, strict=True) if _uses_native_output(model_name) else output_model
    return Agent(
        model=_build_transcript_model(config, model_name),
        output_type=output_type,
        system_prompt=system,
        retries={"output": 2},
    )


class ResilientAgent:
    """Runs a prompt on the main model, waiting and trying again when the provider is busy
    (429, 503, ...), then on the fallback model if there is one. Other errors are raised at once."""

    def __init__(
        self,
        output_model,
        system: str,
        model_name: Optional[str] = None,
        fallback_model: Optional[str] = None,
        *,
        factory: Optional[Callable[[Any, str, Optional[str]], Any]] = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        delays: Optional[Sequence[float]] = None,
    ):
        self.output_model, self.system, self.factory, self.sleep = output_model, system, factory, sleep
        self.delays = tuple(retry_delays() if delays is None else delays)
        main = normalize_model_name(model_name)
        fallback = normalize_model_name(fallback_model or os.getenv("LONGCUT_FALLBACK_LLM"))
        # None means SupoClip's LLM setting.
        self.models: list[Optional[str]] = [main] + ([fallback] if fallback and fallback != main else [])
        self._agents: dict[Optional[str], Any] = {}

    def _agent(self, name: Optional[str]):
        if name not in self._agents:
            factory = self.factory or make_agent  # looked up late so tests can swap it
            self._agents[name] = factory(self.output_model, self.system, name)
        return self._agents[name]

    async def run(self, prompt: str, **kwargs):
        last: Optional[BaseException] = None
        for index, name in enumerate(self.models):
            label = name or "the main model"
            if index:
                logger.info("   switching to the fallback model %s", name)
            agent = self._agent(name)
            for attempt in range(len(self.delays) + 1):
                try:
                    return await agent.run(prompt, **kwargs)
                except Exception as error:  # noqa: BLE001 - sorted below
                    if not is_transient(error):
                        raise
                    last = error
                    if attempt < len(self.delays):
                        delay = self.delays[attempt]
                        logger.info(
                            "   %s is busy (%s); trying again in %g s (%d/%d)",
                            label, _describe(error), delay, attempt + 1, len(self.delays),
                        )
                        await self.sleep(delay)
            logger.info("   %s still busy after %d tries", label, len(self.delays) + 1)
        assert last is not None
        raise last


def _agent(window: Window, count: int, language: Optional[str], model_name: Optional[str],
           fallback_model: Optional[str] = None):
    return ResilientAgent(PlanOut, system_prompt(window, count, language), model_name, fallback_model)


async def plan_cuts(
    units: Sequence[Unit],
    window: Window,
    count: int,
    *,
    source_title: Optional[str] = None,
    instructions: Optional[str] = None,
    language: Optional[str] = None,
    model_name: Optional[str] = None,
    fallback_model: Optional[str] = None,
    music: Sequence[Any] = (),
    channel: Optional[str] = None,
    source_details: str = "",
) -> tuple[list[Cut], list[str]]:
    """Plan, repair, and ask once more if the repaired plan still falls short (or keeps music)."""
    from .music import prompt_block, spans_in_ranges

    def check(plan: list[Cut]) -> list[str]:
        found = problems(plan, units, window, count)
        for number, cut in enumerate(plan, 1):
            kept = spans_in_ranges(music, cut.ranges, units)
            if kept:
                found.append(
                    f"Cut {number} contains third-party music at {', '.join(s.label() for s in kept)}; "
                    "move its edges away from it" + (" or leave that part out." if window.mode == "stitched" else ".")
                )
        return found

    agent = _agent(window, count, language, model_name, fallback_model)
    result = await agent.run(user_prompt(units, source_title, instructions, prompt_block(music, units), channel, source_details))
    cuts = repair(from_model(result.output), units, window)
    issues = check(cuts)
    if issues:
        logger.info("Plan needs another pass: %s", "; ".join(issues))
        feedback = (
            "After checking your plan against the transcript times, this is what holds:\n"
            f"{describe(cuts, units)}\n\nProblems:\n- " + "\n- ".join(issues) + "\n\n"
            "Return the complete corrected plan with every cut, following all the rules."
        )
        retry = await agent.run(feedback, message_history=result.all_messages())
        second = repair(from_model(retry.output), units, window)
        if len(check(second)) <= len(issues):
            cuts = second
        issues = check(cuts)
    # A cut still outside the window after repair can't be fixed by moving edges: drop it.
    kept = [cut for cut in cuts if not problems([cut], units, window, 1)]
    for cut in kept:
        spans = spans_in_ranges(music, cut.ranges, units)
        if spans:
            cut.notes.append("still contains music at " + ", ".join(s.label() for s in spans))
    return kept[:count], issues

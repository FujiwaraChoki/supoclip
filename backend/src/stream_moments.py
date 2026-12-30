"""Which moments of a gameplay video or live stream are worth a clip.

In a talk, whoever speaks at length is what the viewer came for. In a stream that is often a
game character reading out a quest, while the moments people share are short: the streamer
answers chat, gets a fright, tells a joke. The general comparison (``ai.rerank_candidates``)
ranks both by their words and drops neither, so quest dialogue, route finding and setups
without a result filled the clip count.

For these sources the comparison gets what it needs to tell them apart (who says each line,
when, and how much each voice talks in the whole video) and has to answer with evidence: the
kind of moment, and its payoff quoted from the candidate. This module checks that quote and
decides. A candidate without a payoff in its own words is not a clip; when some candidates
hold one, the rest are left out instead of filling the count.

Clips with Fleece's graphics are chosen as before (``ai._standard_selection``).
"""

from __future__ import annotations

from collections import Counter
from difflib import SequenceMatcher
from typing import Any, Iterable, List, Literal, Mapping, Optional, Sequence

from pydantic import BaseModel, Field, field_validator

from .hook_titles import SpokenLine, spoken_words
from .word_spacing import split_words

STREAM = "gameplay_or_stream"
OTHER = "other"

# Kinds of moment that make a clip. "requested" counts only when the creator asked for something.
STRONG_KINDS = frozenset({"interaction", "reaction", "joke", "story"})
REQUESTED = "requested"
# This much of a quoted payoff has to be in the candidate, in order. Below 1: models tidy up what they quote.
PAYOFF_QUOTED_SHARE = 0.7
# When no candidate shows a payoff there is nothing to choose by. The best ranked few are still
# delivered: they beat a blind cut from the opening, and a full count of them would be filler.
UNPROVEN_CLIPS = 3
# Two overlapping windows find one moment twice. Only the same cut counts as a repeat before the
# comparison: of two different cuts of one moment, the comparison picks the one with its payoff.
SAME_CUT_RATIO = 0.85

selection_rules = """

SOURCE KIND ("source_kind", one more top-level key, returned first):
- "gameplay_or_stream" when somebody plays a game or talks to a live chat; "other" for anything else (podcast, interview, lecture, vlog, film). When unsure, "other".

ONLY FOR "gameplay_or_stream":
- Viewers come for the people playing. Pick an exchange with chat, a guest or a teammate; a surprise, win, fail or scare together with the spoken reaction; a joke with its punchline; a story or opinion told to its end.
- Do not pick what game characters, cutscenes or quest texts say unless the player's response is the moment; finding the way, maps, menus and inventory; routine chores (gathering, crafting, shopping, loading, waiting); or a setup whose result is not said inside the span. The longest uninterrupted talking is often a game character.
- Setup and payoff belong in one clip: move the edges until both are in, within the allowed length. If they do not fit, pick another moment. Never return two cuts of one moment.
- A moment may have pauses and lie outside the passages of continuous speech when its lines alone tell what happens. You do not see the picture: a shout whose cause nobody says is not a moment, and never name an event that no line states.
- The requested number of segments is a ceiling. Return fewer when fewer are strong.
- What the creator's instructions ask for comes first, also when it is dialogue, a route or a chore.

TITLES (every source):
- One phrase a person would say to a friend, with its small words; no headline shorthand, no topic label ("Boss fight discussion").
- Name the situation and leave the punchline, result or answer to the clip, also in other words.
- The transcript comes from speech recognition. A name or word that makes no sense here, or that other lines spell differently, was misheard: use the spelling the other lines support, or leave it out."""

comparison_rules = """

THIS VIDEO IS GAMEPLAY OR A LIVE STREAM. Viewers come for the people playing, not for the game's own text. Each candidate is shown line by line with its time in the clip and its speaker. Speaker labels are automatic and can be wrong; the voice that reads a script, gives quests or never answers anybody is usually a game character.
For every candidate return the evidence before the verdict:
- "setup": the words that tell a new viewer what is going on, quoted from its lines; empty when there are none.
- "payoff": the words where it lands (the answer, the punchline, the result, the reaction to what happened), quoted exactly from its lines in their language; empty when they hold none. Never quote something that is not in the lines.
- "kind", the first that fits:
  "requested": what the creator's instructions ask for. Only when there are instructions.
  "interaction": an exchange with chat, a guest or another player that reaches its answer or laugh.
  "reaction": a surprise, win, fail or scare that the lines themselves explain, and the reaction to it.
  "joke": a joke or bit with its punchline.
  "story": a story, opinion or explanation told to its end.
  "game_dialogue": mostly game characters, cutscenes or quest text, without a response that is the moment.
  "routine": finding the way, maps, menus, inventory, gathering, crafting, shopping, waiting, plans for what to do next.
  "unresolved": a setup or question whose result is not said in these lines.
- Rank a moment with its setup and payoff above every "game_dialogue", "routine" or "unresolved" candidate, however fluent those are. Pauses between lines are normal here and no reason to rank a complete moment lower.
- Two candidates may be cuts of one moment. Rank the one that holds both setup and payoff higher."""

second_look_note = (
    "\nThis transcript holds the parts of a gameplay video or live stream that no chosen clip uses yet. "
    "A blank line marks each place where something is left out; never select across a blank line. "
    "Look for exchanges, reactions, jokes and stories that were missed, also short ones between pauses.\n"
)


class JudgedMoment(BaseModel):
    """One candidate of a stream in the comparison. The evidence comes first so the verdict follows from it."""

    candidate_id: int = Field(description="The id of the candidate being ranked")
    setup: str = Field(default="", description="Quoted words that tell a new viewer what is going on, or empty")
    payoff: str = Field(default="", description="Quoted words where the moment lands, or empty")
    kind: Literal[
        "requested", "interaction", "reaction", "joke", "story", "game_dialogue", "routine", "unresolved"
    ] = Field(description="What kind of moment the candidate is")
    score: int = Field(description="Comparative score (0-100) relative to the other candidates", ge=0, le=100)
    stands_alone: bool = Field(default=True, description="False when a new viewer needs the rest of the video")


class MomentRanking(BaseModel):
    """Best-first ranking of a stream's candidates."""

    ranking: List[JudgedMoment] = Field(description="Every candidate, ordered from strongest to weakest clip")


class SourceKind(BaseModel):
    """What the first pass says the video is. Its own class so the answer comes before the picks."""

    source_kind: Literal["gameplay_or_stream", "other"] = Field(
        default=OTHER, description="gameplay_or_stream when somebody plays a game or talks to a live chat, else other"
    )

    @field_validator("source_kind", mode="before")
    @classmethod
    def _unknown_is_other(cls, value: Any) -> Any:
        return value if value == STREAM else OTHER


def is_stream(analyses: Sequence[Any]) -> bool:
    """Whether at least half of the analysed windows call the source gameplay or a live stream."""
    votes = [getattr(analysis, "source_kind", OTHER) == STREAM for analysis in analyses]
    return bool(votes) and 2 * sum(votes) >= len(votes)


def voices_note(transcript_lines: Iterable[Mapping[str, Any]]) -> str:
    """How much of the whole video each speaker talks: a character's one speech is not the host."""
    said: Counter[str] = Counter()
    for line in transcript_lines:
        if line.get("speaker"):
            said[str(line["speaker"])] += len(split_words(line["text"]))
    total = sum(said.values())
    if len(said) < 2 or not total:
        return ""
    shares = ", ".join(f"{name} {round(100 * count / total)}%" for name, count in said.most_common(6))
    return f"Share of all words in the video by speaker: {shares}.\n\n"


def candidate_lines(lines: Sequence[SpokenLine]) -> str:
    return "\n".join(
        f"[{int(line.at) // 60}:{int(line.at) % 60:02d}] {line.speaker + ': ' if line.speaker else ''}{line.text}"
        for line in lines
    )


def quoted_from(quote: str, text: str) -> bool:
    """Whether ``text`` says the quoted words, in their order."""
    wanted = spoken_words(quote)
    if not wanted:
        return False
    blocks = SequenceMatcher(None, wanted, spoken_words(text), autojunk=False).get_matching_blocks()
    return sum(block.size for block in blocks) / len(wanted) >= PAYOFF_QUOTED_SHARE


def makes_a_clip(moment: JudgedMoment, text: str, *, instructions: Optional[str] = None) -> bool:
    """Whether the comparison's evidence holds: a complete moment whose payoff the candidate really says."""
    if moment.kind == REQUESTED:
        return bool(instructions and instructions.strip())
    return moment.kind in STRONG_KINDS and moment.stands_alone and quoted_from(moment.payoff, text)

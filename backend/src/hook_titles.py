"""Hook titles that are true to the clip they sit on.

The highlight analysis writes a title while it picks spans out of several minutes of
transcript. The title is burned into the first seconds of the clip, where a viewer reads it
as a promise about what follows, and that pass never reads it again next to the words of
its own clip. Three things go wrong that way:

- a title that states something the clip does not say, or says the other way round;
- a title over a clip in which little is said: most of such a clip is picture the analysis
  never saw, so a headline built on its few words describes something it cannot know;
- a title that gives the clip's payoff away, seconds before it is spoken;
- a title that repeats a word the speech recognition got wrong. Its own line "says" it, so
  only the rest of the video can show it.

This module holds what code can tell about a title without reading meaning (how much of the
clip is speech, whether the title is made of the clip's words, whether it copies a later
line) and the request for one focused review of all titles by the model, which reads each
title against its own lines and keeps it, rewrites it, or says the clip should have none.
The review's answer is checked here again before a title is used. No title is better than a
wrong one: a clip without a title is still a whole clip.
"""

from __future__ import annotations

import os
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from typing import Any, Callable, List, Literal, Mapping, Optional, Sequence

from pydantic import BaseModel, Field

from .workflows.language import is_no_space, title_script_mismatch
from .workflows.prompts import TITLE_LANGUAGE_RULE

# The title is on screen for about this long (media.common.HOOK_TITLE_SECONDS).
TITLE_SECONDS = 4.0
# A clip is thin on speech when people talk through less than this share of it. On talk and
# interview clips the share sits near 0.9; on gameplay cut around scattered callouts, under 0.4.
THIN_SPEECH_SHARE = 0.45
# A line is credited with no more time than its words take at a slow speaking pace, so one
# transcript line that spans a long silence does not count as speech throughout.
SLOW_WORDS_PER_SECOND = 1.5
# Where little is said, a title has to be made of the clip's own words: at least this share of
# its content words. A reframed headline over full speech is left to the review instead.
THIN_SPEECH_MIN_SUPPORT = 0.75
# A rewritten title that is made of a later line to this share prints that line.
PRINTED_LINE_SHARE = 0.75
# A name said at least this often, and this many times as often as a near-identical word, is how the video spells it.
KNOWN_NAME_MIN_COUNT = 3
KNOWN_NAME_RATIO = 3
# This many consecutive title words found in one spoken line is a copy of that line.
COPIED_RUN_MIN_WORDS = 4
# Words this short are mostly articles and particles; they do not count for or against support.
CONTENT_WORD_MIN_LETTERS = 4
# Two inflections of one word share their beginning ("arrive", "arrival").
STEM_MIN_LETTERS = 3
REVIEW_TIMEOUT_SECONDS = 120
# Lines of one clip shown to the review. Clips are a minute at most; this only bounds the prompt.
REVIEW_MAX_LINES = 60

_WORD_RE = re.compile(r"[^\W_]+")
_LETTERS_RE = re.compile(r"[^\W\d_]+")


@dataclass(frozen=True)
class SpokenLine:
    """One transcript line of a clip, timed from the clip's first second."""

    at: float
    seconds: float
    text: str
    speaker: str = ""


@dataclass(frozen=True)
class TitledClip:
    """A clip as the title check sees it: its title, its lines and its length."""

    title: Optional[str]
    lines: tuple[SpokenLine, ...]
    seconds: float
    notes: tuple[str, ...] = ()  # facts about the title measured outside the clip, for the review

    @property
    def speech(self) -> str:
        return " ".join(line.text for line in self.lines if line.text)


@dataclass(frozen=True)
class CopiedLine:
    """Title words that one spoken line says in the same order, and when it says them."""

    words: tuple[str, ...]
    at: float


@dataclass(frozen=True)
class TitleFindings:
    thin_speech: bool
    support: float
    late_copy: Optional[CopiedLine]

    @property
    def ungrounded(self) -> bool:
        """Little is said and the title is not made of it: nothing in the clip can back it."""
        return self.thin_speech and self.support < THIN_SPEECH_MIN_SUPPORT

    @property
    def gives_away(self) -> bool:
        """Little is said and the title prints the line the viewer is waiting for.

        Such a clip has nothing else a title could be made of, so it goes without one.
        """
        return self.thin_speech and self.late_copy is not None


def review_enabled() -> bool:
    """``HOOK_TITLE_REVIEW=off`` skips the model review; the checks in code still apply."""
    return (os.getenv("HOOK_TITLE_REVIEW") or "on").strip().lower() not in {"off", "0", "false", "no"}


def clip_lines(
    transcript_lines: Sequence[Mapping[str, Any]], start_seconds: float, end_seconds: float,
    *, speakers: bool = False,
) -> tuple[SpokenLine, ...]:
    """The analysis transcript's lines inside a clip (``start_seconds``/``end_seconds``/``text``).

    ``speakers`` keeps who says each line, for sources where that changes what a line means.
    """
    lines = []
    for line in transcript_lines:
        text = str(line.get("text") or "").strip()
        line_start, line_end = float(line["start_seconds"]), float(line["end_seconds"])
        if not text or line_start < start_seconds or line_end > end_seconds:
            continue
        speaker = str(line.get("speaker") or "") if speakers else ""
        lines.append(SpokenLine(line_start - start_seconds, max(0.0, line_end - line_start), text, speaker))
    return tuple(lines)


def _fold(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "").casefold()


def spoken_words(text: str) -> List[str]:
    """Words of a text. Writing without spaces is read as overlapping pairs of characters."""
    folded = _fold(text)
    tokens = _WORD_RE.findall(folded)
    if not is_no_space(None, folded):
        return tokens
    pairs: List[str] = []
    for token in tokens:
        pairs.extend(token[i : i + 2] for i in range(max(1, len(token) - 1)))
    return pairs


def _spoken_units(text: str) -> float:
    """Roughly how many words a line holds, in any script."""
    if is_no_space(None, text):
        return sum(char.isalnum() for char in text) / 2
    return float(len(_WORD_RE.findall(text)))


def speech_share(clip: TitledClip) -> float:
    """Share of the clip that people talk through, from its lines (1.0 = all of it)."""
    if clip.seconds <= 0:
        return 0.0
    spoken = 0.0
    for line in clip.lines:
        by_pace = _spoken_units(line.text) / SLOW_WORDS_PER_SECOND
        # Line labels are whole seconds: a one-second line may read as zero seconds long.
        spoken += min(max(line.seconds, 1.0), by_pace + 0.5)
    return min(1.0, spoken / clip.seconds)


def _same_word(title_word: str, spoken_word: str) -> bool:
    if title_word == spoken_word:
        return True
    shorter = min(len(title_word), len(spoken_word))
    if shorter < STEM_MIN_LETTERS or title_word.isdigit() or spoken_word.isdigit():
        return False
    shared = 0
    for left, right in zip(title_word, spoken_word):
        if left != right:
            break
        shared += 1
    # "moving"/"move", "arrive"/"arrival": the beginning is shared and only the ending differs.
    return shared >= max(STEM_MIN_LETTERS, shorter - 2)


def title_support(title: str, speech: str) -> float:
    """Share of the title's content words that the clip says (1.0 when it has none to check)."""
    no_space = is_no_space(None, _fold(title))
    content = [
        word for word in spoken_words(title)
        if no_space or len(word) >= CONTENT_WORD_MIN_LETTERS or any(char.isdigit() for char in word)
    ]
    if not content:
        return 1.0
    spoken = set(spoken_words(speech))
    found = sum(
        word in spoken or (not no_space and any(_same_word(word, other) for other in spoken))
        for word in content
    )
    return found / len(content)


def copied_line(clip: TitledClip) -> Optional[CopiedLine]:
    """The longest run of title words that one line of the clip says word for word."""
    title_words = spoken_words(clip.title or "")
    if len(title_words) < 3:
        return None
    # A title of three words is a copy only when all three are the line.
    needed = min(COPIED_RUN_MIN_WORDS, len(title_words))
    best: Optional[CopiedLine] = None
    for line in clip.lines:
        line_words = spoken_words(line.text)
        for i in range(len(title_words)):
            for j in range(len(line_words)):
                length = 0
                while (
                    i + length < len(title_words)
                    and j + length < len(line_words)
                    and title_words[i + length] == line_words[j + length]
                ):
                    length += 1
                if length >= needed and (best is None or length > len(best.words)):
                    said_at = line.at + line.seconds * j / max(1, len(line_words))
                    best = CopiedLine(tuple(title_words[i : i + length]), said_at)
    return best


def late_copy(clip: TitledClip) -> Optional[CopiedLine]:
    """A copied line that is said after the title has left the screen.

    A title over the line being spoken at that moment only doubles it. One that prints a line
    the viewer still has to wait for gives the clip's payoff away: said at least a title's
    length after the title has gone, or after it in the last third of a short clip.
    """
    copy = copied_line(clip)
    if copy is None or copy.at < TITLE_SECONDS + 1.0:
        return None
    if copy.at >= 2 * TITLE_SECONDS or copy.at >= clip.seconds * 2 / 3:
        return copy
    return None


def printed_line(clip: TitledClip) -> bool:
    """Whether the title is little else than a line the viewer still has to wait for."""
    copy = late_copy(clip)
    return copy is not None and len(copy.words) >= PRINTED_LINE_SHARE * len(spoken_words(clip.title or ""))


def _said_late(clip: TitledClip, quote: str) -> bool:
    """Whether the clip says the quoted words, and only in lines that start once the title has left the screen."""
    wanted = " ".join(spoken_words(quote))
    if not wanted:
        return False
    at = [line.at for line in clip.lines if f" {wanted} " in f" {' '.join(spoken_words(line.text))} "]
    return bool(at) and min(at) >= TITLE_SECONDS


def _letters_apart(left: str, right: str) -> int:
    """Edit distance between two short words."""
    row = list(range(len(right) + 1))
    for i, a in enumerate(left, start=1):
        previous, row[0] = row[0], i
        for j, b in enumerate(right, start=1):
            previous, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, previous + (a != b))
    return row[-1]


class SourceNames:
    """How the whole video spells its names, to notice a slip of the speech recognition in one clip.

    A name is a word written with a capital in the middle of a sentence. Counts only; which of
    two spellings is right stays with the review.
    """

    def __init__(self, transcript_lines: Sequence[Mapping[str, Any]]):
        self.said: Counter[str] = Counter()
        self.names: dict[str, tuple[str, int]] = {}
        for line in transcript_lines:
            text = str(line.get("text") or "")
            for match in _LETTERS_RE.finditer(text):
                word = match.group()
                self.said[word.casefold()] += 1
                before = text[: match.start()].rstrip()
                if word[0].isupper() and before and before[-1] not in ".!?…":
                    self.names[word.casefold()] = (word, self.names.get(word.casefold(), (word, 0))[1] + 1)

    def doubts(self, title: str) -> tuple[str, ...]:
        """A note for each title word that is nearly, and much more rarely, a name the video uses."""
        notes = []
        for word in dict.fromkeys(_LETTERS_RE.findall(title)):
            folded = word.casefold()
            if len(folded) < CONTENT_WORD_MIN_LETTERS:
                continue
            allowed = 1 if len(folded) < 7 else 2
            for name, (spelled, count) in self.names.items():
                if (
                    count < KNOWN_NAME_MIN_COUNT or name == folded or abs(len(name) - len(folded)) > allowed
                    or name.startswith(folded) or folded.startswith(name)  # "Marie"/"Maries": an ending
                    or self.said[folded] * KNOWN_NAME_RATIO > self.said[name]
                    or _letters_apart(folded, name) > allowed
                ):
                    continue
                notes.append(
                    f'the title writes "{word}"; the whole video says that {self.said[folded]} time(s) and '
                    f'"{spelled}" {self.said[name]} times. Decide from the lines whether it was misheard.'
                )
        return tuple(notes)


def title_findings(clip: TitledClip) -> TitleFindings:
    return TitleFindings(
        thin_speech=speech_share(clip) < THIN_SPEECH_SHARE,
        support=title_support(clip.title or "", clip.speech),
        late_copy=late_copy(clip),
    )


def settle_title(clip: TitledClip) -> Optional[str]:
    """The title code alone lets through.

    None where little is said and the title is either not made of it or gives its one line away.
    """
    if not clip.title:
        return None
    findings = title_findings(clip)
    if findings.ungrounded or findings.gives_away:
        return None
    return clip.title


class ReviewedTitle(BaseModel):
    """The review's decision for one clip. The evidence comes first so the verdict follows from it."""

    clip: int = Field(description="Clip number as given in the prompt")
    evidence: str = Field(
        description="Each thing the title states, with the words of the line that says it, "
        "or 'not said' / 'said differently: ...' when no line does. One short sentence each."
    )
    payoff: str = Field(
        description="The words the clip builds up to (punchline, result, answer, reveal), quoted from its line, "
        "or an empty string when it builds up to nothing"
    )
    gives_away: bool = Field(description="Whether the given title already tells that payoff, in any words")
    misheard: List[str] = Field(
        description="Words of the given title that are probably transcription slips, as written there; empty when none"
    )
    verdict: Literal["accurate", "rewritten", "none"] = Field(
        description="accurate: keep the title. rewritten: use the new title. none: show no title."
    )
    title: str = Field(
        description="The new title when rewritten (3-9 words, plain text), else an empty string. "
        + TITLE_LANGUAGE_RULE
    )


class TitleReview(BaseModel):
    titles: List[ReviewedTitle]


title_review_system_prompt = """You check the on-screen titles of short clips cut from a longer video. A title is burned into the first seconds of its clip, so a viewer reads it as a promise about what the clip delivers. For every clip you get the title, each line spoken in the clip, and the second of the clip at which the line is said. You do not see the picture.

For each clip, first write the evidence: take the title apart into the things it states (who, does what, to or from where, how many, with what result, and anything it promises the viewer) and put next to each one the words of the line that says it. Where no line says it, write "not said". Where a line says something else, write "said differently" and quote the line. Then give the verdict that the evidence leads to:
- "accurate": every part of the title has a line that says it, the way the title says it. Most titles are accurate. A title may leave things out, pick one moment, or put a line in other words; none of that is an error. Never change a title only because you would word it differently.
- "rewritten": a part is "not said" or "said differently": the title gets a fact wrong or the wrong way round ("leaving town" when the line says they are going back to town), adds an event the lines do not contain (an argument, a fight, an escape), promises something the clip does not deliver (a reason, an answer, a result, a list), states what is shown although you only know what is said, gives away the payoff, repeats a misheard word, or is no phrase a person would say (headline shorthand with the small words missing, a topic label such as "Boss fight discussion", two thoughts pressed into one, a sentence that breaks off). Write a title that these lines support.
- "none": the lines are too few, too broken or too unclear to support an honest title. A clip without a title is better than a clip with a wrong one.

How to read the lines:
- A line said by someone in the clip is that person's claim, not a fact about the picture. "They jumped" is said; whether a jump is shown is unknown to you.
- Small words carry the meaning: "to" and "from", "into" and "out of", "before" and "after", "can" and "cannot" must match the line.
- Garbled or half-heard words are not evidence. Do not build a title on a word that only makes sense as a transcription slip.
- The lines come from speech recognition. List under "misheard" each title word that makes no sense where it stands, or that the rest of the video spells differently, although its line has it. In a rewritten title use the spelling the video supports, or leave the word out.
- "payoff" is what a viewer waits for. A title gives it away when it tells the punchline, the result, the answer or who it was, in the line's words or in others. Naming the situation or the question is fine, and so is a payoff the first line already states.
- What the whole video is about is given for names and context only. It is no evidence for what a clip says.
- A clip marked as mostly without speech is mostly picture you have not seen. Its title may only use what its few lines plainly say; if they say too little, answer "none".
- A note under a clip is a measured fact about its title. A title that prints a later line word for word is rewritten so that it points at that line without printing it.

A rewritten title:
- 3-9 words, sentence case, plain text (no quotes, hashtags or emojis), numbers exactly as spoken.
- Is one natural phrase, the way somebody would say it to a friend, and as short as that allows.
- Names the situation and leaves the payoff to the clip.
- Stays as close to the old title as the lines allow: correct the part that is wrong and keep what is specific and true. Never trade a specific title for a general one.
- {title_language_rule}

Return valid JSON only: {{"titles": [{{"clip": 1, "evidence": "...", "payoff": "...", "gives_away": false, "misheard": [], "verdict": "accurate", "title": ""}}]}} with one entry per clip, in the order given. "title" is the new title for "rewritten" and an empty string otherwise."""


def build_title_review_system_prompt() -> str:
    return title_review_system_prompt.format(title_language_rule=TITLE_LANGUAGE_RULE)


def _clock(seconds: float) -> str:
    whole = max(0, int(seconds))
    return f"{whole // 60}:{whole % 60:02d}"


def build_title_review_prompt(
    clips: Sequence[TitledClip], instructions: Optional[str] = None, *, about: Optional[str] = None
) -> str:
    """The clips whose titles go to the review: title, timed lines and what code measured.

    ``about`` says what the whole video is about, so a misheard name can be told from a real one.
    """
    blocks = []
    for number, clip in enumerate(clips, start=1):
        findings = title_findings(clip)
        share = round(speech_share(clip) * 100)
        header = f"CLIP {number} ({round(clip.seconds)} seconds long, people speak through about {share}% of it"
        header += "; mostly without speech)" if findings.thin_speech else ")"
        lines = [
            f"[{_clock(line.at)}] {line.speaker + ': ' if line.speaker else ''}{line.text}"
            for line in clip.lines[:REVIEW_MAX_LINES]
        ]
        block = [header, f"TITLE: {clip.title}", "LINES:", *lines]
        if findings.late_copy is not None:
            block.append(
                f'NOTE: the title prints "{" ".join(findings.late_copy.words)}" word for word; the clip says '
                f"it at {_clock(findings.late_copy.at)}, after the title has left the screen. "
                'It cannot stay as it is: answer "rewritten" or "none".'
            )
        block.extend(f"NOTE: {note}" for note in clip.notes)
        blocks.append("\n".join(block))
    context = f"ABOUT THE WHOLE VIDEO (names and context only): {about.strip()}\n\n" if about and about.strip() else ""
    prompt = "Check these clip titles.\n\n" + context + "\n\n".join(blocks)
    if instructions and instructions.strip():
        prompt += (
            "\n\nThe creator asked for this when the clips were made. Keep to it in a rewritten title "
            "wherever accuracy allows:\n" + instructions.strip()
        )
    return prompt


def _repeats(title: str, misheard: Sequence[str]) -> bool:
    """Whether the title still holds one of the misheard words (or phrases)."""
    said = f" {' '.join(spoken_words(title))} "
    return any(phrase and f" {phrase} " in said for phrase in (" ".join(spoken_words(word)) for word in misheard))


def apply_title_review(
    clips: Sequence[TitledClip],
    review: TitleReview,
    sanitize: Callable[[Optional[str], Optional[str]], Optional[str]],
) -> List[Optional[str]]:
    """Titles after the review, one per clip. ``sanitize(raw, source_text)`` cleans a new title.

    The review's own wording is held to the same checks as the title it replaces: a rewrite in
    another script, one over thin speech that is not made of the clip's words, one that prints a
    line still to come, or one that keeps a misheard word shows no title. So does a title the
    review calls accurate while its own evidence says it is misheard or tells a payoff that the
    clip says later. A clip the review left out keeps its title.
    """
    decisions = {entry.clip: entry for entry in review.titles}
    titles: List[Optional[str]] = []
    for number, clip in enumerate(clips, start=1):
        decision = decisions.get(number)
        if decision is None:
            titles.append(clip.title)
            continue
        if decision.verdict == "accurate":
            spoiled = decision.gives_away and _said_late(clip, decision.payoff)
            titles.append(None if spoiled or _repeats(clip.title or "", decision.misheard) else clip.title)
            continue
        if decision.verdict == "none":
            titles.append(None)
            continue
        rewritten = sanitize(decision.title, clip.speech)
        if not rewritten or title_script_mismatch(rewritten, clip.speech):
            titles.append(None)
            continue
        new = TitledClip(rewritten, clip.lines, clip.seconds)
        titles.append(None if printed_line(new) or _repeats(rewritten, decision.misheard) else settle_title(new))
    return titles

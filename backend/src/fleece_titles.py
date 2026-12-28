"""The title review of a clip with Fleece's graphics.

``hook_titles`` holds each title against the lines of its clip and keeps the ones that are true. A title that is true but only
reports what happens ("The owner reveals what the cellar really is") stops nobody, so for these clips the same call also writes a
better one from the clip's own strongest fact. What code can tell about a title stays in ``hook_titles``.
"""

from __future__ import annotations

from typing import Callable, List, Literal, Optional, Sequence

from pydantic import BaseModel, Field

from .hook_titles import TitledClip, settle_title
from .hook_titles import build_title_review_prompt as _check_prompt
from .workflows.language import title_script_mismatch
from .workflows.prompts import TITLE_LANGUAGE_RULE


class ReviewedTitle(BaseModel):
    """The review's decision for one clip. The evidence comes first so the verdict follows from it."""

    clip: int = Field(description="Clip number as given in the prompt")
    evidence: str = Field(
        description="Each thing the title states, with the words of the line that says it, "
        "or 'not said' / 'said differently: ...' when no line does. One short sentence each."
    )
    moment: str = Field(
        description="What somebody who watched this clip would tell a friend about it, in one plain sentence"
    )
    options: List[str] = Field(
        description="Three different new titles for the clip, each from another side of that moment. " + TITLE_LANGUAGE_RULE
    )
    risk: str = Field(
        description="For the best option: what a stranger could wrongly take it to mean, and whether it already "
        "tells the ending. 'nothing' when neither. One short sentence."
    )
    verdict: Literal["show", "none"] = Field(description="show: put the title on the clip. none: show no title.")
    title: str = Field(
        description="The title to show (3-8 words, plain text), else an empty string. " + TITLE_LANGUAGE_RULE
    )


class TitleReview(BaseModel):
    titles: List[ReviewedTitle]


title_review_system_prompt = """You write the on-screen titles of short clips cut from a longer video. A title is burned into the first seconds of its clip. A stranger who is scrolling reads it in one glance and decides whether to stay; then the clip has to deliver what it said. So a title has to be true, and it has to be worth stopping for. For every clip you get a first title, each line spoken in the clip, and the second of the clip at which the line is said. You do not see the picture.

FIRST, IS IT TRUE?
For each clip, first write the evidence: take the first title apart into the things it states (who, does what, to or from where, how many, with what result, and anything it promises the viewer) and put next to each one the words of the line that says it. Where no line says it, write "not said". Where a line says something else, write "said differently" and quote the line. A title that is wrong, the wrong way round, promises something the clip does not deliver (a reason, an answer, a list), or breaks off in the middle is never shown.
- A line said by someone in the clip is that person's claim, not a fact about the picture. "They jumped" is said; whether a jump is shown is unknown to you.
- Small words carry the meaning: "to" and "from", "into" and "out of", "before" and "after", "can" and "cannot" must match the line.
- Garbled or half-heard words are not evidence. Do not build a title on a word that only makes sense as a transcription slip.
- A clip marked as mostly without speech is mostly picture you have not seen. Its title may only use what its few lines plainly say.
- A note under a clip is a measured fact about its title. A title that prints a later line word for word is replaced by one that points at that line without printing it.

THEN, WOULD IT STOP ANYONE?
Write down the moment: what somebody who watched the clip would tell a friend. Usually one odd fact, one confession, one stake or one number is what makes it worth telling. Then write three options that open on that moment, and pick the one that would make a stranger stop. Name its risk: if it could be taken to mean something the clip does not say, or it tells the ending that the clip builds up to, repair it or take the next best one. Do not retreat to a duller title when the risk is small. The first title was written in passing; it wins only when it is true, breaks none of the rules below and is stronger than all three.
What works:
- The concrete thing itself, said the way people talk: "She sold her car for a parrot", "There's a door behind my fridge", "Day two and he misses his bed", "We built the bridge backwards", "I'd never buy a house again".
- A gap: the viewer learns enough to care and has to watch for the rest. Name the strange situation and leave out how it ends or why.
- When one person tells it, their own voice is often strongest ("I ...", "We ..."). It is read as a quote, so it is one: their own words from one line, shortened at most, never a paraphrase that makes them say or admit something else. Naming a famous person helps when a line or the old title shows who speaks.
- The last words carry the weight. End on the surprising one, never on "is", "it", "him" or "that".
What is silly, and never shown:
- Reporting on the clip instead of saying it: "X reveals ...", "X admits ...", "X explains ...", "X challenges ...", "X surprises ...", "X reacts to ...", "The moment when ...", "Why X did Y" without the why in the clip.
- Bait without content: "really", "actually", "shocking", "insane", "you won't believe", "the truth about", "what happened next", and a teaser that names nothing ("then the phone rang").
- Names, acronyms and characters a stranger does not know, when a plain word says more: "my landlord's cellar", not "Gordon's cellar", and "he" or "his friend", not the first name of somebody in the video. Famous people, companies and games may stay.
- Headline shorthand with the small words missing ("Bakers warned no flour left, now prices up"), two thoughts pressed into one title, and a label for a topic ("The importance of sleep").
- Praise instead of the thing praised ("Both books were unbelievable", "The best trip ever").
- Making it bigger than it is. If the lines say "maybe 80 dogs", the title does not say "80 dogs" as a fact.

THE NEW TITLE
- 3-8 words, one thought, a whole phrase that reads right on its own. Sentence case, plain text (no quotes, hashtags or emojis), numbers exactly as spoken, with their sign ($, %).
- Every word of it is backed by the lines. When only a plain title is honest, the plain title wins.
- {title_language_rule}
- "none" when the lines are too few, too broken or too unclear to support an honest title. A clip without a title is better than a clip with a wrong one.

Return valid JSON only: {{"titles": [{{"clip": 1, "evidence": "...", "moment": "...", "options": ["...", "...", "..."], "risk": "...", "verdict": "show", "title": "..."}}]}} with one entry per clip, in the order given. "title" is an empty string for "none"."""


def build_title_review_system_prompt() -> str:
    return title_review_system_prompt.format(title_language_rule=TITLE_LANGUAGE_RULE)


def build_title_review_prompt(clips: Sequence[TitledClip], instructions: Optional[str] = None) -> str:
    """``hook_titles.build_title_review_prompt`` in the words of this review."""
    prompt = _check_prompt(clips, instructions)
    prompt = prompt.replace("Check these clip titles.", "Check these clip titles and write better ones.", 1)
    return prompt.replace('It cannot stay as it is: answer "rewritten" or "none".', "It cannot stay as it is.")


def apply_title_review(
    clips: Sequence[TitledClip],
    review: TitleReview,
    sanitize: Callable[[Optional[str], Optional[str]], Optional[str]],
) -> List[Optional[str]]:
    """Titles after the review, one per clip, held to the same checks as the titles they replace (``hook_titles.apply_title_review``).

    A clip the review left out keeps its title, and so does one whose title it chose again.
    """
    decisions = {entry.clip: entry for entry in review.titles}
    titles: List[Optional[str]] = []
    for number, clip in enumerate(clips, start=1):
        decision = decisions.get(number)
        if decision is None or (decision.verdict == "show" and decision.title.strip() == (clip.title or "")):
            titles.append(clip.title)
            continue
        if decision.verdict == "none":
            titles.append(None)
            continue
        rewritten = sanitize(decision.title, clip.speech)
        if not rewritten or title_script_mismatch(rewritten, clip.speech):
            titles.append(None)
            continue
        titles.append(settle_title(TitledClip(rewritten, clip.lines, clip.seconds)))
    return titles

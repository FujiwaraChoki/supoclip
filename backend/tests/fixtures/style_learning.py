"""Sightings and observations of made-up clips, and a stand-in for the Anthropic client."""

from types import SimpleNamespace

from src.style_learning.observe import Sighting

BIG = {"font": "Anton", "case": "upper", "size": 100, "color": "#FFFFFF", "highlight": "spoken", "highlight_style": "color",
       "highlight_color": "#22E06B", "background": None, "background_opacity": 1.0, "outline": 8, "outline_color": "#000000",
       "shadow": False, "position": 0.72, "max_words": 3}
QUIET = {**BIG, "font": "Instrument Serif", "case": "lower", "size": 56, "color": "#FFF1D6", "highlight": "none",
         "outline": 0, "shadow": True, "position": 0.8, "max_words": 6}
CARD = {"style": "card", "font": "Inter", "case": "as_spoken", "size": 60, "color": "#000000", "background": "#FFFFFF",
        "accent": None, "position": 0.15, "stay": False}
REMARKS = {"first": "Something new.", "again": "This again.", "third": "That's a style.", "alone": "Like none of the others."}


def observed(captions=BIG, title=None, **changes):
    return {"captions": captions, "title": title, "framing": "fills", "pace": "normal", "summary": "", "beyond": [],
            "remarks": REMARKS, "length_seconds": 20.0, "cuts_per_minute": 12.0, "pauses_per_minute": 5.0,
            "longest_pause": 0.5, **changes}


def sighting(captions=None, title=None, **changes):
    text = {"shown": False, "frame": 1, "left": 0, "top": 0, "right": 0, "bottom": 0, "text": "", "font": "Inter",
            "letters": "as_spoken", "color": "#FFFFFF"}
    return Sighting.model_validate({
        "captions": {**text, "highlight": "none", "highlight_style": "color", "highlight_color": "#FFFFFF", "box": "none",
                     "box_color": "", "outline": "none", "outline_color": "", "shadow": False, "words_at_once": 3,
                     **(captions or {})},
        "title": {**text, "look": "plain", "card_color": "", "accent_color": "", "on_last_frame": False, **(title or {})},
        "framing": "fills", "pace": "normal", "summary": "", "beyond": [], "remarks": REMARKS, **changes})


class FakeClaude:
    """``client.beta.messages.parse`` answering with ``answer(kwargs)``: a parsed output, a stop reason or an exception."""

    def __init__(self, answer):
        self.answer, self.asked = answer, []
        self.beta = SimpleNamespace(messages=self)

    async def parse(self, **kwargs):
        self.asked.append(kwargs)
        answer = self.answer(kwargs)
        if isinstance(answer, Exception):
            raise answer
        stopped = isinstance(answer, str)
        return SimpleNamespace(stop_reason=answer if stopped else "end_turn", parsed_output=None if stopped else answer,
                               usage=SimpleNamespace(input_tokens=1000, output_tokens=100))

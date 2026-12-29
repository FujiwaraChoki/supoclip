"""Asking Claude for one checked answer, and what a run of them cost."""

from __future__ import annotations

import logging
from typing import Any, Optional, TypeVar

from pydantic import BaseModel, ValidationError

from ..config import get_config
from .contracts import LEARNER_MODEL

logger = logging.getLogger(__name__)

MAX_TOKENS = 8000
# Dollars for a million tokens of LEARNER_MODEL: read, written to the cache, read from it, answered.
PRICES = {"input_tokens": 2.0, "cache_creation_input_tokens": 2.5, "cache_read_input_tokens": 0.1, "output_tokens": 10.0}
LANGUAGES = {"en": "English", "es": "Spanish", "pt": "Brazilian Portuguese", "de": "German (address the person as du)",
             "zh": "Simplified Chinese", "id": "Indonesian"}

Answer = TypeVar("Answer", bound=BaseModel)


class LearnerError(Exception):
    """The learner can't answer. ``code`` is ``learner_unavailable`` (try again later) or ``not_possible``."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def language(locale: str) -> str:
    return LANGUAGES.get(locale.split("-")[0].lower(), "English")


def _client(timeout: float, retries: int) -> Any:
    import anthropic

    key = get_config().anthropic_api_key
    if not key:
        raise LearnerError("learner_unavailable", "No Anthropic API key is configured.")
    return anthropic.AsyncAnthropic(api_key=key, timeout=timeout, max_retries=retries)


class Claude:
    """The client of one run. It adds up what its calls used."""

    def __init__(self, timeout: float = 90, retries: int = 3) -> None:
        self.client = _client(timeout, retries)
        self.calls = 0
        self.tokens = dict.fromkeys(PRICES, 0)

    @property
    def cost(self) -> float:
        return sum(self.tokens[kind] * price for kind, price in PRICES.items()) / 1_000_000

    def spent(self) -> str:
        read = sum(count for kind, count in self.tokens.items() if kind != "output_tokens")
        return f"{self.calls} calls, {read} tokens in, {self.tokens['output_tokens']} out, ${self.cost:.4f}"

    async def ask(self, system: str, content: Any, answer: type[Answer], *, effort: str) -> Answer:
        """``not_possible`` when this one request has no usable answer, ``learner_unavailable`` when none would."""
        # Now and then an answer doesn't fit its schema, and asking once more usually does it.
        for _ in range(2):
            found = await self._ask(system, content, answer, effort)
            if found is not None:
                return found
        raise LearnerError("not_possible", "Claude's answer was incomplete.")

    async def _ask(self, system: str, content: Any, answer: type[Answer], effort: str) -> Optional[Answer]:
        """One request. None when the answer doesn't fit the schema."""
        import anthropic

        try:
            response = await self.client.beta.messages.parse(
                model=LEARNER_MODEL,
                max_tokens=MAX_TOKENS,
                system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                messages=[{"role": "user", "content": content}],
                output_format=answer,
                output_config={"effort": effort},
                # A request the safety classifiers decline is answered by the fallback model instead of failing.
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except anthropic.APIConnectionError:
            raise LearnerError("learner_unavailable", "Claude can't be reached.") from None
        except anthropic.APIStatusError as exc:
            logger.warning("Style learning request failed with HTTP %s", exc.status_code)
            # An empty account is a 400 as well, and no other clip would fare better.
            this_request = exc.status_code in (400, 413, 422) and not any(
                word in str(exc.message).lower() for word in ("credit", "billing", "usage limit"))
            raise LearnerError("not_possible" if this_request else "learner_unavailable",
                               f"Claude answered with HTTP {exc.status_code}.") from None
        except ValidationError:     # the SDK parses an answer that was cut off as well
            return None
        self.calls += 1
        for kind in PRICES:
            self.tokens[kind] += getattr(response.usage, kind, None) or 0
        if response.stop_reason == "refusal":
            raise LearnerError("not_possible", "Claude declined the request.")
        # "schema_enforcement_failed" (Sonnet 5.6) and "max_tokens" can come with an answer that only looks whole.
        return response.parsed_output if response.stop_reason == "end_turn" else None

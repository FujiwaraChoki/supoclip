"""One question to an OpenAI model that sees pictures, answered in JSON.

A model with a maker in its name (``maker/model``) is asked at OpenRouter: only the optional critic that watches films is one."""

from __future__ import annotations

import base64
import hashlib
import json
import threading
import time
from collections import OrderedDict
from typing import Any, Mapping, Optional, Sequence

import httpx

OPENAI = "https://api.openai.com/v1"
OPENROUTER = "https://openrouter.ai/api/v1"
TIMEOUT_SECONDS = 100.0
REMEMBERED = 64
TRIES = 2
BUSY, BUSY_TRIES = (429, 500, 502, 503, 504), 5     # many clips ask at the same time: then it is worth waiting
RETRY_AFTER = 2.0
ANSWER_TOKENS = 16_000
# Dollars for a million tokens: read, read again from the cache, written. For the log.
PRICES = {"gpt-6-luna": (0.10, 0.01, 0.50)}

_lock = threading.Lock()
_answers: "OrderedDict[str, dict]" = OrderedDict()


class Film(bytes):
    """A short MP4 as a part of a question, for a model that takes video with its sound."""


def _part(part: Any) -> dict[str, Any]:
    if isinstance(part, Film):
        return {"type": "video_url", "video_url": {"url": "data:video/mp4;base64," + base64.b64encode(part).decode()}}
    if isinstance(part, bytes):
        return {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(part).decode()}}
    return {"type": "text", "text": part}


def dollars(model: str, read: int, written: int, cached: int = 0) -> Optional[float]:
    """What an answer cost. None for a model without a known price."""
    if model not in PRICES:
        return None
    fresh, again, out = PRICES[model]
    return ((read - cached) * fresh + cached * again + written * out) / 1e6


def _request(system: str, content: list[dict[str, Any]], schema: Mapping[str, Any], model: str, effort: str) -> tuple[str, dict[str, Any]]:
    asked = {
        "model": model, "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}],
        "response_format": {"type": "json_schema", "json_schema": {"name": "answer", "strict": True, "schema": schema}},
    }
    if "/" in model:
        return OPENROUTER, {**asked, "max_tokens": ANSWER_TOKENS, "reasoning": {"effort": effort, "exclude": True},
                            "provider": {"data_collection": "deny", "require_parameters": True}, "usage": {"include": True}}
    return OPENAI, {**asked, "max_completion_tokens": ANSWER_TOKENS, "reasoning_effort": "low" if effort == "minimal" else effort, "store": False}


def _spent(model: str, usage: Mapping[str, Any]) -> Optional[float]:
    if isinstance(usage.get("cost"), (int, float)):
        return usage["cost"]
    cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
    return dollars(model, usage.get("prompt_tokens") or 0, usage.get("completion_tokens") or 0, cached)


def _worth_waiting(exc: Exception, tries: int) -> bool:
    answer = getattr(exc, "response", None)
    if getattr(answer, "status_code", None) not in BUSY or "insufficient_quota" in answer.text:
        return tries < TRIES
    return tries < BUSY_TRIES


def ask(system: str, parts: Sequence[Any], schema: Mapping[str, Any], key: str, model: str, *, effort: str = "low") -> dict:
    """The model's answer to ``parts``: texts, JPEG pictures and films, in order. ``cost`` is what it cost, in dollars.

    The same question is asked once. Raises when there is no usable answer after a second try, or a fifth while the provider is busy.
    """
    digest = hashlib.sha256(f"{model} {effort} {system}".encode())
    for part in parts:
        digest.update(part if isinstance(part, bytes) else part.encode())
    known = digest.hexdigest()
    with _lock:
        if known in _answers:
            _answers.move_to_end(known)
            return _answers[known]
    content = [_part(part) for part in parts]
    where, request = _request(system, content, schema, model, effort)
    tries = 0
    while True:
        tries += 1
        try:
            answer = httpx.post(f"{where}/chat/completions", headers={"Authorization": f"Bearer {key}"}, timeout=TIMEOUT_SECONDS, json=request)
            answer.raise_for_status()
            body = answer.json()
            result = json.loads(body["choices"][0]["message"]["content"])
            break
        except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as exc:
            if not _worth_waiting(exc, tries):
                raise
            time.sleep(RETRY_AFTER * 2 ** (tries - 1))
    result["cost"] = _spent(model, body.get("usage") or {})
    with _lock:
        _answers[known] = result
        while len(_answers) > REMEMBERED:
            _answers.popitem(last=False)
    return result

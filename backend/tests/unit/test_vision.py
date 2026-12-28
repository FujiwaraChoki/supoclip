"""One question to a model that sees pictures (``media/vision.py``)."""

from __future__ import annotations

import json

import httpx
import pytest

from src.media import vision


@pytest.fixture
def posted(monkeypatch):
    sent, replies = [], []

    def post(url, **options):
        sent.append({**options["json"], "url": url})
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, int):
            return httpx.Response(reply, json={}, request=httpx.Request("POST", url))
        return httpx.Response(200, json=reply, request=httpx.Request("POST", url))

    monkeypatch.setattr(vision.httpx, "post", post)
    monkeypatch.setattr(vision, "RETRY_AFTER", 0)
    vision._answers.clear()
    return sent, replies


def reply(**answer):
    return {"choices": [{"message": {"content": json.dumps(answer)}}], "usage": {"cost": 0.002}}


def test_pictures_and_texts_keep_their_order_and_the_same_question_is_paid_once(posted):
    sent, replies = posted
    replies += [reply(box=1)]
    for _ in range(2):
        assert vision.ask("s", ["Frame 1", b"jpeg"], {}, "k", "m") == {"box": 1, "cost": 0.002}
    assert len(sent) == 1 and [part["type"] for part in sent[0]["messages"][1]["content"]] == ["text", "image_url"]
    assert sent[0]["url"].startswith("https://api.openai.com/") and sent[0]["store"] is False


def test_what_an_answer_cost_is_counted_from_its_tokens(posted):
    _, replies = posted
    replies += [{**reply(box=1), "usage": {"prompt_tokens": 1_000_000, "completion_tokens": 100_000, "prompt_tokens_details": {"cached_tokens": 500_000}}}]
    assert vision.ask("s", ["a"], {}, "k", "gpt-6-luna")["cost"] == pytest.approx(0.05 + 0.005 + 0.05)


def test_one_bad_answer_is_forgiven_and_two_are_not(posted):
    sent, replies = posted
    replies += [httpx.ReadTimeout("slow"), reply(box=2)]
    assert vision.ask("s", ["a"], {}, "k", "m")["box"] == 2
    replies += [{"choices": []}, httpx.ConnectError("gone")]
    with pytest.raises(httpx.ConnectError):
        vision.ask("s", ["b"], {}, "k", "m")


def test_a_busy_provider_is_waited_for(posted):
    sent, replies = posted
    replies += [429, 503, 429, reply(box=1)]
    assert vision.ask("s", ["a"], {}, "k", "m")["box"] == 1 and len(sent) == 4
    replies += [401, 401]
    with pytest.raises(httpx.HTTPStatusError):
        vision.ask("s", ["b"], {}, "k", "m")
    assert len(sent) == 6


def test_a_film_goes_as_a_film_and_only_to_a_router(posted):
    sent, replies = posted
    replies += [reply(overall=6)]
    vision.ask("s", [vision.Film(b"mp4"), "Judge it."], {}, "k", "maker/m")
    assert sent[0]["url"].startswith("https://openrouter.ai/") and sent[0]["provider"]["data_collection"] == "deny"
    film, text = sent[0]["messages"][1]["content"]
    assert film["type"] == "video_url" and film["video_url"]["url"].startswith("data:video/mp4;base64,") and text["type"] == "text"

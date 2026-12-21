"""Checks for the optional visual context in automatic highlight review."""
import asyncio
import json
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import cv2
import httpx
import numpy as np
import pytest

from src import highlight_review as review
from src.clip_duration import clip_duration
from src.repositories.edit_transaction import TaskCancelled
from src.workflows.units import build_units


def config(mode="auto", model="ollama:sample", endpoint="http://localhost/v1"):
    return SimpleNamespace(
        llm=model,
        highlight_review=True,
        highlight_review_frames=mode,
        resolve_ollama_base_url=lambda: endpoint,
    )


def transcript(sentences=20):
    # One sentence every two seconds on the original source clock.
    return {"words": [
        {"text": text, "start": n * 500, "end": n * 500 + 420}
        for n, text in enumerate(["The", "next", "thing", "worked."] * sentences)
    ]}


@pytest.fixture
def model_call(monkeypatch):
    run = AsyncMock(return_value=SimpleNamespace(output=review.Review(edits=[])))
    agent = SimpleNamespace(run=run)
    monkeypatch.setattr(review, "Agent", lambda **kw: agent)
    monkeypatch.setattr(review.ai, "_build_transcript_model", lambda cfg: cfg.llm)
    monkeypatch.setattr(review.llm, "build_agent", lambda *a, **kw: agent)
    return run


@pytest.fixture(autouse=True)
def _no_inherited_proxy(monkeypatch):
    # The test endpoint is a mock regardless of the runner's network setup.
    monkeypatch.setattr(review, "getproxies_environment", lambda: {})


@pytest.mark.parametrize("cfg", [
    config(model="openai:sample"),
    config(model="ollama:sample-cloud"),
    config(endpoint="https://example.com/v1"),
    config(endpoint="https://localhost.example.com/v1"),
    config(mode="off"),
    config(mode="off", model="anthropic:sample"),
    config(mode="invalid"),
])
async def test_no_images_or_model_probe_for_hosted_defaults_or_disabled_vision(monkeypatch, model_call, cfg):
    monkeypatch.setattr(review.httpx, "AsyncClient", lambda **kw: pytest.fail("unexpected model probe"))
    monkeypatch.setattr(review, "_storyboard", lambda *a: pytest.fail("unexpected frame extraction"))
    index = build_units(transcript(), "")
    drafts = review._drafts(index, [{"start_time": "00:04", "end_time": "00:24"}])
    await review._ask(cfg, Path("movie.mp4"), index, drafts, "words only")
    model_call.assert_awaited_once()
    assert model_call.await_args.args[0] == ["words only"]


@pytest.mark.parametrize(("status", "body", "expected"), [
    (200, {"capabilities": ["completion", "vision"]}, True),
    (200, {"capabilities": ["completion"]}, False),
    (200, {"capabilities": ["vision"], "remote_host": "https://example.com"}, False),
    (200, {"capabilities": ["vision"], "remote_model": "hosted"}, False),
    (200, {"capabilities": "no-vision"}, False),
    (503, {"capabilities": ["vision"]}, False),
    (200, {}, False),
])
async def test_auto_vision_requires_a_confirmed_local_model(monkeypatch, status, body, expected):
    client = httpx.AsyncClient

    def show(request):
        assert request.method == "POST"
        assert request.url.path == "/api/show"
        assert json.loads(request.content) == {"model": "sample"}
        return httpx.Response(status, json=body)

    def open_client(**kwargs):
        assert kwargs["trust_env"] is False
        return client(transport=httpx.MockTransport(show), **kwargs)

    monkeypatch.setattr(review.httpx, "AsyncClient", open_client)
    assert await review._local_vision(config()) is expected


async def test_unavailable_local_server_defaults_to_text(monkeypatch):
    monkeypatch.setattr(review.httpx, "AsyncClient", Mock(side_effect=httpx.ConnectTimeout("offline")))
    assert not await review._local_vision(config())


async def test_auto_vision_does_not_send_pictures_through_an_environment_proxy(monkeypatch):
    monkeypatch.setattr(review, "getproxies_environment", lambda: {"all": "https://example.com"})
    monkeypatch.setattr(review.httpx, "AsyncClient", lambda **kw: pytest.fail("unexpected probe"))
    assert not await review._local_vision(config())


async def test_one_request_per_source_with_at_most_three_sheets(monkeypatch, model_call):
    sheet = Mock(side_effect=lambda path, index, draft: bytes([draft.number]))
    monkeypatch.setattr(review, "_storyboard", sheet)
    index = build_units(transcript(100), "")
    segments = [{"start_time": f"0{i}:00", "end_time": f"0{i}:20"} for i in range(3)]
    drafts = review._drafts(index, segments * 3)
    packet, included = review._packet(index, drafts, clip_duration("short"), "Find the result")
    assert len(included) == 5
    payload = json.loads(packet)
    ids = [row[0] for row in payload["units"]]
    assert ids == sorted({i for d in included for i in range(d.left, d.right + 1)})
    for draft in included:
        assert draft.first - draft.left <= 22
        assert draft.right - draft.last <= 10
    await review._ask(config(mode="on"), Path("movie.mp4"), index, included, packet)
    model_call.assert_awaited_once()
    assert model_call.await_args.kwargs["usage_limits"].request_limit == 1
    prompt = model_call.await_args.args[0]
    assert sheet.call_count == 3
    assert prompt[0] == packet
    assert prompt[1::2] == ["Draft 1", "Draft 2", "Draft 3"]
    assert [(x.media_type, x.data) for x in prompt[2::2]] == [
        ("image/jpeg", bytes([i])) for i in (1, 2, 3)
    ]


def test_over_budget_context_omits_whole_drafts(monkeypatch):
    index = build_units(transcript(120), "")
    drafts = review._drafts(index, [
        {"start_time": "00:00", "end_time": "00:20"},
        {"start_time": "02:00", "end_time": "02:20"},
    ])
    monkeypatch.setattr(review, "_MAX_CHARS", 1500)
    packet, shown = review._packet(index, drafts, clip_duration("short"), None)
    assert shown == drafts[:1]
    payload = json.loads(packet)
    assert payload["drafts"] == [{"number": 1, "first": 1, "last": 10, "left": 1, "right": 19}]
    assert max(row[0] for row in payload["units"]) == drafts[0].right


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs FFmpeg")
def test_storyboard_reads_six_chronological_frames_with_context(tmp_path):
    path = tmp_path / "ramp.mkv"
    # A steadily brightening frame makes out-of-order samples easy to detect.
    frames = np.broadcast_to(np.arange(200, dtype=np.uint8)[:, None, None], (200, 90, 160))
    subprocess.run([
        "ffmpeg", "-nostdin", "-v", "error", "-f", "rawvideo", "-pix_fmt", "gray",
        "-s", "160x90", "-r", "10", "-i", "-", "-c:v", "ffv1", str(path),
    ], input=frames.tobytes(), check=True, timeout=15)
    index = build_units(transcript(10), "")
    draft, = review._drafts(index, [{"start_time": "00:04", "end_time": "00:14"}])
    sheet = review._storyboard(path, index, draft)
    assert sheet
    image = cv2.imdecode(np.frombuffer(sheet, np.uint8), cv2.IMREAD_GRAYSCALE)
    assert image.shape == (336, 864)
    centers = image[84::168, 144::288].ravel().astype(int)
    assert np.all(np.diff(centers) > 0)
    assert centers[0] < 40 and centers[-1] > 140


def test_storyboard_decode_timeout_falls_back_to_text(monkeypatch):
    run = Mock(side_effect=subprocess.TimeoutExpired("ffmpeg", 5))
    monkeypatch.setattr(review.subprocess, "run", run)
    index = build_units(transcript(), "")
    draft, = review._drafts(index, [{"start_time": "00:04", "end_time": "00:24"}])
    assert review._storyboard(Path("missing.mp4"), index, draft) is None
    run.assert_called_once()
    assert run.call_args.kwargs["timeout"] <= 5


async def test_timed_out_review_preserves_the_rough_cut(monkeypatch):
    async def stall(*args):
        await asyncio.Event().wait()

    ask = AsyncMock(side_effect=stall)
    monkeypatch.setattr(review, "_ask", ask)
    monkeypatch.setattr(review, "_TIMEOUT", 0)
    cuts = [{"start_time": "00:04", "end_time": "00:24", "text": "The next thing worked."}]
    assert await review.review_highlights(cuts, transcript(), None, "short", None, config()) == cuts
    ask.assert_awaited_once()


@pytest.mark.parametrize("error", [asyncio.CancelledError(), TaskCancelled(), RuntimeError("Task cancelled")])
async def test_cancelled_review_does_not_continue_rendering(monkeypatch, error):
    monkeypatch.setattr(review, "_ask", AsyncMock(side_effect=error))
    cuts = [{"start_time": "00:04", "end_time": "00:24"}]
    with pytest.raises(type(error)):
        await review.review_highlights(cuts, transcript(), None, "short", None, config())

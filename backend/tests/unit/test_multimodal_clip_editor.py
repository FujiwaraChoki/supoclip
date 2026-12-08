"""Unit tests for the multimodal clip editor (Qwen4-35B-A3B integration)."""

from __future__ import annotations

import json
import pytest

from src.media.multimodal_clip_editor import (
    MultimodalClipVerdict,
    build_multimodal_clip_prompt,
    multimodal_clip_editor_enabled,
    parse_multimodal_verdict,
)


def test_multimodal_editor_env_toggle(monkeypatch):
    monkeypatch.delenv("MULTIMODAL_CLIP_MODEL_URL", raising=False)
    assert multimodal_clip_editor_enabled() is False
    monkeypatch.setenv("MULTIMODAL_CLIP_MODEL_URL", "http://127.0.0.1:8089")
    assert multimodal_clip_editor_enabled() is True


def test_build_multimodal_prompt_includes_energy_and_keyframes():
    prompt = build_multimodal_clip_prompt(
        title="How the kernel broke",
        about="Live demo bug",
        opening=[
            {"id": 1, "text": "Look at this graph.", "in_clip": False, "energy": 0.42},
            {"id": 2, "text": "And then it crashed.", "in_clip": True, "energy": 0.88},
        ],
        closing=[
            {"id": 4, "text": "Wait for the reboot.", "in_clip": True, "energy": 0.61},
            {"id": 5, "text": "Zero errors now!", "in_clip": False, "energy": 0.95},
        ],
        first_id=2,
        last_id=4,
        keyframe_times=[10.2, 18.5, 27.1, 34.8],
        mean_energy=0.68,
        peak_energy=0.95,
    )
    assert "10.2s, 18.5s, 27.1s, 34.8s" in prompt
    assert "[energy=0.88]" in prompt
    assert "#2 (in clip)" in prompt
    assert "#5 " in prompt


def test_parse_multimodal_verdict_strips_think_and_validates_bounds():
    raw = (
        "<think>Sentence 2 starts with 'And then' which needs sentence 1. "
        "Sentence 5 delivers the visual payoff.</think>\n"
        + json.dumps({
            "opening_problem": "continues_earlier_point",
            "closing_problem": "missing_payoff",
            "opening_id": 1,
            "closing_id": 5,
            "hook_title": "Live kernel crash fixed on stage",
            "virality_score": 88,
            "visual_grounding_ok": True,
            "publish_ready": True,
            "reason": "Opening now sets up the graph shown on screen and closes on the fix.",
        })
    )
    verdict = parse_multimodal_verdict(raw, [1, 2], [4, 5], default_first=2, default_last=4)
    assert isinstance(verdict, MultimodalClipVerdict)
    assert verdict.opening_id == 1
    assert verdict.closing_id == 5
    assert verdict.opening_problem == "continues_earlier_point"
    assert verdict.closing_problem == "missing_payoff"
    assert verdict.virality_score == 88
    assert verdict.publish_ready is True


def test_parse_multimodal_verdict_rejects_out_of_range_ids():
    raw = json.dumps({
        "opening_id": 99,
        "closing_id": 5,
        "hook_title": "Bad ids",
        "virality_score": 80,
    })
    assert parse_multimodal_verdict(raw, [1, 2], [4, 5], 2, 4) is None


@pytest.mark.asyncio
async def test_review_clip_edges_uses_multimodal_when_enabled(monkeypatch):
    from src import ai

    monkeypatch.setenv("MULTIMODAL_CLIP_MODEL_URL", "http://127.0.0.1:8089")
    fake_verdict = MultimodalClipVerdict(
        opening_id=1,
        closing_id=5,
        opening_problem="unnamed_reference",
        closing_problem="missing_payoff",
        hook_title="Grounded visual hook",
        virality_score=86,
        visual_grounding_ok=True,
        publish_ready=True,
        reason="Fixed opening and closing using keyframes.",
    )
    monkeypatch.setattr(
        "src.media.multimodal_clip_editor.review_clip_multimodal",
        lambda **kwargs: fake_verdict,
    )
    clip = {
        "clip": 1,
        "title": "Test",
        "about": "Demo",
        "opening": [{"id": 1, "text": "Intro.", "in_clip": False}, {"id": 2, "text": "It broke.", "in_clip": True}],
        "closing": [{"id": 4, "text": "Wait.", "in_clip": True}, {"id": 5, "text": "Fixed!", "in_clip": False}],
        "first": 2,
        "last": 4,
        "keyframes_b64": [(1.0, "AAAA")],
    }
    edges = await ai.review_clip_edges([clip])
    assert edges == {1: (1, 5)}
    assert clip["multimodal_verdict"] == fake_verdict

"""Tests for Wave 2 AI prompt/schema wire-byte slimming and worker concurrency scaling."""

from __future__ import annotations

import json

from src import ai
from src.config import Config


def test_ai_system_prompts_and_schemas_stay_compact_without_losing_rules():
    sp = ai.build_transcript_system_prompt("auto")
    schema = json.dumps(ai.TranscriptAnalysis.model_json_schema())
    edge_sp = ai.clip_edge_system_prompt
    edge_schema = json.dumps(ai.ClipEdgeReview.model_json_schema())

    # Significant wire-byte savings vs legacy prompts (10,856 B / 3,956 B / 3,308 B / 1,352 B).
    assert len(sp) < 3500
    assert len(schema) < 3500
    assert len(edge_sp) < 1700
    assert len(edge_schema) < 1200

    # Every edge-review problem taxonomy label remains documented in the prompt.
    for label in (
        "answers_unseen_line",
        "unnamed_reference",
        "continues_earlier_point",
        "leftover",
        "mid_sentence",
        "unanswered_question",
        "missing_payoff",
        "next_topic",
        "fragment",
    ):
        assert label in edge_sp


def test_clip_render_concurrency_auto_scales_up_to_8_on_high_core_workers(monkeypatch):
    monkeypatch.delenv("CLIP_RENDER_CONCURRENCY", raising=False)
    monkeypatch.setattr("os.cpu_count", lambda: 32)
    assert Config().clip_render_concurrency == 8

    monkeypatch.setattr("os.cpu_count", lambda: 16)
    assert Config().clip_render_concurrency == 4

    monkeypatch.setattr("os.cpu_count", lambda: 4)
    assert Config().clip_render_concurrency == 2

    monkeypatch.setenv("CLIP_RENDER_CONCURRENCY", "10")
    assert Config().clip_render_concurrency == 10

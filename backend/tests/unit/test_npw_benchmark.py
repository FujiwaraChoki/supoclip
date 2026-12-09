"""Unit tests for the NPW E2E pipeline & wire-bytes benchmark harness."""

from __future__ import annotations

import importlib.util
from pathlib import Path


def _load_benchmark_module():
    script_path = Path(__file__).resolve().parents[3] / "scripts" / "npw_benchmark.py"
    spec = importlib.util.spec_from_file_location("npw_benchmark", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_wire_benchmark_runs_cleanly_with_zero_private_data():
    mod = _load_benchmark_module()
    result = mod.benchmark_wire_bytes(avg_clip_mp4_bytes=5_000_000, avg_webp_poster_bytes=8_200)

    assert result["api_journey_total_bytes"] > 0
    assert result["media_cards_20_bytes"] > 0
    assert result["pre_play_e2e_wire_bytes"] == (
        result["api_journey_total_bytes"] + result["media_cards_20_bytes"]
    )
    endpoints = result["endpoints"]
    assert endpoints["GET /tasks/?limit=50 (25 tasks)"]["status"] == 200
    assert endpoints["GET /tasks/{id} (task + 10 clips)"]["status"] == 200
    assert endpoints["GET /tasks/{id}/clips (10 clips)"]["status"] == 200
    assert endpoints["GET /fonts"]["status"] == 200
    assert endpoints["GET /caption-templates"]["status"] == 200
    assert endpoints["GET /broll/status"]["status"] == 200


def test_call_tracker_records_subprocesses_and_video_captures():
    mod = _load_benchmark_module()
    tracker = mod.CallTracker()
    tracker.record_proc("ffmpeg", 12.4)
    tracker.record_proc("ffmpeg", 7.6)
    tracker.record_proc("tesseract", 105.0)
    tracker.record_vc(3.2)

    snap = tracker.snapshot()
    assert snap["proc_counts"] == {"ffmpeg": 2, "tesseract": 1}
    assert snap["proc_ms"]["ffmpeg"] == 20.0
    assert snap["proc_ms"]["tesseract"] == 105.0
    assert snap["vc_opens"] == 1
    assert snap["vc_open_ms"] == 3.2

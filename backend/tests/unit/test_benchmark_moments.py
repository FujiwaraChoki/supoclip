import json

import pytest

from scripts import benchmark_moments as benchmark


def test_timing_reference_uses_every_equal_length_placement():
    row = benchmark.measure(4, 0, 2, (0, 2))
    assert row["iou"] == 1
    # Three possible starts with intersection over union 1, 1/3 and 0.
    assert row["expected"] == pytest.approx(4 / 9)
    assert row["expected_overlap"] == pytest.approx(2 / 3)
    missing = benchmark.measure(4, 0, 2, None)
    report = benchmark.summarize([row, missing])
    assert report["mean_iou"] == .5 and report["abstained"] == 1
    assert report["sources"] == 2
    assert not benchmark.measure(4, 0, 2, (2, 4))["overlap"]


def test_invalid_reference_and_repeated_source(tmp_path, monkeypatch):
    with pytest.raises(ValueError):
        benchmark.measure(4, 1, 5, (0, 2))
    with pytest.raises(ValueError):
        benchmark.measure(4, 0, 1, (1, 1))
    monkeypatch.setattr(benchmark, "ffprobe_duration", lambda _: 45.)
    monkeypatch.setattr(benchmark, "scan_moments", lambda *_: [])
    manifest = tmp_path / "manifest.json"
    rows = []
    for name in ("one.mp4", "two.mp4"):
        (tmp_path / name).write_bytes(b"same content")
        rows.append(dict(video=name, start=1, end=10))
    manifest.write_text(json.dumps(rows))
    with pytest.raises(ValueError, match="distinct"):
        benchmark.evaluate(manifest)

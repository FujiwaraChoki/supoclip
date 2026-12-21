import json

import pytest

from scripts import benchmark_highlights as benchmark
from scripts.compare_highlights import make_ballot


def test_matched_benchmark_requires_unique_complete_ballots(tmp_path, monkeypatch):
    roots = [tmp_path / k for k in ("a", "b", "c")]
    output = tmp_path / "review"
    for root in roots:
        root.mkdir()
        for i in range(51):
            (root / f"clip-{i}.mp4").write_bytes(b"sample")
    monkeypatch.setattr(benchmark, "_fingerprint", lambda p: "same")
    with pytest.raises(ValueError, match="Repeated"):
        benchmark.prepare(roots, output)
    assert not output.exists()
    monkeypatch.setattr(benchmark, "_fingerprint", str)
    assert benchmark.prepare(roots, output) == 51
    manifest = json.loads((output / "private.json").read_text())
    files = []
    for arm in benchmark.ARMS:
        file = tmp_path / f"{arm}.json"
        file.write_text(json.dumps({"key": manifest["keys"][arm], "votes": [["SupoClip", "Tie", arm]] * 51}))
        files.append(file)
    result = benchmark.score(output, files)
    for arm in benchmark.ARMS:
        assert result[arm]["opening"]["wilson95"][0] > .9
        assert result[arm]["story"]["wilson95"] is None
        assert result[arm]["publish"]["losses"] == 51
    with pytest.raises(ValueError):
        benchmark.score(output, files[::-1])
    for i in range(2):
        (roots[2] / f"clip-{i}.mp4").unlink()
    with pytest.raises(ValueError, match="49 matched"):
        benchmark.prepare(roots, tmp_path / "next")


def test_train_uses_label_order_and_measured_differences_only(tmp_path):
    roots = [tmp_path / name for name in ("old", "new")]
    for i, root in enumerate(roots):
        root.mkdir()
        (root / "clip.mp4").touch()
        (root / "clip.review.json").write_text(json.dumps({"kind": "irl", "question": i, "pace": 1}))
    output, votes = tmp_path / "review", tmp_path / "votes.json"
    make_ballot(*roots, output, ("Old", "New"), features=True)
    key = json.loads((output / "features.json").read_text())["key"]
    votes.write_text(json.dumps({"key": key, "votes": [["Old", "Tie", "Old"]]}))
    assert benchmark.train(output, votes) == {"version": 1, "preferences": {"irl": {"question": -.3333}}}
    votes.write_text(json.dumps({"key": key, "votes": [["Tie"] * 3]}))
    with pytest.raises(ValueError, match="preference"):
        benchmark.train(output, votes)

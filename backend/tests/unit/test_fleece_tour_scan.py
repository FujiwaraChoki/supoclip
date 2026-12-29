"""Use the same read of the stitched video for recording views and planning cuts."""

import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from src.media import fleece


@pytest.mark.parametrize("mode", ["shared", "unsupported", "timeout"])
def test_tour_and_plan_share_one_scan_only_when_supported(tmp_path, monkeypatch, mode):
    words = [{"text": f"word{i}", "start": i, "end": i + 0.5} for i in range(20)]
    cut = tmp_path / "part.one.mp4"
    shots = [{"start": 0, "end": 10}, {"start": 10, "end": 20}]
    look = fleece.look_for("standard", {}, intensity="bold", serious=False, captions=True, sfx=False)
    recording = fleece.Recording(tmp_path / "film.mp4")
    job = fleece.FleeceJob(20, (1080, 1920), words, words, "", look, recording=recording)
    monkeypatch.setattr(fleece.fx_env, "aim_enabled", lambda: True)
    monkeypatch.setattr(fleece.fx_env, "picture_libraries", lambda: ["library"])
    monkeypatch.setattr(fleece, "_own_moments", lambda *args: [])
    monkeypatch.setattr(fleece, "_photos", lambda *args: ([], None))
    monkeypatch.setattr(fleece, "_model_options", lambda: [])
    monkeypatch.setattr(fleece, "model_key", lambda: "test")
    frame = np.full((270, 480, 3), 120, np.uint8)
    jpeg = cv2.imencode(".jpg", frame)[1].tobytes()
    reads, scans, seen = [], [], []

    def run(stage, args, **kwargs):
        if stage == "scan":
            assert args[:2] == ["analyze", str(cut)]
            assert "--thumbnails" in args and "--no-faces" in args
            folder = Path(args[args.index("--dir") + 1])
            scans.append(folder)
            if mode == "timeout":
                raise fleece.FleeceError(stage, "timeout after 180s")
            if mode == "unsupported":
                raise fleece.FleeceError(stage, "unknown option")
            (folder / "part.one.thumbnails.mjpeg").write_bytes(jpeg * 40)
            (folder / "part.one.shots.json").write_text(json.dumps(shots))
            return {}
        assert stage == "plan"
        project = json.loads(Path(args[1]).read_text())
        assert project["sources"]["main"].get("shots") == (shots if mode == "shared" else None)
        Path(args[args.index("-o") + 1]).write_text("{}")
        return {}

    monkeypatch.setattr(fleece, "_run", run)
    monkeypatch.setattr(fleece.tour, "_looks", lambda path: reads.append(path) or [frame] * 40)
    monkeypatch.setattr(fleece.tour, "long_views", lambda frames: seen.append(len(frames)) or [])
    fleece._plan(job, cut, words, tmp_path, tmp_path, lambda: False)
    assert seen == ([] if mode == "timeout" else [40])
    assert reads == ([cut] if mode == "unsupported" else [])
    assert len(scans) == 1 and not scans[0].exists()


def test_cancelling_the_scan_stops_the_plan_and_cleans_up(tmp_path, monkeypatch):
    def stop(*args, **kwargs):
        raise fleece.FleeceError("cancelled", "scan")

    monkeypatch.setattr(fleece, "_run", stop)
    with pytest.raises(fleece.FleeceError, match="cancelled"):
        fleece._tour_scan(tmp_path / "clip.mp4", tmp_path, lambda: True)
    assert not list(tmp_path.iterdir())

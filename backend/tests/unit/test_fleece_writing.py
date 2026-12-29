"""Writing in the finished picture is told to the engine, so that captions stand beside it."""
import cv2
import numpy as np

from src.media import fleece


def test_writing_is_found_where_and_while_it_stands(tmp_path):
    video = tmp_path / "base.mp4"
    out = cv2.VideoWriter(str(video), cv2.VideoWriter_fourcc(*"mp4v"), 10, (540, 960))
    for i in range(60):
        frame = np.full((960, 540, 3), 40, np.uint8)
        if i >= 30:
            for row in range(3):
                cv2.putText(frame, "Process finished with 0", (40, 700 + 50 * row), cv2.FONT_HERSHEY_SIMPLEX, 1.1, (240, 240, 240), 2)
        out.write(frame)
    out.release()
    found, busy = fleece._writing(video, 6.0)
    assert busy[-1]["end"] == 6.0 and not any(busy[0]["strips"]) and set(map(len, (look["strips"] for look in busy))) == {fleece.BUSY_STRIPS}
    assert found and all(line["start"] >= 2.0 for line in found)
    assert all(0.6 < line["box"]["y"] < 0.9 for line in found)
    assert {type(value) for line in found for value in line["box"].values()} == {float}


def test_no_answer_is_no_writing(tmp_path):
    assert fleece._writing(tmp_path / "missing.mp4", 5.0) == ([], [])


def test_writing_reuses_complete_frames_and_redecodes_partial_ones(tmp_path, monkeypatch):
    from types import SimpleNamespace

    width, height = fleece.WRITING_WIDTH, 270
    raw = np.zeros((2, height, width, 3), np.uint8).tobytes()
    calls = []
    monkeypatch.setattr(fleece, "ffprobe_video_size", lambda path: (1920, 1080))
    monkeypatch.setattr(fleece.subprocess, "run", lambda args, **kwargs: calls.append(args) or SimpleNamespace(stdout=raw))
    samples, base = tmp_path / "frames.bgr", tmp_path / "base.mp4"
    samples.write_bytes(raw)
    saved = fleece._WritingFrames(samples, height)
    expected = fleece._writing(base, 3.0, saved)
    assert len(expected[1]) == 2 and not calls and not samples.exists()
    samples.write_bytes(raw[:-1])
    assert fleece._writing(base, 3.0, saved) == expected
    assert len(calls) == 1


def test_a_strip_full_of_detail_is_busy_and_a_wall_is_not():
    frame = np.full((852, 480, 3), 120, np.uint8)
    frame[426:639, ::6] = 0        # keys from half way down to three quarters
    strips = fleece._busy(frame)
    assert max(strips[:16]) == max(strips[25:]) == 0.0 and min(strips[17:23]) > 0.9

"""Writing in the finished picture is told to the engine, so that captions stand beside it."""
import subprocess

import cv2
import numpy as np

from src.media import caption_paint, fleece
from src.media.ffmpeg import build_layer_base_encode_args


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


def test_busy_matches_reference_float64_std():
    rng = np.random.default_rng(7)
    frame = rng.integers(0, 256, (852, 480, 3), dtype=np.uint8)
    grey = frame.mean(axis=2)
    tall, wide = grey.shape[0] // fleece.BUSY_CELL, grey.shape[1] // fleece.BUSY_CELL
    cells = grey[:tall * fleece.BUSY_CELL, :wide * fleece.BUSY_CELL].reshape(tall, fleece.BUSY_CELL, wide, fleece.BUSY_CELL)
    detailed = cells.std(axis=(1, 3)) > fleece.BUSY_EDGE
    edges = np.linspace(0, tall, fleece.BUSY_STRIPS + 1).round().astype(int)
    middle = detailed[:, wide // 8:wide - wide // 8]
    expected = [round(max(0.0, float(middle[a:b].mean()) - fleece.BUSY_USUAL) / (1 - fleece.BUSY_USUAL), 2) for a, b in zip(edges, edges[1:])]
    assert fleece._busy(frame) == expected


def test_batched_subjects_matches_look_at_bit_for_bit(tmp_path, monkeypatch):
    from src.media import vision

    video = tmp_path / "base.mp4"
    subprocess.run([
        "ffmpeg", "-y", "-v", "error", "-threads", "1",
        "-f", "lavfi", "-i", "testsrc2=s=540x960:r=30:d=14",
        *build_layer_base_encode_args(), str(video),
    ], check=True)
    s_times = [0.25, 4.333, 11.75]
    base_jpegs = {ts: fleece._look_at(video, ts) for ts in s_times}
    assert fleece._look_at_many(video, s_times) == base_jpegs
    assert fleece._look_at_many(tmp_path / "missing.mp4", s_times) is None

    seen_jpegs = []
    monkeypatch.setattr(fleece, "model_key", lambda: "test-key")
    monkeypatch.setattr(vision, "ask", lambda system, parts, schema, key, model: (
        seen_jpegs.extend(p for p in parts if isinstance(p, (bytes, bytearray))) or {
            "cost": 0.0,
            "pictures": [{"picture": i + 1, "thing": "item", "whole": False, "read": False, "left": 10, "top": 20, "right": 50, "bottom": 60}
                         for i in range(len(seen_jpegs))],
        }
    ))
    boxes, read = fleece._subjects(video, {"shots": [{"start": 0.0, "end": 14.0}], "faces": []}, 14.0)
    assert len(seen_jpegs) == 3 and len(boxes) == 3 and read is False
    assert all(cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR).shape[:2] == (640, 360) for jpg in seen_jpegs)


def test_colourless_exact_sparse_seeks_on_long_clip(tmp_path):
    for name, src, expected in [
        ("bw.mp4", "testsrc2=s=96x168:r=30:d=14,hue=s=0", True),
        ("col.mp4", "testsrc2=s=96x168:r=30:d=14", False),
    ]:
        video = tmp_path / name
        subprocess.run([
            "ffmpeg", "-y", "-v", "error", "-threads", "1",
            "-f", "lavfi", "-i", src, *build_layer_base_encode_args(), str(video),
        ], check=True)
        assert fleece._colourless(video, 14.0) is expected


def test_empty_and_slices_writing_share_sampled_frames(tmp_path, monkeypatch):
    film = tmp_path / "film.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=10:d=1",
                    "-pix_fmt", "yuv420p", str(film)], check=True)
    subject = {"x": 0.4, "y": 0.2, "w": 0.2, "h": 0.6}
    samples = fleece._sample_film_frames(film)
    assert len(samples) == len(fleece.EMPTY_LOOKS)
    assert fleece._empty(film, subject, frames=samples) == fleece._empty(film, subject)
    monkeypatch.setattr(caption_paint, "detect_text_in_frame", lambda frame: [(0.1, 0.8, 0.9, 0.88)])
    assert fleece._slices_writing(film, subject, frames=samples) is True

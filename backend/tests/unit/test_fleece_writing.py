"""Writing in the finished picture is told to the engine, so that captions stand beside it."""
import subprocess

import cv2
import numpy as np

from src.media import fleece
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


def test_writing_deduplicates_repeated_frames_and_falls_back_when_cfr_index_missing(tmp_path, monkeypatch):
    video = tmp_path / "slides.mp4"
    out = cv2.VideoWriter(str(video), cv2.VideoWriter_fourcc(*"mp4v"), 10, (540, 960))
    plain = np.full((960, 540, 3), 40, np.uint8)
    with_text = plain.copy()
    cv2.putText(with_text, "Process finished with 0", (40, 720), cv2.FONT_HERSHEY_SIMPLEX, 1.1, (240, 240, 240), 2)
    # 2s plain, 2s text, 2s plain -> 6 buckets, only 2 distinct pictures
    for i in range(60):
        out.write(with_text if 20 <= i < 40 else plain)
    out.release()

    calls = 0
    real_detect = fleece._writing_detect

    def counted(frame, aspect):
        nonlocal calls
        calls += 1
        return real_detect(frame, aspect)

    monkeypatch.setattr(fleece, "_writing_detect", counted)
    found, busy = fleece._writing(video, 6.0)
    assert calls == 2, "identical and returning frames reuse one OCR pass"
    assert len(busy) == 6 and busy[-1]["end"] == 6.0
    assert found and all(2.0 <= line["start"] < 4.0 for line in found)

    # Force single-pass fallback when GOP-pruned decoding is unavailable.
    calls = 0
    monkeypatch.setattr(fleece, "_decode_frames_at", lambda *a, **k: None)
    found_fb, busy_fb = fleece._writing(video, 6.0)
    assert calls == 2 and found_fb and len(busy_fb) >= 5


def test_mp4_cfr_index_and_gop_pruned_decode_match_exact_frames(tmp_path):
    video = tmp_path / "layer.mp4"
    subprocess.run([
        "ffmpeg", "-y", "-v", "error", "-threads", "1",
        "-f", "lavfi", "-i", "testsrc2=s=180x320:r=30:d=8",
        *build_layer_base_encode_args(), str(video),
    ], check=True)
    index = fleece._mp4_cfr_index(video)
    assert index is not None
    kfs, total, fps = index
    assert kfs == [0, 60, 120, 180] and total == 240 and fps == 30.0

    # Ground truth full decode
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-nostdin", "-threads", "1", "-i", str(video), "-pix_fmt", "bgr24", "-f", "rawvideo", "-"],
        capture_output=True, check=True).stdout
    sz = 180 * 320 * 3
    gt = [np.frombuffer(raw, np.uint8, sz, i * sz).reshape(320, 180, 3) for i in range(len(raw) // sz)]

    times = [0.5, 1.5, 3.2, 4.0, 6.8]
    decoded = fleece._decode_frames_at(video, times, 180, 320)
    assert decoded is not None and len(decoded) == len(times)
    for ts, frame in zip(times, decoded):
        assert np.array_equal(frame, gt[int(round(ts * 30.0))])

    # Fragmented MP4 and non-MP4 return None cleanly so callers fall back.
    frag = tmp_path / "frag.mp4"
    subprocess.run([
        "ffmpeg", "-y", "-v", "error", "-i", str(video), "-c", "copy",
        "-movflags", "frag_keyframe+empty_moov", str(frag),
    ], check=True)
    assert fleece._mp4_cfr_index(frag) is None
    assert fleece._mp4_cfr_index(tmp_path / "other.mkv") is None
    assert fleece._mp4_cfr_index(tmp_path / "missing.mp4") is None


def test_colourless_keyframe_fast_path_on_long_clip(tmp_path):
    for name, src, expected in [
        ("bw.mp4", "testsrc2=s=96x168:r=30:d=18,hue=s=0", True),
        ("col.mp4", "testsrc2=s=96x168:r=30:d=18", False),
    ]:
        video = tmp_path / name
        subprocess.run([
            "ffmpeg", "-y", "-v", "error", "-threads", "1",
            "-f", "lavfi", "-i", src, *build_layer_base_encode_args(), str(video),
        ], check=True)
        index = fleece._mp4_cfr_index(video)
        assert index is not None and len(index[0]) >= fleece.COLOUR_LOOKS
        assert fleece._colourless(video, 18.0) is expected


def test_shared_writing_and_subjects_decode_preserves_subject_geometry(tmp_path, monkeypatch):
    from src.media import vision

    video = tmp_path / "base.mp4"
    subprocess.run([
        "ffmpeg", "-y", "-v", "error", "-threads", "1",
        "-f", "lavfi", "-i", "testsrc2=s=540x960:r=30:d=6",
        *build_layer_base_encode_args(), str(video),
    ], check=True)
    w_frames, s_jpegs = fleece._decode_writing_and_subjects(video, 6.0, [1.2, 4.5])
    assert w_frames is not None and len(w_frames) == 6
    assert s_jpegs is not None and set(s_jpegs) == {1.2, 4.5}
    img = cv2.imdecode(np.frombuffer(s_jpegs[1.2], np.uint8), cv2.IMREAD_COLOR)
    assert img.shape[:2] == (640, 360)

    # Standalone _subjects uses batched decode (not per-timestamp _look_at) and yields 360x640 JPEGs.
    seen_jpegs = []
    monkeypatch.setattr(fleece, "model_key", lambda: "test-key")

    def fake_ask(system, parts, schema, key, model):
        seen_jpegs[:] = [p for p in parts if isinstance(p, (bytes, bytearray))]
        return {"cost": 0.0, "pictures": [
            {"picture": i + 1, "thing": "item", "whole": False, "read": False, "left": 10, "top": 20, "right": 50, "bottom": 60}
            for i in range(len(seen_jpegs))
        ]}

    monkeypatch.setattr(vision, "ask", fake_ask)
    boxes, read = fleece._subjects(video, {"shots": [{"start": 0.0, "end": 6.0}], "faces": []}, 6.0)
    assert len(seen_jpegs) == 1 and len(boxes) == 1 and read is False
    decoded = cv2.imdecode(np.frombuffer(seen_jpegs[0], np.uint8), cv2.IMREAD_COLOR)
    assert decoded.shape[:2] == (640, 360)


def test_empty_and_slices_writing_share_sampled_frames(tmp_path, monkeypatch):
    from src.media import caption_paint

    film = tmp_path / "film.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=10:d=1",
                    "-pix_fmt", "yuv420p", str(film)], check=True)
    subject = {"x": 0.4, "y": 0.2, "w": 0.2, "h": 0.6}
    samples = fleece._sample_film_frames(film)
    assert len(samples) == len(fleece.EMPTY_LOOKS)
    assert fleece._empty(film, subject, frames=samples) == fleece._empty(film, subject)
    monkeypatch.setattr(caption_paint, "detect_text_in_frame", lambda frame: [(0.1, 0.8, 0.9, 0.88)])
    assert fleece._slices_writing(film, subject, frames=samples) is True

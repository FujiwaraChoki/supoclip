"""Parity and regression tests for framing-analysis CPU optimizations."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import cv2
import numpy as np
import pytest

from src.media import aim, near, slides, two_films, worked

needs_ffmpeg = pytest.mark.skipif(
    not shutil.which("ffmpeg"),
    reason="FFmpeg required",
)


def _legacy_away_from_ground(frame: np.ndarray) -> np.ndarray:
    picture = frame.reshape(*frame.shape[:2], -1).astype(np.int16)
    coarse, counts = np.unique((picture // 16).reshape(-1, picture.shape[2]), axis=0, return_counts=True)
    return np.abs(picture - (coarse[counts.argmax()] * 16 + 8)).max(axis=2)


def _legacy_flat(picture: np.ndarray) -> float:
    grey = picture.mean(axis=2)
    rows, columns = grey.shape[0] // aim.EMPTY_BLOCK, grey.shape[1] // aim.EMPTY_BLOCK
    if not rows or not columns:
        return 0.0
    blocks = grey[:rows * aim.EMPTY_BLOCK, :columns * aim.EMPTY_BLOCK].reshape(rows, aim.EMPTY_BLOCK, columns, aim.EMPTY_BLOCK)
    return float((blocks.std(axis=(1, 3)) < aim.EMPTY_STEADY).mean())


def test_away_from_ground_exact_parity_including_ties_and_grayscale():
    rng = np.random.default_rng(11)
    noise = rng.integers(0, 256, (120, 160, 3), dtype=np.uint8)
    page = np.full((120, 160, 3), 240, dtype=np.uint8)
    page[20:60, 30:100:4] = (20, 80, 190)
    # Exact tie between two 4-bit bins: must pick lexicographically smallest bin.
    tie = np.vstack([
        np.full((60, 160, 3), (48, 32, 16), dtype=np.uint8),
        np.full((60, 160, 3), (16, 32, 48), dtype=np.uint8),
    ])
    gray = rng.integers(0, 256, (120, 160), dtype=np.uint8)
    for sample in (noise, page, tie, gray):
        assert np.array_equal(aim._away_from_ground(sample), _legacy_away_from_ground(sample))


def test_flat_and_flat_grid_match_legacy_across_horizontal_slices():
    rng = np.random.default_rng(19)
    frame = rng.integers(0, 256, (180, 320, 3), dtype=np.uint8)
    frame[:, 80:190] = 12
    # Construct blocks sitting right on the variance boundary (std == 3.0).
    frame[0:9, 200:209] = 100
    frame[0:9, 200:209:2] = 106
    grid = aim._flat_grid(frame)
    assert grid is not None
    for x0, x1 in ((0, 320), (0, 100), (77, 193), (120, 315), (200, 227)):
        legacy = _legacy_flat(frame[:, x0:x1])
        assert aim._flat(frame[:, x0:x1]) == pytest.approx(legacy, abs=1e-12)
        cols = (x1 - x0) // aim.EMPTY_BLOCK
        fast = float(grid[:, x0:x0 + cols * aim.EMPTY_BLOCK:aim.EMPTY_BLOCK].mean()) if cols else 0.0
        assert fast == pytest.approx(legacy, abs=1e-12)


def test_uint8_median_and_percentile_helpers_match_numpy():
    rng = np.random.default_rng(23)
    for shape in ((1, 17, 19), (2, 17, 19), (3, 17, 19), (5, 17, 19), (6, 17, 19), (16, 17, 19)):
        arr = rng.integers(0, 256, shape, dtype=np.uint8)
        assert aim._u8_median(arr) == float(np.median(arr))
        assert np.array_equal(aim._median_axis0(arr), np.median(arr, axis=0))
        assert np.array_equal(
            two_films._percentile_ge(arr, 30, two_films.STEP),
            np.percentile(arr, 30, axis=0) >= two_films.STEP,
        )
    # Explicitly cover boundary rounding cases (e.g. 5 looks with values 3 and 33 at q=30, threshold=9).
    boundary = np.array([[3], [3], [33], [33], [33]], dtype=np.uint8)
    assert np.array_equal(
        two_films._percentile_ge(boundary, 30, two_films.STEP),
        np.percentile(boundary, 30, axis=0) >= two_films.STEP,
    )
    for height in (90, 135, 180, 240, 270):
        frame = rng.integers(0, 256, (height, 120), dtype=np.uint8)
        assert np.array_equal(aim._col_percentile(frame, aim.BAR_ROWS), np.percentile(frame, aim.BAR_ROWS, axis=0))


def test_keep_text_whole_calls_card_once_per_fit_shot(monkeypatch):
    calls = 0
    real_card = aim._card

    def counting_card(frames, width):
        nonlocal calls
        calls += 1
        return real_card(frames, width)

    monkeypatch.setattr(aim, "_card", counting_card)
    monkeypatch.setattr("src.media.caption_paint.detect_text_in_frame", lambda frame: [])
    monkeypatch.setattr("src.media.caption_paint.join_pieces", lambda found, aspect: found)
    rng = np.random.default_rng(5)
    noise = [rng.integers(0, 256, (120, 200, 3), dtype=np.uint8) for _ in range(12)]
    times = [i * 0.5 for i in range(12)]
    entry = {"start": 0.0, "end": 6.0, "kind": "fit", "aimed": "a photo", "window": (1.0, 0.0)}
    aim._keep_text_whole([entry], noise, times, 1920, 606)
    assert calls == 1


def test_keep_to_the_work_runs_done_once_on_pages_and_still_runs_on_non_pages(monkeypatch):
    done_calls = 0
    real_done = worked._done

    def counting_done(looks):
        nonlocal done_calls
        done_calls += 1
        return real_done(looks)

    monkeypatch.setattr(worked, "_done", counting_done)

    # Plain page with drawing + incremental handwriting: _with_what_it_is_about runs _done, worked.part reuses it.
    page_frames = []
    for t in range(12):
        page = np.full((270, 480, 3), 250, np.uint8)
        for x in range(130, 240, 6):
            page[60:150, x:x + 2] = 0
        for x in range(280, 280 + 14 * t, 6):
            page[60:120, x:x + 2] = (40, 120, 220)
        page_frames.append(page)
    entry = {"start": 0.0, "end": 12.0, "kind": "fit", "aimed": "notes", "window": (1.0, 0.0)}
    aim._keep_to_the_work([entry], page_frames, [t + 0.5 for t in range(12)], [], 1920, 606)
    assert done_calls == 1 and entry["window"][0] == 0.75

    # Non-plain dark editor (not a plain page): _with_what_it_is_about skips _done, worked.part must still run it.
    done_calls = 0
    rng = np.random.default_rng(31)
    bg = rng.integers(20, 180, (270, 480, 3), dtype=np.uint8)
    editor_frames = []
    for t in range(12):
        fr = bg.copy()
        cv2.putText(fr, "x = 1 + 2 + 3"[:3 + t], (60, 90), 0, 0.5, (255, 255, 255), 1)
        editor_frames.append(fr)
    entry2 = {"start": 0.0, "end": 12.0, "kind": "fit", "aimed": "editor", "window": (1.0, 0.0)}
    aim._keep_to_the_work([entry2], editor_frames, [t + 0.5 for t in range(12)], [], 1920, 606)
    assert done_calls == 1


def test_slides_background_and_cover_fast_reject_exact_parity():
    rng = np.random.default_rng(41)
    # Plain slide with figure + text
    frames = np.full((8, 180, 320, 3), (210, 210, 210), dtype=np.uint8)
    frames[:, 40:120, 50:120] = (180, 70, 30)
    colour = slides._background(frames)
    assert colour is not None and np.allclose(colour, [210, 210, 210])

    # Non-plain noise must return None
    noise = rng.integers(0, 256, (8, 180, 320, 3), dtype=np.uint8)
    assert slides._background(noise) is None
    assert slides.cover_of(list(noise), 10.0, 1920, 1080) is None

    # Static cover with small 0.2% counter change stays accepted; >0.4% change in one frame is rejected.
    still = rng.integers(0, 256, (180, 320, 3), dtype=np.uint8)
    almost = [still.copy() for _ in range(12)]
    almost[6][0:8, 0:8] = 255 - almost[6][0:8, 0:8]  # 64 / 57600 = 0.11% < STILL_SHARE
    assert slides.cover_of(almost, 10.0, 1920, 1080) is not None
    moved = [still.copy() for _ in range(12)]
    moved[6][40:70, 40:70] = 255 - moved[6][40:70, 40:70]  # 900 / 57600 = 1.56% > STILL_SHARE
    assert slides.cover_of(moved, 10.0, 1920, 1080) is None


@needs_ffmpeg
def test_near_batches_clustered_looks_with_exact_pixels_and_caches_detections(tmp_path, monkeypatch):
    video = tmp_path / "clip.mp4"
    res = subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25:duration=5",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            str(video),
        ],
        capture_output=True,
        timeout=60,
    )
    assert res.returncode == 0, res.stderr.decode("utf-8", "replace")
    near._grabbed.clear()
    near._detected.clear()

    # Verify _grab_cluster produces byte-identical JPEGs to _grab with varying crop positions per look.
    items = [
        (0.5, (100, 0, 202, 360)),
        (1.5, (180, 0, 202, 360)),
        (2.5, (260, 0, 202, 360)),
        (3.5, (340, 0, 202, 360)),
        (4.5, (420, 0, 202, 360)),
    ]
    batched = near._grab_cluster(video, items)
    assert len(batched) == len(items)
    for at, crop in items:
        expected_jpeg = near._grab(video, at, crop)
        assert expected_jpeg is not None
        assert batched[(at, crop)] == expected_jpeg

    # Verify _looked caches YuNet detections across centred() -> find() calls.
    detect_calls = 0

    class CountingDetector:
        def detect(self, img):
            nonlocal detect_calls
            detect_calls += 1
            return [(50.0, 60.0, 40.0, 50.0)]

    monkeypatch.setattr("src.media.face_detection.open_yunet_detector", lambda: CountingDetector())
    cluster_calls = 0
    real_cluster = near._grab_cluster

    def spy_cluster(*args, **kwargs):
        nonlocal cluster_calls
        cluster_calls += 1
        return real_cluster(*args, **kwargs)

    monkeypatch.setattr(near, "_grab_cluster", spy_cluster)
    shot = {"start": 0.0, "end": 5.0, "kind": "cover", "x": 0.5, "aimed": "test"}
    first = near._looked(video, [shot], 640, 360, 202, lambda t: t)
    assert cluster_calls == 1 and detect_calls == len(first[0])
    second = near._looked(video, [shot], 640, 360, 202, lambda t: t)
    assert cluster_calls == 1 and detect_calls == len(first[0])
    assert [row[3] for row in first[0]] == [row[3] for row in second[0]]


def test_near_cluster_oserror_falls_back_to_individual_look(tmp_path, monkeypatch):
    film = tmp_path / "film.mp4"
    film.write_bytes(b"stub")
    near._grabbed.clear()
    near._detected.clear()

    # Temp-directory failure inside _grab_cluster returns {} cleanly.
    def fail_tmpdir(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(near.tempfile, "TemporaryDirectory", fail_tmpdir)
    assert near._grab_cluster(film, [(0.5, (0, 0, 202, 360)), (1.5, (0, 0, 202, 360))]) == {}

    # OSError raised by _grab_cluster at the _looked caller falls back to _look for every missing frame.
    look_calls = []
    frame = np.full((360, 202, 3), 80, dtype=np.uint8)

    class StubDetector:
        def detect(self, img):
            return [(40.0, 50.0, 30.0, 40.0)]

    def raising_cluster(*args, **kwargs):
        raise OSError("temp cleanup failed")

    def fake_look(path, at, crop):
        look_calls.append((at, crop))
        return frame

    monkeypatch.setattr("src.media.face_detection.open_yunet_detector", lambda: StubDetector())
    monkeypatch.setattr(near, "_grab_cluster", raising_cluster)
    monkeypatch.setattr(near, "_look", fake_look)
    shot = {"start": 0.0, "end": 5.0, "kind": "cover", "x": 0.5, "aimed": "test"}
    [seen] = near._looked(film, [shot], 640, 360, 202, lambda t: t)
    assert len(look_calls) == len(seen) >= 2
    assert all(len(row[3]) == 1 for row in seen)

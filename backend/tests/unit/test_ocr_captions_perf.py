"""Unit and parity tests for in-process libtesseract OCR, text pre-screen, dedup, and fast captions/suitability."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import cv2
import numpy as np
import pytest

from src.media import screen_text, source_captions, visual_suitability

needs_tesseract = pytest.mark.skipif(
    not shutil.which("tesseract"),
    reason="tesseract required",
)
needs_ffmpeg = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="FFmpeg required",
)


def _subtitled_frame(text: str = "Breaking news analysis for the quarterly report") -> np.ndarray:
    frame = np.full((720, 1280, 3), 110, dtype=np.uint8)
    cv2.putText(frame, text, (160, 620), cv2.FONT_HERSHEY_DUPLEX, 1.2, (0, 0, 0), 8, cv2.LINE_AA)
    cv2.putText(frame, text, (160, 620), cv2.FONT_HERSHEY_DUPLEX, 1.2, (255, 255, 255), 3, cv2.LINE_AA)
    return frame


def test_has_text_stroke_signal_skips_blank_and_keeps_subtitles():
    blank = np.full((720, 1280), 80, dtype=np.uint8)
    assert screen_text.has_text_stroke_signal(blank) is False

    grad = np.tile(np.linspace(100, 120, 1280, dtype=np.uint8), (720, 1))
    assert screen_text.has_text_stroke_signal(grad) is False

    sub_gray = cv2.cvtColor(_subtitled_frame("Small subtitle text"), cv2.COLOR_BGR2GRAY)
    assert screen_text.has_text_stroke_signal(sub_gray) is True


def test_build_ocr_page_gray_adaptive_2_vs_3_stack():
    dark_text = np.full((360, 640, 3), 140, dtype=np.uint8)
    cv2.putText(dark_text, "Dark text without bright pixels", (40, 200),
                cv2.FONT_HERSHEY_DUPLEX, 0.9, (20, 20, 20), 2, cv2.LINE_AA)
    built = screen_text.build_ocr_page_gray(dark_text)
    assert built is not None
    stacked, out_w, out_h, _t, _b, n_stacks = built
    assert n_stacks == 2
    assert stacked is not None and stacked.shape == (out_h * 2, out_w)

    bright_built = screen_text.build_ocr_page_gray(_subtitled_frame())
    assert bright_built is not None
    b_stacked, b_w, b_h, _t, _b, b_stacks = bright_built
    assert b_stacks == 3
    assert b_stacked is not None and b_stacked.shape == (b_h * 3, b_w)


@needs_tesseract
def test_in_process_libtesseract_reads_subtitled_frame_accurately():
    frame = _subtitled_frame("Quarterly earnings report today")
    words = screen_text.read_frame_words_from_image(frame)
    assert words is not None
    joined = " ".join(w.text.lower() for w in words)
    assert "quarterly" in joined
    assert "report" in joined

    blank = np.full((720, 1280, 3), 50, dtype=np.uint8)
    assert screen_text.read_frame_words_from_image(blank) == []


@needs_tesseract
@needs_ffmpeg
def test_frame_reader_prefetch_deduplicates_identical_static_frames(tmp_path, monkeypatch):
    video = tmp_path / "static_card.mp4"
    res = subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i",
            "color=c=navy:s=640x360:r=24:d=4,drawtext=text='Quarterly Report':fontcolor=white:fontsize=36:x=120:y=160",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            str(video),
        ],
        capture_output=True,
        timeout=60,
    )
    assert res.returncode == 0, res.stderr.decode("utf-8", "replace")
    screen_text._OCR_CACHE.clear()

    ocr_calls = 0
    real_cached = screen_text.read_frame_words_cached

    def counting_cached(*args, **kwargs):
        nonlocal ocr_calls
        ocr_calls += 1
        return real_cached(*args, **kwargs)

    monkeypatch.setattr(screen_text, "read_frame_words_cached", counting_cached)
    reader = screen_text.FrameReader(video)
    reader.prefetch([0.5, 1.5, 2.5, 3.5])
    assert ocr_calls == 1
    assert reader(0.5) == reader(3.5)


@needs_ffmpeg
def test_grab_frames_at_returns_exactly_the_frames_seeks_return(tmp_path):
    video = tmp_path / "moving.mp4"
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=6",
            "-c:v", "libx264", "-preset", "ultrafast", "-g", "60", "-pix_fmt", "yuv420p",
            str(video),
        ],
        check=True,
    )
    moments = [0.0, 0.4, 0.41, 1.3, 2.25, 3.0, 4.9, 5.5]
    cap = cv2.VideoCapture(str(video))
    seeks = {}
    for moment in moments:
        cap.set(cv2.CAP_PROP_POS_MSEC, moment * 1000.0)
        ok, frame = cap.read()
        seeks[moment] = frame if ok else None
    cap.release()

    cap = cv2.VideoCapture(str(video))
    grabbed = screen_text.grab_frames_at(cap, moments)
    cap.release()
    assert set(grabbed) == set(moments)
    for moment in moments:
        assert np.array_equal(grabbed[moment], seeks[moment]), moment

    # Sparse moments (far apart) take the per-moment seek path and still match.
    cap = cv2.VideoCapture(str(video))
    sparse = screen_text.grab_frames_at(cap, [0.2, 5.8])
    cap.release()
    assert np.array_equal(sparse[0.2], seeks.get(0.2, sparse[0.2]))


@needs_tesseract
@needs_ffmpeg
def test_interruption_notice_fast_path_detects_notice_and_skips_blank(tmp_path):
    blank_vid = tmp_path / "blank.mp4"
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", "color=c=navy:s=640x360:r=24:d=4",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            str(blank_vid),
        ],
        check=True,
    )
    assert visual_suitability.segment_shows_interruption_notice(blank_vid, [(0.0, 4.0)]) is False

    notice_vid = tmp_path / "notice.mp4"
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i",
            "color=c=black:s=1280x720:r=24:d=4,drawtext=text='Technical difficulties please stand by':fontcolor=white:fontsize=48:x=120:y=320",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            str(notice_vid),
        ],
        check=True,
    )
    assert visual_suitability.segment_shows_interruption_notice(notice_vid, [(0.0, 4.0)]) is True


@needs_tesseract
@needs_ffmpeg
def test_analyze_source_captions_stage1_early_exit_skips_full_scan(tmp_path, monkeypatch):
    video = tmp_path / "burned_speech.mp4"
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i",
            "color=c=navy:s=1280x720:r=24:d=12,"
            "drawtext=text='Quarterly earnings report today':fontcolor=white:borderw=4:bordercolor=black:fontsize=46:x=240:y=600",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            str(video),
        ],
        check=True,
    )
    words = []
    for sec in range(12):
        for j, tok in enumerate(["Quarterly", "earnings", "report", "today"]):
            words.append({"text": tok, "start": sec + j * 0.2, "end": sec + j * 0.2 + 0.18})

    scan_called = 0
    real_scan = source_captions._scan_text_moments

    def _spy_scan(*args, **kwargs):
        nonlocal scan_called
        scan_called += 1
        return real_scan(*args, **kwargs)

    monkeypatch.setattr(source_captions, "_scan_text_moments", _spy_scan)
    centred_called = 0

    def _spy_centred(*args, **kwargs):
        nonlocal centred_called
        centred_called += 1
        return None

    monkeypatch.setattr(source_captions, "_centred_text_row", _spy_centred)
    screen_text._OCR_CACHE.clear()
    found = source_captions.analyze_source_captions(video, words, clip_start=0.0, clip_duration=12.0)
    assert found is not None
    assert found.kind == "speech"
    assert found.coverage >= 0.75
    assert scan_called == 0
    assert centred_called == 0


def test_centred_text_row_stops_early_after_impossible_misses(monkeypatch):
    seen = 0

    def _empty(_frame):
        nonlocal seen
        seen += 1
        return []

    monkeypatch.setattr(source_captions, "detect_text_in_frame", _empty)
    imgs = [np.zeros((16, 16, 3), dtype=np.uint8) for _ in range(4)]
    assert source_captions._centred_text_row(imgs) is None
    assert seen == 2

    # When 3 of 4 frames have a centred line, all 4 are checked and the band is found.
    boxes = iter([[], [(0.2, 0.75, 0.8, 0.80)], [(0.2, 0.75, 0.8, 0.80)], [(0.2, 0.75, 0.8, 0.80)]])
    seen = 0

    def _three(_frame):
        nonlocal seen
        seen += 1
        return next(boxes)

    monkeypatch.setattr(source_captions, "detect_text_in_frame", _three)
    band = source_captions._centred_text_row(imgs)
    assert band == (0.75, 0.80)
    assert seen == 4


def test_box_reader_reuses_decoded_frame_and_cached_box_reads(tmp_path, monkeypatch):
    from src.media.caption_paint import PaintBox

    frame = np.full((120, 240, 3), 20, dtype=np.uint8)
    cv2.putText(frame, "HELLO", (40, 70), cv2.FONT_HERSHEY_DUPLEX, 1.0, (255, 255, 255), 3, cv2.LINE_AA)
    seeks = 0
    ocr_calls = 0

    class _FakeCap:
        def __init__(self):
            self.reads = 0

        def set(self, _prop, _val):
            nonlocal seeks
            seeks += 1
            return True

        def read(self):
            self.reads += 1
            if self.reads == 1:
                return False, None
            return True, frame

        def release(self):
            pass

    monkeypatch.setattr(source_captions, "open_video", lambda _p: _FakeCap())

    def _fake_ocr(_gray):
        nonlocal ocr_calls
        ocr_calls += 1
        return "hello"

    monkeypatch.setattr(screen_text, "ocr_gray_text", _fake_ocr)
    b1 = PaintBox(0.0, 2.0, 0.1, 0.2, 0.9, 0.8, 0.2)
    b2 = PaintBox(0.0, 2.0, 0.1, 0.25, 0.9, 0.85, 0.2)
    read, close = source_captions._box_reader(tmp_path / "v.mp4", lambda m: m)
    try:
        # A transient failed read is not cached; the next call retries and succeeds.
        assert read(b1, 1.0) == ([], ())
        assert read(b1, 1.0)[0] == ["hello"]
        assert read(b1, 1.0)[0] == ["hello"]
        assert read(b2, 1.0)[0] == ["hello"]
    finally:
        close()
    assert seeks == 2
    assert ocr_calls == 2


def test_caption_lines_in_frame_consistent_across_resolutions():
    full = _subtitled_frame("Breaking news report live today")
    small = cv2.resize(full, (480, 270), interpolation=cv2.INTER_AREA)
    bands_full = source_captions.caption_lines_in_frame(full)
    bands_small = source_captions.caption_lines_in_frame(small)
    assert bands_full
    assert bands_small
    assert abs(bands_full[0][0] - bands_small[0][0]) < 0.05
    assert abs(bands_full[0][1] - bands_small[0][1]) < 0.05


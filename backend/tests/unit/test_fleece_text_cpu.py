"""CPU text detection for portrait exports, including installations with just OpenCV."""

from concurrent.futures import ThreadPoolExecutor
from importlib.util import find_spec
from threading import local
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from src.media import caption_paint as paint


@pytest.fixture
def portrait(monkeypatch):
    monkeypatch.setattr(paint, "_local", local())
    monkeypatch.setattr(paint, "fleece_job", lambda: True)
    monkeypatch.setenv("OPENVINO_TELEMETRY_OPTOUT", "1")
    image = np.full((1312, 736, 3), 20, np.uint8)
    cv2.putText(image, "Read this line", (70, 900), cv2.FONT_HERSHEY_DUPLEX, 2.0, (250, 250, 250), 4, cv2.LINE_AA)
    return image


def test_only_portrait_fleece_jobs_use_the_accelerator(portrait, monkeypatch):
    monkeypatch.setattr(paint, "_portrait_text", lambda image: pytest.fail("wrong detector"))
    monkeypatch.setattr(paint, "_text_model", lambda *_: SimpleNamespace(detect=lambda image: ([], [])))
    assert paint.detect_text(portrait[:256]) == []
    monkeypatch.setattr(paint, "fleece_job", lambda: False)
    assert paint.detect_text(portrait) == []


def test_other_jobs_do_not_reuse_fleece_text_results(portrait, monkeypatch):
    monkeypatch.setattr(paint, "_found", type(paint._found)())
    seen = []
    monkeypatch.setattr(paint, "detect_text", lambda image: seen.append(paint.fleece_job()) or [])
    for active in (True, False, True):
        monkeypatch.setattr(paint, "fleece_job", lambda: active)
        paint.detect_text_in_frame(portrait)
    assert seen == [True, False]


@pytest.mark.parametrize("missing", [True, False])
def test_missing_runtime_or_inference_failure_retries_the_same_frame(portrait, monkeypatch, missing):
    attempts = []

    def broken(*args, **kwargs):
        attempts.append(True)
        raise RuntimeError("inference failed")

    model = SimpleNamespace(create_infer_request=lambda: SimpleNamespace(infer=broken))
    monkeypatch.setattr(paint, "_portrait_model", lambda: None if missing else model)
    monkeypatch.setattr(paint, "fleece_job", lambda: False)
    expected = paint.detect_text(portrait)
    assert expected
    monkeypatch.setattr(paint, "fleece_job", lambda: True)
    for _ in range(2):
        assert paint.detect_text(portrait) == expected
    assert len(attempts) == (0 if missing else 1)


@pytest.mark.skipif(find_spec("openvino") is None, reason="requires the fleece extra")
def test_same_line_boxes_across_threads(portrait, monkeypatch):
    images = [portrait, np.roll(portrait, -300, axis=0), np.zeros_like(portrait)]
    monkeypatch.setattr(paint, "fleece_job", lambda: False)
    expected = [paint.detect_text(image) for image in images]
    assert expected[0] and expected[1] and not expected[2]
    monkeypatch.setattr(paint, "fleece_job", lambda: True)

    def actual(image):
        result = paint.detect_text(image)
        assert paint._local.portrait is not None
        return result

    with ThreadPoolExecutor(max_workers=3) as pool:
        assert list(pool.map(actual, images * 2)) == expected * 2

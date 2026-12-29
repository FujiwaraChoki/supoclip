"""CPU text detection for Fleece, including installations with just OpenCV."""

from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from importlib.util import find_spec
from threading import local
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from src.edit_fx import env
from src.media import caption_paint as paint


@pytest.fixture
def portrait(monkeypatch):
    monkeypatch.setattr(paint, "_local", local())
    monkeypatch.setattr(paint, "fleece_job", lambda: True)
    monkeypatch.setenv("OPENVINO_TELEMETRY_OPTOUT", "1")
    image = np.full((1312, 736, 3), 20, np.uint8)
    cv2.putText(image, "Read this line", (70, 900), cv2.FONT_HERSHEY_DUPLEX, 2.0, (250, 250, 250), 4, cv2.LINE_AA)
    return image


def test_only_known_sizes_in_fleece_jobs_use_the_accelerator(portrait, monkeypatch):
    monkeypatch.setattr(paint, "_cpu_text", lambda *_: pytest.fail("wrong detector"))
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


@pytest.mark.parametrize("width,height,rows", [(1080, 1920, 1280), (1920, 1080, 416)])
@pytest.mark.parametrize("enabled", [True, False])
def test_caption_tracking_preserves_job_context(tmp_path, monkeypatch, width, height, rows, enabled):
    import io
    import tempfile

    frame = np.zeros((rows, paint.TRACK_WIDTH, 3), np.uint8)
    stdout = tempfile.TemporaryFile(buffering=0)
    stdout.write(frame.tobytes())
    stdout.seek(0)
    proc = SimpleNamespace(
        stdout=stdout,
        stderr=io.BytesIO(b""),
        poll=lambda: 0,
        wait=lambda **_kw: 0,
        kill=lambda: None,
    )
    monkeypatch.setattr(paint.subprocess, "Popen", lambda *args, **kwargs: proc)
    observed = []

    def detect(strip):
        observed.append((paint.fleece_job(), strip.shape))
        return []

    def job():
        env.start_job(enabled)
        return paint.track_caption_boxes(tmp_path / "source.mp4", (0.1, 0.97), (0, 1), width, height, 1, detect)

    assert copy_context().run(job) == []
    assert observed == [(enabled, frame.shape)]
    assert (paint.TRACK_WIDTH, rows) in paint._CPU_SHAPES


@pytest.mark.parametrize("missing", [True, False])
def test_missing_runtime_or_inference_failure_retries_the_same_frame(portrait, monkeypatch, missing):
    attempts = []

    def broken(*args, **kwargs):
        attempts.append(True)
        raise RuntimeError("inference failed")

    model = SimpleNamespace(create_infer_request=lambda: SimpleNamespace(infer=broken))
    monkeypatch.setattr(paint, "_cpu_model", lambda size: None if missing else model)
    monkeypatch.setattr(paint, "fleece_job", lambda: False)
    expected = paint.detect_text(portrait)
    assert expected
    monkeypatch.setattr(paint, "fleece_job", lambda: True)
    for _ in range(2):
        assert paint.detect_text(portrait) == expected
    assert len(attempts) == (0 if missing else 1)


@pytest.mark.skipif(find_spec("openvino") is None, reason="requires the fleece extra")
@pytest.mark.parametrize("height", [1312, 1280, 416])
def test_same_line_boxes_across_threads(portrait, monkeypatch, height):
    text = np.roll(portrait, -600, axis=0)[:height]
    images = [text, np.roll(text, -100, axis=0), np.zeros_like(text)]
    monkeypatch.setattr(paint, "fleece_job", lambda: False)
    expected = [paint.detect_text(image) for image in images]
    assert expected[0] and expected[1] and not expected[2]
    monkeypatch.setattr(paint, "fleece_job", lambda: True)

    def actual(image):
        result = paint.detect_text(image)
        assert paint._local.cpu is not None
        return result

    with ThreadPoolExecutor(max_workers=3) as pool:
        assert list(pool.map(actual, images * 2)) == expected * 2


@pytest.mark.skipif(find_spec("openvino") is None, reason="requires the fleece extra")
def test_switching_shapes_on_one_thread_rebinds_the_detector(portrait, monkeypatch):
    frame = np.roll(portrait, -600, axis=0)
    images = [frame[:height] for height in (1312, 416, 1280, 1312)]
    monkeypatch.setattr(paint, "fleece_job", lambda: False)
    expected = [paint.detect_text(image) for image in images]
    monkeypatch.setattr(paint, "fleece_job", lambda: True)
    for image, lines in zip(images, expected):
        assert paint.detect_text(image) == lines
        assert paint._local.cpu is not None
        assert paint._local.cpu.size == (image.shape[1], image.shape[0])


@pytest.mark.skipif(find_spec("openvino") is None, reason="requires the fleece extra")
def test_packed_inference_handles_readonly_noncontiguous_float_and_blank(portrait, monkeypatch):
    text = np.roll(portrait, -600, axis=0)[:416]
    # Non-contiguous read-only view with a trailing extra column.
    padded = np.zeros((416, paint.TRACK_WIDTH + 8, 3), dtype=np.uint8)
    padded[:, :paint.TRACK_WIDTH] = text
    view = padded[:, :paint.TRACK_WIDTH]
    view.flags.writeable = False
    assert not view.flags["C_CONTIGUOUS"]

    monkeypatch.setattr(paint, "fleece_job", lambda: False)
    expected = paint.detect_text(view)
    assert expected

    monkeypatch.setattr(paint, "fleece_job", lambda: True)
    assert paint.detect_text(view) == expected
    runner = paint._local.cpu
    assert isinstance(runner, paint._CpuRunner)
    assert runner.in_buf is not None and runner.in_buf.shape == (1, 416, paint.TRACK_WIDTH, 3)
    assert runner.out_buf is not None and runner.out_buf.shape == (1, 208, paint.TRACK_WIDTH // 2, 4)
    assert runner.scores_buf is not None and runner.scores_buf.shape == (416, paint.TRACK_WIDTH)

    # Float32 input also stays on the accelerated path.
    assert paint.detect_text(text.astype(np.float32)) == expected

    # Blank frames short-circuit before invoking OpenCV postprocessing.
    blank = np.zeros_like(text)
    runner.detector = SimpleNamespace(detect=lambda *_: pytest.fail("should short-circuit empty map"))
    assert paint.detect_text(blank) == []


@pytest.mark.skipif(find_spec("openvino") is None, reason="requires the fleece extra")
def test_mismatched_digest_version_shape_and_errors_fall_back_to_plain_model(portrait, monkeypatch):
    import openvino as ov

    from src.media import _ppocr_ov

    core = ov.Core()
    plain = core.read_model(str(paint.TEXT_MODEL_PATH))
    text = np.roll(portrait, -600, axis=0)[:416]
    monkeypatch.setattr(paint, "fleece_job", lambda: False)
    expected = paint.detect_text(text)
    assert expected

    # Non-32-aligned shape leaves the network untouched.
    out, optimized = _ppocr_ov.rewrite_ppocrv3(ov, plain, paint.TEXT_MODEL_PATH, paint.TRACK_WIDTH, 100)
    assert out is plain and not optimized

    # Mismatched OpenVINO runtime version leaves the network untouched.
    fake_ov = SimpleNamespace(__version__="2027.0.0-12345-abc")
    out, optimized = _ppocr_ov.rewrite_ppocrv3(fake_ov, plain, paint.TEXT_MODEL_PATH, paint.TRACK_WIDTH, 416)
    assert out is plain and not optimized

    # Mismatched shipped ONNX digest compiles the plain NCHW model and preserves results.
    with monkeypatch.context() as mp:
        mp.setattr(_ppocr_ov, "MODEL_SHA256", "0" * 64)
        mp.setattr(paint, "_local", local())
        paint._cpu_model.cache_clear()
        try:
            mp.setattr(paint, "fleece_job", lambda: True)
            assert paint.detect_text(text) == expected
            runner = paint._local.cpu
            assert isinstance(runner, paint._CpuRunner)
            assert runner.in_buf is None and runner.scores_buf is None
            assert tuple(runner.request.get_input_tensor().shape) == (1, 3, 416, paint.TRACK_WIDTH)
        finally:
            paint._cpu_model.cache_clear()

    # Rewrite exception falls back to compiling the untouched model cleanly.
    with monkeypatch.context() as mp:
        mp.setattr(paint, "rewrite_ppocrv3", lambda *_: (_ for _ in ()).throw(RuntimeError("opset changed")))
        mp.setattr(paint, "_local", local())
        paint._cpu_model.cache_clear()
        try:
            mp.setattr(paint, "fleece_job", lambda: True)
            assert paint.detect_text(text) == expected
            runner = paint._local.cpu
            assert isinstance(runner, paint._CpuRunner)
            assert runner.in_buf is None and runner.scores_buf is None
        finally:
            paint._cpu_model.cache_clear()

    # Compile failure on the rewritten graph also retries on the untouched model.
    with monkeypatch.context() as mp:
        if paint._ov_core is None:
            paint._ov_core = ov.Core()
        real_compile = paint._ov_core.compile_model
        calls = []

        def flaky_compile(net, device, config):
            calls.append(tuple(net.input().get_shape()))
            if len(calls) == 1:
                raise RuntimeError("rewritten compile failed")
            return real_compile(net, device, config)

        mp.setattr(paint._ov_core, "compile_model", flaky_compile)
        mp.setattr(paint, "_local", local())
        paint._cpu_model.cache_clear()
        try:
            mp.setattr(paint, "fleece_job", lambda: True)
            assert paint.detect_text(text) == expected
            assert calls == [(1, 416, paint.TRACK_WIDTH, 3), (1, 3, 416, paint.TRACK_WIDTH)]
        finally:
            paint._cpu_model.cache_clear()


@pytest.mark.skipif(find_spec("openvino") is None, reason="requires the fleece extra")
@pytest.mark.parametrize("height", [416, 1280, 1312])
def test_small_generated_text_matches_reference_detector(monkeypatch, height):
    monkeypatch.setattr(paint, "_local", local())
    monkeypatch.setenv("OPENVINO_TELEMETRY_OPTOUT", "1")
    rng = np.random.default_rng(height)

    # 1) Multi-line small light text on dark noisy background.
    dark = rng.integers(15, 45, size=(height, paint.TRACK_WIDTH, 3), dtype=np.uint8)
    for idx, (scale, thick, label) in enumerate([(0.7, 2, "Small subtitle line one"), (0.95, 2, "SECOND LINE HERE"), (1.25, 3, "Lower caption")]):
        y = int(height * (0.22 + idx * 0.28))
        cv2.putText(dark, label, (48 + idx * 20, y), cv2.FONT_HERSHEY_DUPLEX, scale, (245, 245, 245), thick, cv2.LINE_AA)

    # 2) Small dark text on bright caption cards near top and bottom margins.
    card = np.full((height, paint.TRACK_WIDTH, 3), 60, dtype=np.uint8)
    for y0, scale, label in [(24, 0.75, "Top margin caption"), (height - 64, 0.85, "Bottom edge subtitle")]:
        cv2.rectangle(card, (36, y0), (paint.TRACK_WIDTH - 36, y0 + 42), (242, 242, 242), -1)
        cv2.putText(card, label, (52, y0 + 30), cv2.FONT_HERSHEY_SIMPLEX, scale, (18, 18, 18), 2, cv2.LINE_AA)

    # 3) Blank frame.
    blank = np.zeros((height, paint.TRACK_WIDTH, 3), dtype=np.uint8)

    cases = [dark, card, blank]
    monkeypatch.setattr(paint, "fleece_job", lambda: False)
    expected = [paint.detect_text(img) for img in cases]
    assert len(expected[0]) >= 3 and len(expected[1]) >= 2 and expected[2] == []

    monkeypatch.setattr(paint, "fleece_job", lambda: True)
    actual = [paint.detect_text(img) for img in cases]
    assert actual == expected
    assert isinstance(paint._local.cpu, paint._CpuRunner) and paint._local.cpu.scores_buf is not None


def test_stream_semaphore_bounds_concurrent_infer_calls(portrait, monkeypatch):
    import threading
    import time

    text = np.roll(portrait, -600, axis=0)[:416]
    active = 0
    peak = 0
    lock = threading.Lock()

    class FakeTensor:
        def __init__(self, shape):
            self.shape = shape
            self.data = np.zeros(shape, dtype=np.float32)

    class FakeRequest:
        def __init__(self):
            self._in = FakeTensor((1, 416, paint.TRACK_WIDTH, 3))
            self._out = FakeTensor((1, 208, paint.TRACK_WIDTH // 2, 4))

        def get_input_tensor(self):
            return self._in

        def get_output_tensor(self):
            return self._out

        def infer(self):
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
            time.sleep(0.02)
            with lock:
                active -= 1

    fake_model = SimpleNamespace(
        create_infer_request=FakeRequest,
        get_property=lambda name: 2 if name == "NUM_STREAMS" else None,
    )
    monkeypatch.setattr(paint, "_cpu_model", lambda size: fake_model)
    monkeypatch.setattr(paint, "_model_semaphores", {})
    monkeypatch.setattr(paint, "fleece_job", lambda: True)

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(paint.detect_text, [text] * 8))
    assert results == [[] for _ in range(8)]
    assert peak == 2

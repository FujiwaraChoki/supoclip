"""Text in a frame is looked for once, however often the framing asks."""

import numpy as np

from src.media import caption_paint


def test_the_same_pixels_are_read_once(monkeypatch):
    asked = []
    monkeypatch.setattr(caption_paint, "_found", type(caption_paint._found)())
    monkeypatch.setattr(caption_paint, "detect_text", lambda strip: asked.append(strip.shape) or [(0.1, 0.8, 0.9, 0.9)])
    frame = np.random.default_rng(1).integers(0, 255, (270, 480, 3), np.uint8)
    first = caption_paint.detect_text_in_frame(frame)
    first.append((0, 0, 1, 1))       # whoever asked may change its list
    assert caption_paint.detect_text_in_frame(frame.copy()) == [(0.1, 0.8, 0.9, 0.9)]
    assert len(asked) == 1
    caption_paint.detect_text_in_frame(frame[:, ::-1])
    caption_paint.detect_text_in_frame(frame.reshape(480, 270, 3))
    assert len(asked) == 3, "mirrored, or of another shape, it is another picture"


def test_it_forgets_the_oldest(monkeypatch):
    asked = []
    monkeypatch.setattr(caption_paint, "_found", type(caption_paint._found)())
    monkeypatch.setattr(caption_paint, "FRAMES_REMEMBERED", 2)
    monkeypatch.setattr(caption_paint, "detect_text", lambda strip: asked.append(1) or [])
    for shade in (1, 2, 3, 1):
        caption_paint.detect_text_in_frame(np.full((90, 160, 3), shade, np.uint8))
    assert len(asked) == 4 and len(caption_paint._found) == 2

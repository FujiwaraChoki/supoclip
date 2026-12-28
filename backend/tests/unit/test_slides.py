"""A drawing with text beside it is set anew for a phone: apart, above each other, large."""
import subprocess

import cv2
import numpy as np

from src.media.slides import CANVAS, cover_of, slides_of, with_slides

WIDTH, HEIGHT = 1920, 1080
TIMES = [(i + 0.5) / 3 for i in range(18)]


def drawn(*, figure=(60, 60, 150, 200), text=True, line=False, paper=(210, 210, 210)):
    frames = []
    for i in range(len(TIMES)):
        frame = np.full((270, 480, 3), paper, np.uint8)
        x0, y0, x1, y1 = figure
        frame[y0:y1, x0:x1] = (200, 80, 30)
        if text and i > 3:
            for row, words in enumerate(("Strong glutes", "are not just for", "aesthetics")):
                cv2.putText(frame, words, (230, 90 + 30 * row), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (20, 20, 20), 2)
        if line:
            cv2.line(frame, (x1, 100), (235, 90), (0, 0, 0), 2)
        frames.append(frame)
    return np.stack(frames)


FIT = {"start": 0.0, "end": 6.0, "kind": "fit", "reason": "text_card", "window": (1.0, 0.0)}


def test_a_drawing_and_its_text_stand_above_each_other():
    [slide] = slides_of([FIT], [], drawn(), TIMES, WIDTH, HEIGHT)
    (figure, above, _), (text, below, _) = slide.blocks
    assert figure[0] < text[0] and above[1] + above[3] < below[1]
    assert below[2] / text[2] > 1.25 * CANVAS[0] / WIDTH and below[1] + below[3] <= 1200
    assert all(abs(level - 210) <= 1 for level in slide.colour)


def test_a_figure_cut_off_by_the_edge_stands_on_the_edge():
    [slide] = slides_of([FIT], [], drawn(figure=(60, 60, 150, 270)), TIMES, WIDTH, HEIGHT)
    (text, above, _), (figure, below, _) = slide.blocks
    assert text[0] > figure[0] and below[1] + below[3] == CANVAS[1] and above[1] + above[3] < below[1]


def test_a_hand_that_reaches_under_the_text_is_not_shown_twice():
    frames = drawn()
    frames[:, 180:190, 150:260] = (200, 80, 30)
    [slide] = slides_of([FIT], [], frames, TIMES, WIDTH, HEIGHT)
    assert len(slide.blocks) == 2
    for (x, y, w, h), _, others in slide.blocks:
        cut = frames[-1, y // 4:(y + h) // 4, x // 4:(x + w) // 4].copy()
        for a, b, c, d in others:
            cut[b // 4:(b + d) // 4 + 1, a // 4:(a + c) // 4 + 1] = 210
        blue, dark = bool((cut[..., 0].astype(int) - cut[..., 2] > 60).any()), bool((cut.max(axis=2) < 60).any())
        assert blue != dark         # the figure or the text, never a bit of both


def test_what_belongs_together_or_fills_the_picture_stays():
    noise = np.random.default_rng(1).integers(0, 255, (len(TIMES), 270, 480, 3), np.uint8)
    assert slides_of([FIT], [], noise, TIMES, WIDTH, HEIGHT) == []
    shade = drawn().astype(np.int16) + np.linspace(-25, 25, 480).astype(np.int16)[None, None, :, None]
    assert slides_of([FIT], [], shade.clip(0, 255).astype(np.uint8), TIMES, WIDTH, HEIGHT) == []
    assert slides_of([FIT], [], drawn(figure=(10, 0, 150, 270), line=True), TIMES, WIDTH, HEIGHT) == []
    assert slides_of([{**FIT, "kind": "cover"}], [], drawn(), TIMES, WIDTH, HEIGHT) == []


def test_the_filter_shows_the_slide_only_while_it_lasts(tmp_path):
    source = tmp_path / "in.mp4"
    out = cv2.VideoWriter(str(source), cv2.VideoWriter_fourcc(*"mp4v"), 10, (480, 270))
    for t in range(60):
        out.write(drawn()[-1])
    out.release()
    [slide] = slides_of([{**FIT, "start": 2.0, "end": 4.0}], [], drawn(), TIMES, 480, 270)
    graph, mode = with_slides("scale=1080:1920,hue=s=0", "vf", [slide])
    assert mode == "complex" and graph.count("[0:v]") == 1
    result = tmp_path / "out.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(source), "-filter_complex", graph, "-map", "[vout]", "-preset", "ultrafast", str(result)], check=True)
    video = cv2.VideoCapture(str(result))
    seen = []
    while (frame := video.read())[0]:
        seen.append(int(np.ptp(frame[1].astype(np.int16), axis=2).max()) > 60)     # the figure is blue only on the slide
    assert len(seen) == 60 and seen == [20 <= i < 40 for i in range(60)]


def test_a_cover_that_never_changes_stands_as_a_card():
    rng = np.random.default_rng(1)
    cover = rng.integers(0, 255, (180, 320, 3), dtype=np.uint8)
    slide = cover_of([cover] * 40, 20.0, 1920, 1080)
    assert slide is not None and (slide.start, slide.end) == (0.0, 20.0) and slide.cover
    ((source, (left, top, width, height), others),) = slide.blocks
    assert source == (0, 0, 1920, 1080) and not others
    assert left > 0 and left * 2 + width == 1080 and top >= 290 and top + height <= 1190
    assert abs(width / height - 16 / 9) < 0.02


def test_a_picture_in_which_somebody_moves_is_no_cover():
    rng = np.random.default_rng(1)
    still = rng.integers(0, 255, (180, 320, 3), dtype=np.uint8)
    frames = [still.copy() for _ in range(40)]
    frames[25][60:80, 100:120] = 0        # a mouth, once
    assert cover_of(frames, 20.0, 1920, 1080) is None
    assert cover_of([still] * 2, 20.0, 1920, 1080) is None

"""A speaker beside big words: two large panels instead of a strip."""
import cv2
import numpy as np
import pytest

from src.media import aim, titles

WIDTH, HEIGHT = 1920, 1080
TIMES = [i / 3 for i in range(18)]
FACES = [(t, [(420, 200, 200, 260)]) for t in TIMES]
SPEAKER = {"start": 0.0, "end": 6.0, "kind": "face", "reason": "confident_subject"}


def frames(*lines, x=300):
    frame = np.full((270, 480, 3), 60, np.uint8)
    for row, text in enumerate(lines):
        cv2.putText(frame, text, (x, 70 + 34 * row), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (255, 255, 255), 2)
    return [frame] * len(TIMES)


def apart(shown, title, said=""):
    entry = {**SPEAKER, "kind": "fit", "reason": "titled_speaker", "window": (1.0, 0.0), "aimed": title}
    words = [{"text": word, "start": i / 4, "end": i / 4 + 0.2} for i, word in enumerate(said.split())]
    [out] = aim._titles_apart([entry], [SPEAKER], shown, TIMES, FACES, words, WIDTH, 606)
    return out


def test_words_beside_a_speaker_get_a_panel_above_them():
    out = apart(frames("Sold: 153", "Fees: 33"), "Sold: 153 Fees: 33")
    (text, above, _), (body, below, _) = out["stack"]
    assert above[:3] == (0, 0, 1080) and below[1] == above[3] and below[1] + below[3] == 1920
    assert text[0] >= 620 and text[0] <= 1200 and text[0] + text[2] <= WIDTH        # all the words, none of the face
    assert body[0] <= 420 and 620 <= body[0] + body[2] < 1200                       # all of the face, none of the words
    for source, place in ((text, above), (body, below)):
        assert source[2] / source[3] == pytest.approx(place[2] / place[3], rel=0.02)


def test_one_line_that_the_captions_say_too_is_left_out():
    assert apart(frames("take 100"), "take 100", "you want to take 100 dollars") == SPEAKER
    assert "stack" in apart(frames("rule 3"), "rule 3", "you want to take 100 dollars")


def test_words_across_the_speaker_stay_as_they_are():
    out = apart(frames("take 100 dollars", x=60), "take 100 dollars")
    assert out["reason"] == "titled_speaker" and "stack" not in out


def test_beside_big_words_a_close_face_moves_over():
    (text, above, _), (body, below, _) = titles.panels((0.018, 0.167, 0.432, 0.503), (0.471, 0.205, 0.671, 0.753), 1920, 960)
    assert text[0] + text[2] <= 0.471 * 1920 and body[0] >= 0.432 * 1920 and body[0] <= 0.471 * 1920
    middle = (0.571 * 1920 - body[0]) / body[2]
    assert 0.29 <= middle <= 0.71 and above[3] + below[3] == 1920


def test_a_passage_under_the_speaker_gets_the_full_width_below_them():
    (body, above, _), (text, below, _) = titles.panels((0.024, 0.714, 0.971, 0.964), (0.437, 0.175, 0.5, 0.315), 1920, 1080)
    assert above[1] == 0 and below[1] == above[3] and above[3] + below[3] == 1920 and above[3] > 1500
    assert body[1] + body[3] <= 0.714 * 1080 and text[1] <= 0.714 * 1080 and text[1] + text[3] >= 0.964 * 1080
    assert body[0] < 0.437 * 1920 and body[0] + body[2] > 0.5 * 1920
    for source, place in ((text, below), (body, above)):
        assert source[2] / source[3] == pytest.approx(place[2] / place[3], rel=0.02)


def test_a_speaker_who_walks_stays_in_their_panel(tmp_path):
    import subprocess

    from src.media import slides

    words, face = (0.024, 0.714, 0.971, 0.964), (0.437, 0.175, 0.5, 0.315)
    blocks = titles.panels(words, face, 1920, 1080)
    still = [(i / 2, [(840, 190, 120, 150)]) for i in range(12)]
    assert titles.following(blocks, words, face, still, 0.0, 6.0, 1920) == blocks
    walks = [(i / 2, [(840 + 60 * max(0, i - 4), 190, 120, 150)]) for i in range(12)]
    moved = titles.following(blocks, words, face, walks, 0.0, 6.0, 1920)
    keys, _, wide, _ = moved[0][0]
    assert moved[1] == blocks[1] and keys[0][1] < keys[-1][1]
    assert keys[-1][1] + 0.1 * wide < 840 + 60 * 7 + 60 < keys[-1][1] + 0.9 * wide
    # ffmpeg reads the moving crop.
    graph, mode = slides.with_slides("scale=1080:1920", "simple", [slides.Slide(0.0, 6.0, (0, 0, 0), moved)])
    assert mode == "complex"
    out = tmp_path / "out.png"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=1920x1080:d=1:r=5", "-filter_complex", graph,
                    "-map", "[vout]", "-frames:v", "2", "-update", "1", str(out)], check=True)
    assert out.stat().st_size > 1000


def test_a_still_crop_moves_over_for_a_face_at_its_edge():
    def shot(x):
        return {"start": 0.0, "end": 4.0, "kind": "cover", "reason": "no_reliable_close_subject", "x": x, "fill_x": x, "aimed": "Presenter beside a car"}
    faces = [(i / 3, [(700 - 8 * i, 200, 90, 110)]) for i in range(12)]        # drifts to 612; the crop begins at 657
    entry = shot(0.5)
    aim._keep_faces_in([entry], faces, 1920, 606)
    assert entry["x"] * 1920 - 303 <= 625
    for kept, there in ((shot(0.5), [(t, [(900, 200, 90, 110)]) for t, _ in faces]), (shot(0.9), faces)):      # inside already; somebody else, far away
        before = dict(kept)
        aim._keep_faces_in([kept], there, 1920, 606)
        assert kept == before


def verse(paper=(250, 250, 250), tall=78, text=True):
    frame = np.random.default_rng(3).integers(30, 110, (270, 480, 3), dtype=np.uint8)
    cv2.rectangle(frame, (6, 262 - tall), (474, 262), paper, -1)
    cv2.rectangle(frame, (9, 265 - tall), (471, 259), (0, 0, 0), 2)
    if text:
        cv2.putText(frame, "Did God really say you must not eat", (16, 285 - tall), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (10, 10, 10) if sum(paper) > 380 else (250, 250, 250), 1)
    return frame


def test_a_verse_in_a_box_is_shown_below_the_speaker_even_when_it_is_read_out():
    assert titles.on_a_plate(verse()) and titles.on_a_plate(verse(paper=(180, 20, 20)))
    assert not titles.on_a_plate(verse(text=False))               # a table
    assert not titles.on_a_plate(verse(tall=20))                  # a line of subtitles in its bar
    assert not titles.on_a_plate(frames("take 100")[0])           # a plain wall
    shots = [(0, 0.0, 6.0)]
    assert aim._on_plates(shots, [SPEAKER], [verse()] * len(TIMES), TIMES) == {0}
    [out] = aim._apply([SPEAKER], shots, {}, {"shots": []}, WIDTH, 606, FACES, {0: "did god really say you must not eat"}, (), {0})
    assert (out["kind"], out["reason"]) == ("fit", "titled_speaker")
    [out] = aim._titles_apart([out], [SPEAKER], [verse()] * len(TIMES), TIMES, FACES, [], WIDTH, 606)
    (_, above, _), (_, below, _) = out["stack"]
    assert above[1] == 0 and below[1] == above[3]


def test_faces_in_the_audience_are_no_speaker(monkeypatch):
    from src.media import caption_paint

    monkeypatch.setattr(caption_paint, "detect_text_in_frame", lambda frame: [(0.7, 0.8, 0.95, 0.9), (0.7, 0.6, 0.95, 0.7)])
    monkeypatch.setattr(caption_paint, "join_pieces", lambda lines, shape: lines)
    times = [i / 3 for i in range(30)]
    frames = [np.zeros((90, 160, 3), np.uint8)] * 30

    def seen(places):
        return titles.words_and_face(frames, times, [(t, [(x, 200, 90, 110)]) for t, x in zip(times, places)], 0.0, 10.0, 1920, 1080)

    assert seen([600 + 20 * i for i in range(30)]) is not None, "somebody who walks"
    assert seen([100, 1500, 700, 300, 1700, 900] * 5) is None


def test_a_page_beside_the_speaker_counts_and_the_sign_on_the_other_wall_does_not():
    shown = [frame.copy() for frame in frames("Q2: 1.8B", "FY: 7.6B", "Est: 1.7")]
    for frame in shown:
        cv2.putText(frame, "ABC", (4, 240), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (255, 255, 255), 2)
    page, _, rows = titles.words_and_face(shown, TIMES, FACES, 0.0, 6.0, WIDTH, HEIGHT)
    assert rows == 3 and page[0] > 0.55
    [sign_and_line] = [titles.words_and_face(f, TIMES, FACES, 0.0, 6.0, WIDTH, HEIGHT) for f in [[
        cv2.putText(frame.copy(), "ABC", (4, 240), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (255, 255, 255), 2) for frame in frames("Sold: 153", "Fees: 33")]]]
    assert sign_and_line[0][0] < 0.1, "two lines are no page"


def test_a_page_as_tall_as_the_picture_stays_inside_it():
    for words, face in (((.415, .12, .945, .98), (.165, .33, .30, .60)), ((.70, .10, .955, .95), (.24, .3, .41, .66))):
        for (x, y, w, h), _, _ in titles.panels(words, face, 1920, 760):
            assert x >= 0 and y >= 0 and x + w <= 1920 and y + h <= 760


def test_a_banner_under_a_speaker_is_measured_without_the_signs_on_the_wall():
    """The name of the channel hangs behind them: with it the banner reached over half of the picture, and they were shown as a strip."""
    frame = np.full((270, 480, 3), 60, np.uint8)
    cv2.putText(frame, "ABC", (330, 140), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (255, 255, 255), 2)
    cv2.putText(frame, "CEO ON FRONTIER MODELS", (30, 215), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (255, 255, 255), 2)
    banner, face, _ = titles.words_and_face([frame] * len(TIMES), TIMES, FACES, 0.0, 6.0, WIDTH, HEIGHT)
    assert banner[1] > 0.65 and titles.runs_under(banner, face) and titles.panels(banner, face, WIDTH, HEIGHT) is not None

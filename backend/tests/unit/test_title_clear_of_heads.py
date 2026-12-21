"""The burned-in hook title never sits on a speaker's eyes: it goes beneath a head it would cover at the top
(``media.caption_placement``), and a place the layout or the user chose is left alone."""

import re
import subprocess

import numpy as np
import pytest

from src import video_utils
from src.caption_templates import get_template
from src.media import caption_placement as cp
from src.media import captions
from src.media.caption_placement import TitlePlacement, head_cuts, heads_in_composed_picture, place_title
from src.media.captions import build_assemblyai_ass_subtitles, build_hook_title_ass

# A speaker framed against the top edge of a full-height crop: forehead to chin from 4 % to 20 % of the height.
HEAD_AT_TOP = (0.30, 0.04, 0.40, 0.16)
# The same speaker in a wider shot: the head sits below the title's place.
HEAD_BELOW = (0.38, 0.30, 0.24, 0.10)
BLOCK = dict(home_top=0.12, block_width=0.80, block_height=0.08, start=0.12, end=4.0)


def _shot(head, start=0.0, end=4.0):
    return [(index / 4, [head]) for index in range(int(start * 4), int(end * 4))]


def test_a_title_stays_at_the_top_when_no_head_is_there():
    assert place_title([], **BLOCK) == TitlePlacement(0.12, "top", 4.0)
    assert place_title(_shot(HEAD_BELOW), **BLOCK) == TitlePlacement(0.12, "top", 4.0)
    # A picture without people (a slide, a game) has samples but no heads.
    assert place_title([(index / 4, []) for index in range(16)], **BLOCK).slot == "top"


def test_a_title_on_a_head_goes_right_beneath_it():
    placed = place_title(_shot(HEAD_AT_TOP), caption_top=0.76, **BLOCK)
    assert placed.slot == "beneath" and placed.end == 4.0
    assert placed.top == pytest.approx(0.04 + 0.16 + cp.GAP)             # under the chin, with a gap
    assert placed.top + 0.08 <= cp.BENEATH_MAX


def test_a_head_seen_for_a_moment_does_not_move_the_title():
    # Three of sixteen samples (under a quarter): a head bobbing into the title's rows, a flash cut.
    samples = _shot(HEAD_BELOW, 0, 2.5) + _shot(HEAD_AT_TOP, 2.5, 3.25) + _shot(HEAD_BELOW, 3.25, 4.0)
    assert place_title(samples, **BLOCK) == TitlePlacement(0.12, "top", 4.0)


def test_a_title_leaves_before_a_last_shot_that_puts_a_face_under_it():
    samples = _shot(HEAD_BELOW, 0, 3.25) + _shot(HEAD_AT_TOP, 3.25, 4.0)
    assert place_title(samples, **BLOCK) == TitlePlacement(0.12, "top", 3.25)
    # Also when the first shot's hair reaches the title and there is no room beneath that head.
    samples = _shot((0.30, 0.20, 0.40, 0.32), 0, 3.25) + _shot(HEAD_AT_TOP, 3.25, 4.0)
    assert place_title(samples, caption_top=0.55, **BLOCK) == TitlePlacement(0.12, "top", 3.25)
    # One sample is a detector slip as likely as a shot.
    samples = _shot(HEAD_BELOW, 0, 3.75) + _shot(HEAD_AT_TOP, 3.75, 4.0)
    assert place_title(samples, **BLOCK).end == 4.0


def test_people_in_the_background_do_not_move_the_title():
    small = (0.45, 0.13, 0.05, 0.04)                                       # 4 % of the height
    assert place_title(_shot(small), **BLOCK).slot == "top"


def test_a_title_barely_touching_a_head_stays():
    # The title's rows start at 12 %; this forehead reaches 1.5 % into them (under 18 % of the face).
    grazing = (0.30, 0.0, 0.40, 0.135)
    assert place_title(_shot(grazing), **BLOCK).slot == "top"


def _card(placed, block_height=0.08):
    return (0.1, placed.top, 0.8, block_height * placed.scale)


def test_without_room_beneath_the_title_goes_where_it_hides_least():
    # An extreme close-up: the chin is at 58 %, a title beneath would end past the limit for one beneath a head. Below
    # the chin is still the clear place, above the platform's own controls.
    close_up = (0.1, -0.02, 0.8, 0.60)
    placed = place_title(_shot(close_up), **BLOCK)
    assert placed.slot != "top" and placed.top >= 0.50 and placed.top + 0.08 <= cp.BOTTOM_MAX
    assert not cp.covers(_card(placed), close_up)
    # Captions just under the chin: the title goes below them, never on them.
    captions_at = (0.49, 0.55)
    close_up = (0.15, 0.02, 0.7, 0.46)
    placed = place_title(_shot(close_up), caption_top=captions_at[0], caption_rows=[captions_at], **BLOCK)
    assert placed.slot == "clear" and placed.top >= captions_at[1] + cp.GAP - 1e-6
    # Nothing is known about how far down the captions reach: everything from their top on is taken.
    assert place_title(_shot(HEAD_AT_TOP), caption_top=0.21, **BLOCK).slot == "top"
    assert place_title(_shot(HEAD_AT_TOP), caption_top=0.34, **BLOCK).slot == "beneath"


def test_a_face_filling_the_frame_gets_the_title_on_its_forehead_not_its_eyes():
    face = (0.0, 0.10, 1.0, 0.80)          # eyes at 32-50 %, nose and mouth at 50-84 %
    placed = place_title(_shot(face), caption_top=0.74, caption_rows=[(0.74, 0.80)], **{**BLOCK, "home_top": 0.38})
    eyes = (face[1] + cp.EYES[0] * face[3], face[1] + cp.EYES[1] * face[3])
    assert placed.slot == "clear" and placed.top + 0.08 <= eyes[0] + 1e-6


def test_a_title_across_the_eyes_of_a_large_face_counts_as_covering_it():
    # The title hides 13 % of the face, under the share that counts for a whole face, and both eyes.
    face = (0.15, -0.09, 0.70, 0.60)
    card = (0.1, 0.12, 0.8, 0.08)
    assert cp._covered_share(card, face) < cp.COVER_SHARE and cp.covers(card, face)
    assert place_title(_shot(face), **BLOCK).slot == "beneath"


def test_the_title_shrinks_when_only_a_smaller_one_fits_clear_of_the_face():
    # Three lines do not fit between the mouth and the captions; a size smaller they only touch the chin.
    face, rows = (0.1, -0.05, 0.8, 0.45), [(0.52, 1.0)]
    block = {**BLOCK, "block_height": 0.18}
    placed = place_title(_shot(face), caption_top=0.52, caption_rows=rows, smaller=(cp.SMALLER,), **block)
    assert placed.scale == cp.SMALLER and placed.top + 0.18 * placed.scale <= 0.50 + 1e-6
    assert not cp.covers(_card(placed, 0.18), face)


def test_a_title_over_the_hair_goes_beneath_when_there_is_room_and_stays_otherwise():
    low_brow = (0.30, 0.19, 0.40, 0.24)                                     # hair from 11 % of the height
    placed = place_title(_shot(low_brow), **BLOCK)
    assert placed.slot == "beneath" and placed.top == pytest.approx(0.45)
    assert place_title(_shot(low_brow), leave_hair=False, **BLOCK).slot == "top"   # a title on a panel seam
    # No room beneath: over the hair, at full size and for its whole time.
    assert place_title(_shot(low_brow), caption_top=0.42, caption_rows=[(0.42, 0.48)], smaller=(cp.SMALLER,),
                       **BLOCK) == TitlePlacement(0.12, "top", 4.0)


def test_a_large_head_above_the_captions_gets_the_title_as_low_as_the_captions_allow():
    # The upper tile of a stacked call: the face reaches 35 % of the height, the captions sit on the seam.
    large = (0.25, 0.10, 0.50, 0.25)
    placed = place_title(_shot(large), caption_top=0.476, **{**BLOCK, "block_height": 0.10})
    # Right beneath the chin (37 %) the title would run into the captions: it ends a gap above them instead,
    # touching the chin (under 18 % of the face), with the eyes and the mouth clear.
    assert placed.slot == "beneath" and placed.top == pytest.approx(0.476 - cp.GAP - 0.10)
    # A head that such a title would still cover: the title goes below the captions.
    placed = place_title(_shot((0.25, 0.10, 0.50, 0.34)), caption_top=0.476, caption_rows=[(0.476, 0.524)],
                         **{**BLOCK, "block_height": 0.10})
    assert placed.slot == "clear" and placed.top >= 0.524 + cp.GAP - 1e-6


def test_beneath_one_head_is_never_on_another():
    # A second person lower in the frame, where "beneath" would be.
    lower = (0.30, 0.20, 0.40, 0.16)
    both = [(index / 4, [HEAD_AT_TOP, lower]) for index in range(16)]
    placed = place_title(both, **BLOCK)
    assert placed.slot == "beneath" and placed.top == pytest.approx(0.38)


def test_beneath_a_head_the_title_goes_below_text_the_source_burned_in():
    # The source writes its own line at 40-53 % of the height, where "beneath the chin" would be.
    placed = place_title(_shot((0.30, 0.04, 0.40, 0.34)), avoid=[(0.40, 0.53)], **BLOCK)
    assert placed.slot == "beneath" and placed.top == pytest.approx(0.55)
    # Text that is not in the way changes nothing.
    assert place_title(_shot(HEAD_AT_TOP), avoid=[(0.40, 0.53)], **BLOCK).top == pytest.approx(0.22)
    # No room below the text: over the text rather than back onto the face.
    placed = place_title(_shot((0.30, 0.04, 0.40, 0.34)), avoid=[(0.40, 0.63)], **BLOCK)
    assert placed.slot == "beneath" and placed.top == pytest.approx(0.40)
    # Captions in the room below the text: the same.
    placed = place_title(_shot((0.30, 0.04, 0.40, 0.34)), avoid=[(0.40, 0.53)], caption_top=0.62, **BLOCK)
    assert placed.slot == "beneath" and placed.top == pytest.approx(0.40)


def test_a_title_that_fits_until_a_cut_leaves_at_the_cut():
    # A close-up for 3 s, then a shot whose head is where "beneath" would be.
    samples = _shot(HEAD_AT_TOP, 0, 3.0) + _shot((0.30, 0.26, 0.40, 0.16), 3.0, 4.0)
    assert head_cuts(samples) == [3.0]
    placed = place_title(samples, **BLOCK)
    assert placed == TitlePlacement(pytest.approx(0.22), "beneath", 3.0)
    # A cut in the first 2.2 s would take the title away too early: one place for both shots, to the end.
    late_head = (0.30, 0.26, 0.40, 0.16)
    placed = place_title(_shot(HEAD_AT_TOP, 0, 1.5) + _shot(late_head, 1.5, 4.0), **BLOCK)
    assert placed.end == 4.0 and not any(cp.covers(_card(placed), head) for head in (HEAD_AT_TOP, late_head))


def test_a_title_clear_until_a_cut_leaves_before_the_face_that_fills_the_frame():
    # Nobody under the title for 3 s; then a face that leaves no clear place in any shot-wide compromise.
    samples = _shot((0.30, 0.45, 0.40, 0.40), 0, 3.0) + _shot((0.0, -0.05, 1.0, 0.60), 3.0, 4.0)
    placed = place_title(samples, caption_top=0.62, caption_rows=[(0.62, 1.0)], **BLOCK)
    assert placed == TitlePlacement(0.12, "top", 3.0)


def test_a_wide_opening_shot_then_a_close_up_moves_the_title_for_the_close_up():
    # 0.7 s of a wide shot (a small head, not under the title), then the close-up for the rest.
    samples = _shot((0.44, 0.24, 0.12, 0.06), 0, 0.75) + _shot(HEAD_AT_TOP, 0.75, 4.0)
    placed = place_title(samples, caption_top=0.76, **BLOCK)
    assert placed.slot == "beneath" and placed.end == 4.0 and placed.top == pytest.approx(0.22)


# --- the ASS the renderer burns --------------------------------------------------------------------------------

def _title_event(**kwargs):
    _style, events = build_hook_title_ass(
        "Seven small habits that change a morning", get_template("default"), 1080, 1920, 48.0, "TikTokSans-Bold",
        60, **kwargs)
    return events[-1]


def test_the_title_keeps_its_place_and_its_time_without_heads():
    plain = _title_event()
    assert "\\pos(" not in plain and "0:00:04.00" in plain
    assert _title_event(heads=[]) == plain
    assert _title_event(heads=_shot(HEAD_BELOW)) == plain


def test_the_burned_title_is_drawn_beneath_the_head():
    report = {}
    event = _title_event(heads=_shot(HEAD_AT_TOP), caption_top=0.76, placed=report)
    x, y = map(int, re.search(r"\\an8\\pos\((\d+),(\d+)\)", event).groups())
    assert x == 540 and y == round(1920 * 0.22)                             # top edge under the chin
    assert report == {"beneath_head": {"top_y": 0.22, "end": 4.0}}
    # Same words, same look: only the position changes.
    strip = lambda text: re.sub(r"\\an8\\pos\(\d+,\d+\)", "", text)
    assert strip(event) == _title_event()


def test_a_clear_position_given_by_the_layout_and_any_given_by_the_user_is_kept():
    heads = _shot(HEAD_AT_TOP)
    assert _title_event(heads=heads, center_y=0.5) == _title_event(center_y=0.5)             # a clear stacked seam
    assert _title_event(heads=heads, position_y=0.94) == _title_event(position_y=0.94)       # under a reaction panel
    style = {"base_px": 80, "x": 0.0, "y": 0.0, "scale": 1}
    assert _title_event(heads=heads, editor_style=style) == _title_event(editor_style=style)  # the studio


def test_a_camera_panel_title_leaves_the_edge_for_a_face_that_reaches_it():
    # The title sits on the camera panel's lower edge (32 %), where this face's mouth is.
    report = {}
    event = _title_event(heads=_shot((0.35, 0.08, 0.30, 0.26)), center_y=0.32, caption_top=0.76, placed=report)
    top = int(re.search(r"\\an8\\pos\(540,(\d+)\)", event).group(1)) / 1920
    assert top >= 0.34 and report["beneath_head"]["top_y"] == pytest.approx(top, abs=1e-3)


def test_a_smaller_title_is_drawn_smaller_with_its_outline():
    kwargs = dict(heads=_shot((0.1, -0.05, 0.8, 0.45)), caption_top=0.45, caption_bands=[(0.45, 1.0)])
    report = {}
    event = _title_event(placed=report, **kwargs)
    size = int(re.search(r"\\fs(\d+)", event).group(1))
    assert report["clear"]["scale"] == cp.SMALLER and "\\bord" in event
    assert size == round(int(build_hook_title_ass("Seven small habits that change a morning", get_template("default"), 1080,
                                                  1920, 48.0, "TikTokSans-Bold", 60)[0].split(",")[2]) * cp.SMALLER)


def _ass(tmp_path, monkeypatch, **kwargs):
    words = [{"text": text, "start": 200 + 600 * index, "end": 700 + 600 * index, "confidence": 0.99}
             for index, text in enumerate("these drawn words are only here for a test of caption rows".split())]
    monkeypatch.setattr(captions, "load_cached_transcript_data", lambda _path: {"words": words})
    out = tmp_path / "captions.ass"
    assert build_assemblyai_ass_subtitles(tmp_path / "clip.mp4", 0.0, 10.0, 1080, 1920, out, **kwargs)
    return out.read_text(encoding="utf-8")


def test_the_title_beneath_a_head_stays_clear_of_the_captions(tmp_path, monkeypatch):
    heads = _shot(HEAD_AT_TOP)
    report = {}
    text = _ass(tmp_path, monkeypatch, hook_title="A title", hook_heads=heads, caption_layout_report=report)
    assert "\\an8\\pos(540,422)" in text and report["hook_placement"] == {"beneath_head": {"top_y": 0.22, "end": 4.0}}
    # Captions set high by the user leave less room beneath a larger head: the title ends a gap above them.
    large = _shot((0.30, 0.04, 0.40, 0.24))
    assert "\\an8\\pos(540,576)" in _ass(tmp_path, monkeypatch, hook_title="A title", hook_heads=large)
    high = _ass(tmp_path, monkeypatch, hook_title="A title", hook_heads=large, position_y_override=0.42)
    top = int(re.search(r"\\an8\\pos\(540,(\d+)\)", high).group(1))
    caption_line_top = int(re.search(r",Default,.*?\\pos\(540,(\d+)\)", high).group(1)) - int(62 * 1.5) // 2
    assert top < 576 and top + 84 + 2 * 14 == pytest.approx(caption_line_top - cp.GAP * 1920, abs=2)
    # A caption row of its own inside the title's seconds (a stacked two-shot's seam) counts as well ...
    seam = _ass(tmp_path, monkeypatch, hook_title="A title", hook_heads=heads, caption_rows=[(0.0, 10.0, 500)])
    assert int(re.search(r"\\an8\\pos\(540,(\d+)\)", seam).group(1)) >= 500 + int(62 * 1.5) // 2 + cp.GAP * 1920 - 1
    # ... unless that row only starts once the title has gone.
    later = _ass(tmp_path, monkeypatch, hook_title="A title", hook_heads=heads, caption_rows=[(0.0, 10.0, 500)],
                 caption_rows_after_hook=True)
    assert "\\an8\\pos(540,422)" in later


def test_captions_are_the_same_wherever_the_title_goes(tmp_path, monkeypatch):
    lines = lambda text: [line for line in text.splitlines() if ",Default," in line]
    assert lines(_ass(tmp_path, monkeypatch, hook_title="A title", hook_heads=_shot(HEAD_AT_TOP))) == lines(
        _ass(tmp_path, monkeypatch, hook_title="A title"))


# --- a stacked two-shot: the title and the captions both want the seam -----------------------------------------

# Two people stacked: one head high in each half of the frame.
PAIR_HEADS = [(index / 4, [(0.36, 0.06, 0.28, 0.15), (0.36, 0.58, 0.28, 0.15)]) for index in range(16)]
SEAM = dict(hook_title="A title on the seam", hook_center_y=0.5, caption_rows=[(0.0, 10.0, 960)],
            caption_rows_after_hook=True)


def _caption_rows(text):
    rows = {}
    for line in text.splitlines():
        if ",Default," in line:
            rows.setdefault(int(re.search(r"\\pos\(\d+,(\d+)\)", line).group(1)), []).append(line[12:22])
    return rows


def test_above_a_caption_row_only_where_no_head_is():
    block = dict(row_top=0.476, block_width=0.7, block_height=0.10, start=0.12, end=4.0)
    assert cp.title_above_row(PAIR_HEADS, **block) == pytest.approx(0.476 - cp.GAP - 0.10)
    assert cp.title_above_row([], **block) is None                        # nothing known about the picture
    # The upper person sits low in their half: the title would be on their face.
    low = [(index / 4, [(0.36, 0.30, 0.28, 0.15), (0.36, 0.58, 0.28, 0.15)]) for index in range(16)]
    assert cp.title_above_row(low, **block) is None
    # A title too tall for the room above the row.
    assert cp.title_above_row(PAIR_HEADS, **{**block, "block_height": 0.5}) is None


def test_captions_keep_the_seam_from_the_first_word_and_the_title_sits_above_them(tmp_path, monkeypatch):
    report = {}
    text = _ass(tmp_path, monkeypatch, hook_heads=PAIR_HEADS, caption_layout_report=report, **SEAM)
    assert set(_caption_rows(text)) == {960}                               # every line on the seam: no jump at 4 s
    title = next(line for line in text.splitlines() if ",Hook," in line)
    top = int(re.search(r"\\an8\\pos\(540,(\d+)\)", title).group(1))
    assert report["hook_placement"] == {"above_row": round(top / 1920, 4)}
    # The title ends above the caption line with a gap, and starts below the upper person's chin.
    caption_line_top = 960 - int(62 * 1.5) // 2
    title_height = 84 + 2 * (10 + 4)                                       # one line, its outline and shadow
    assert (0.06 + 0.15) * 1920 < top and top + title_height == pytest.approx(caption_line_top - cp.GAP * 1920, abs=2)
    assert "0:00:04.00" in title                                           # shown as long as before


def test_without_a_look_at_the_picture_the_title_keeps_the_seam_as_before(tmp_path, monkeypatch):
    before = _ass(tmp_path, monkeypatch, **SEAM)
    assert "\\an5\\pos(540,960)" in before and len(_caption_rows(before)) == 2   # clip row, then the seam
    assert _ass(tmp_path, monkeypatch, hook_heads=None, **SEAM) == before
    assert _ass(tmp_path, monkeypatch, hook_heads=[], **SEAM) == before


def test_a_head_where_the_title_would_go_keeps_the_title_on_the_seam(tmp_path, monkeypatch):
    low = [(index / 4, [(0.36, 0.30, 0.28, 0.15), (0.36, 0.58, 0.28, 0.15)]) for index in range(16)]
    assert _ass(tmp_path, monkeypatch, hook_heads=low, **SEAM) == _ass(tmp_path, monkeypatch, **SEAM)


def test_a_seam_title_without_seam_captions_is_not_moved(tmp_path, monkeypatch):
    # The user set the caption height (no rows are passed then), or captions are off: the title has the seam.
    pinned = dict(hook_title="A title on the seam", hook_center_y=0.5, position_y_override=0.7)
    assert _ass(tmp_path, monkeypatch, hook_heads=PAIR_HEADS, **pinned) == _ass(tmp_path, monkeypatch, **pinned)
    off = _ass(tmp_path, monkeypatch, hook_heads=PAIR_HEADS, include_captions=False, **SEAM)
    assert "\\an5\\pos(540,960)" in off and "\\an8" not in off


def test_a_seam_title_on_a_face_moves_and_leaves_the_captions_the_seam(tmp_path, monkeypatch):
    # A close-up fills the opening, then the two-shot: the seam and the row above it are on the first face's mouth.
    samples = _shot((0.1, 0.05, 0.8, 0.62), 0, 2.0) + [(t + 2.0, heads) for t, heads in PAIR_HEADS if t < 2.0]
    report = {}
    text = _ass(tmp_path, monkeypatch, hook_heads=samples, caption_layout_report=report, **SEAM)
    top = int(re.search(r"\\an8\\pos\(540,(\d+)\)", text).group(1)) / 1920
    assert report["hook_placement"]["row_free"] is True and set(_caption_rows(text)) == {960}
    assert not cp.covers((0.2, top, 0.6, 0.058), (0.1, 0.05, 0.8, 0.62))


# --- looking at the composed picture ---------------------------------------------------------------------------

def _blob_detector(frame):
    """Stands in for the face detector: the bounding box of the bright red patch in a BGR frame."""
    red = (frame[:, :, 2] > 180) & (frame[:, :, 1] < 90) & (frame[:, :, 0] < 90)
    if not red.any():
        return []
    ys, xs = np.nonzero(red)
    return [(float(xs.min()), float(ys.min()), float(xs.max() - xs.min() + 1), float(ys.max() - ys.min() + 1), 0.9)]


@pytest.fixture
def head_clip(tmp_path):
    """A 16:9 clip, 6 s: a red "head" high in the middle for 3 s, then lower and larger (a cut)."""
    path = tmp_path / "source.mp4"
    graph = (
        "color=c=0x202830:s=640x360:r=24:d=6,"
        "drawbox=x=270:y=20:w=100:h=60:color=red:t=fill:enable='lt(t,3)',"
        "drawbox=x=240:y=150:w=160:h=120:color=red:t=fill:enable='gte(t,3)'"
    )
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", graph, "-pix_fmt", "yuv420p", str(path)],
                   check=True)
    return path


CROP = "crop=202:360:219:0,scale=1080:1920:flags=bilinear,setsar=1"


def test_heads_are_read_from_the_picture_the_layout_composes(head_clip):
    samples = heads_in_composed_picture(head_clip, CROP, "vf", 4.0, detect=_blob_detector)
    assert [t for t, _ in samples] == [index / 4 for index in range(16)]
    early = samples[4][1][0]
    # 100 x 60 source pixels at (270, 20), through a 202-wide crop starting at x = 219.
    assert early[0] == pytest.approx((270 - 219) / 202, abs=0.02) and early[1] == pytest.approx(20 / 360, abs=0.01)
    assert early[2] == pytest.approx(100 / 202, abs=0.02) and early[3] == pytest.approx(60 / 360, abs=0.01)
    late = samples[14][1][0]
    assert late[1] == pytest.approx(150 / 360, abs=0.01) and late[3] == pytest.approx(120 / 360, abs=0.01)
    assert head_cuts(samples) == [3.0]


def test_a_clip_inside_a_longer_source_and_a_stacked_graph_are_read_on_the_clip_clock(head_clip):
    # The clip starts 2 s into the source: the cut is 1 s into the clip.
    samples = heads_in_composed_picture(head_clip, CROP, "vf", 3.0, clip_start=2.0, clip_duration=4.0,
                                        detect=_blob_detector)
    assert len(samples) == 12 and head_cuts(samples) == [1.0]
    # Two kept ranges (0-1 s and 4-6 s of the source), composed by a graph that reads the source twice.
    stacked = ("[0:v]split=2[a][b];[a]crop=320:284:160:0,scale=1080:960[top];"
               "[b]crop=320:284:160:76,scale=1080:960[bottom];[top][bottom]vstack,setsar=1[vout]")
    samples = heads_in_composed_picture(head_clip, stacked, "complex", 2.5, keep_ranges=[(0.0, 1.0), (4.0, 6.0)],
                                        output_offsets=[0.0, 1.0], detect=_blob_detector)
    assert len(samples) == 10
    assert samples[1][1][0][1] == pytest.approx(20 / 284 / 2, abs=0.01)                  # top panel, first range
    assert max(head[1] + head[3] for head in samples[8][1]) > 0.5                        # second range: lower panel


def test_a_failed_look_leaves_the_title_alone(monkeypatch, tmp_path):
    calls = []

    def look(*args, **kwargs):
        calls.append((args, kwargs))
        raise RuntimeError("ffmpeg failed")

    monkeypatch.setattr(cp, "heads_in_composed_picture", look)
    plan = ("crop=608:1080:656:0", "vf")
    ranges = [(5.0, 35.0)]
    sliced = {"clip_start": 5.0, "clip_duration": 30.0}
    assert video_utils._hook_title_heads(tmp_path / "s.mp4", plan, ranges, None, sliced) is None
    assert calls and calls[0][0][3] == 4.0 and calls[0][1] == {"size": (360, 640), **sliced}
    calls.clear()
    assert video_utils._hook_title_heads(tmp_path / "s.mp4", None, ranges, None, {}) is None
    assert not calls
    # A landscape clip is looked at in its own shape.
    video_utils._hook_title_heads(tmp_path / "s.mp4", plan, ranges, None, {}, size=(1920, 1080))
    assert calls[0][1]["size"] == (640, 360)


def test_every_output_format_has_a_picture_to_look_at(monkeypatch, tmp_path):
    from src.media import reframing

    region = {"tile_w": 960, "tile_h": 852, "tile_x": 0, "tile_y": 0}
    split = {"mode": "split", "regions": {"left": region, "right": {**region, "tile_x": 960}}}
    planned = []
    found = {"plan": split}
    monkeypatch.setattr(reframing, "detect_speaker_reframe_plan", lambda *_a: planned.append(1) or found["plan"])
    monkeypatch.setattr(video_utils, "build_vertical_filter_plan", lambda *_a, **_k: ("crop=608:1080:656:0", "vf", None))
    vertical = ("[0:v]null[vout]", "complex")

    def opening(fmt, plan=None):
        return video_utils._opening_picture(fmt, tmp_path / "s.mp4", (1920, 1080), plan, [], [])

    assert opening("vertical", vertical) == (vertical, {}, ())
    assert opening("original")[0] == ("null", "vf")
    assert opening("vertical_fit")[0][1] == "complex"
    # The split plan is made once and handed to the render; its panels meet in the middle.
    picture, plan, seams = opening("vertical_split")
    assert "vstack" in picture[0] and plan == {"speaker_plan": split} and seams == (0.5,) and len(planned) == 1
    # Nobody to split between: the plain vertical plan the render would fall back to, also made once.
    found["plan"] = None
    picture, plan, seams = opening("vertical_pan")
    assert picture == ("crop=608:1080:656:0", "vf") and plan == {"vertical_plan": picture} and seams == ()


def test_the_title_window_of_a_short_clip_comes_from_its_ranges(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(cp, "heads_in_composed_picture", lambda *args, **kwargs: seen.append(args[3]) or [])
    plan = ("crop=608:1080:656:0", "vf")
    video_utils._hook_title_heads(tmp_path / "s.mp4", plan, [(10.0, 12.0)], None, {})                  # 2 s
    video_utils._hook_title_heads(tmp_path / "s.mp4", plan, [(10.0, 11.0), (20.0, 21.5)], [0.0, 1.0], {})  # 2.5 s
    assert seen == [1.75, 2.25]

"""The picture changes a little before or after the sound where a cut in the speech leaves a sliver of another shot."""

import shutil
import subprocess

import numpy as np
import pytest

from src.media import cut_picture
from src.media.ffmpeg import render_source_ranges_ffmpeg
from src.media.cut_picture import Fill

SHOTS = {}


def _recording(cuts):
    """Frames of a recording that changes shot at ``cuts``, with a little movement in it."""
    def frames(start, end):
        out = []
        for i in range(int(round((end - start) * cut_picture.RATE))):
            at = start + i / cut_picture.RATE
            shot = sum(at >= cut - 1e-6 for cut in cuts)
            picture = np.full((90, 160), 40 + 70 * (shot % 3), np.int16)
            picture[10:20, 10 + i % 40:20 + i % 40] = 200
            out.append(picture)
        return np.array(out)
    return frames


def _plan(ranges, cuts):
    offsets, at = [], 0.0
    for a, b in ranges:
        offsets.append(at)
        at += b - a
    return cut_picture.plan(ranges, offsets, _recording(cuts))


def test_the_next_shot_is_seen_before_it_is_heard():
    fills, joins = _plan([(10.0, 15.0), (30.0, 35.0)], [14.7])
    assert fills == [Fill(pytest.approx(4.7), 5.0, pytest.approx(29.7))] and joins == [pytest.approx(4.7)]


def test_a_shot_goes_on_over_the_next_words():
    fills, joins = _plan([(10.0, 15.0), (30.0, 35.0)], [30.4])
    assert fills == [Fill(5.0, pytest.approx(5.4), 15.0)] and joins == [pytest.approx(5.4)]


def test_a_frame_stands_still_where_no_shot_can_go_on():
    # The shot after the join has just begun, and the one before it is over.
    fills, joins = _plan([(10.0, 15.0), (30.0, 35.0)], [14.7, 29.9])
    assert [(f.moves, round(f.start, 2), round(f.end, 2)) for f in fills] == [(False, 4.7, 5.0)] and joins == [5.0]
    fills, _ = _plan([(10.0, 15.0)], [10.2, 14.8])
    assert [(f.moves, round(f.start, 2), round(f.end, 2)) for f in fills] == [(False, 0.0, 0.2), (False, 4.8, 5.0)]
    assert 10.2 < fills[0].source < 10.3 and 14.7 < fills[1].source < 14.8, "a frame of the clip's own shot"


def test_a_shot_one_has_the_time_to_see_stays():
    assert _plan([(10.0, 15.0), (30.0, 35.0)], [11.0, 13.9, 31.2]) == ([], [5.0])
    assert _plan([(10.0, 15.0)], [14.35]) == ([], []), "too long to stand still at the end"
    assert _plan([(10.0, 15.0), (30.0, 35.0)], []) == ([], [5.0])
    assert _plan([(10.0, 15.0), (30.0, 35.0)], [14.3, 14.6, 14.9])[0] == [], "quick editing is part of it"


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is required")
@pytest.mark.parametrize("ranges,offsets,joins,shown", [
    ([(2.0, 5.0), (11.0, 14.0)], [0.0, 3.0], [2.7], (81, 99)),
    ([(2.0, 5.0), (11.0, 14.0)], [0.0, 2.8], [2.5], (75, 95)),
    ([(2.0, 5.0)], [0.0], [], (90, 0)),
], ids=["hard cut", "crossfade", "one stretch"])
def test_the_clip_shows_it(tmp_path, ranges, offsets, joins, shown):
    recording, clip = tmp_path / "v.mp4", tmp_path / "source.mp4"
    # red 0-4.7, lime 4.7-10, blue 10-15
    graph = "color=red:s=320x180:r=30:d=4.7[a];color=lime:s=320x180:r=30:d=5.3[b];color=blue:s=320x180:r=30:d=5[c];[a][b][c]concat=n=3[v]"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", graph.replace("[v]", ""), "-f", "lavfi", "-i", "sine=d=15", "-pix_fmt", "yuv420p", str(recording)], check=True)
    fills, changes = cut_picture.find(recording, ranges, offsets)
    assert changes == [pytest.approx(join, abs=0.03) for join in joins]
    assert render_source_ranges_ffmpeg(recording, ranges, clip, output_offsets=offsets, ephemeral=True, seekable=True, fills=fills)
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(clip), "-vf", "scale=1:1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
    colours = "".join("rgb"[int(np.argmax(p))] for p in np.frombuffer(raw, np.uint8).reshape(-1, 3))
    red, blue = shown
    assert len(colours) == round((sum(end - start for start, end in ranges) - (3.0 - offsets[-1] if joins else 0)) * 30)
    # The end of the first stretch goes on for as long as it dissolves into the next.
    assert colours.count("g") <= (0 if joins != [2.5] else 6), colours
    assert abs(colours.count("r") - red) <= 3 and abs(colours.count("b") - blue) <= 3
    streams = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(clip)], capture_output=True, text=True).stdout.split()
    assert streams == ["video", "audio"]


def test_a_look_at_the_listener_that_the_cut_goes_through_stays():
    # 0.4 s of it before the join and 0.3 s after it: together a shot of its own.
    def frames(start, end):
        times = start + np.arange(int(round((end - start) * cut_picture.RATE))) / cut_picture.RATE
        listener = ((times >= 14.6 - 1e-6) & (times < 20)) | (times < 30.3 - 1e-6) & (times > 20)
        return np.where(listener, 150, 40).astype(np.int16)[:, None, None] * np.ones((1, 90, 160), np.int16)

    assert cut_picture.plan([(10.0, 15.0), (30.0, 35.0)], [0.0, 5.0], frames) == ([], [5.0])

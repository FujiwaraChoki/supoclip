"""A shot-local layer (a stack, a shared crop, a game insert) is on screen for every frame of its shot."""

import shutil
import subprocess

import numpy as np
import pytest

from src.media import mixed_layout
from src.media.talking_head_layout import _stack_plan

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg required")


@pytest.mark.parametrize("fps", [30, 60])
def test_a_layer_whose_shot_ends_between_two_frames_keeps_its_last_frame(tmp_path, fps):
    """Cuts sit on the frame they happen, so a shot starts and ends between two frames. A stitched clip
    counts time in frames, the layer in microseconds; for one end frame in three the layer's stream was
    over a fraction of a microsecond before its last frame was due, and the base showed through for
    that frame: one frame of the other framing just before the cut."""
    clip = tmp_path / "plain.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s=640x360:r={fps}:d=3",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(clip)], check=True, timeout=60)
    layout = _stack_plan(640, 360, (100, 150, 80, 90), (420, 150, 80, 90))
    first = round(0.6 * fps) + 1
    for last in range(round(1.35 * fps), round(1.35 * fps) + 3):
        start, end = (first - 0.5) / fps, (last + 0.5) / fps
        # The base is black, so a frame with picture in it is a frame of the layer.
        base = f"[0:v]settb=1/{fps},crop=202:360:219:0,scale=1080:1920,drawbox=color=black:t=fill[shot0_base]"
        graph = mixed_layout._add_layer(base, layout, 0, [(start, end)], True, 3.0)
        graph = graph.replace("[0:v]select", f"[0:v]settb=1/{fps},select")
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(clip), "-filter_complex",
                              graph + ";[vout]scale=54:96[preview]", "-map", "[preview]",
                              "-pix_fmt", "gray", "-f", "rawvideo", "-"], capture_output=True, timeout=120)
        assert raw.returncode == 0, raw.stderr
        frames = np.frombuffer(raw.stdout, np.uint8).reshape(-1, 96, 54)
        shown = np.flatnonzero(frames.reshape(len(frames), -1).mean(axis=1) > 20)
        assert (shown.min(), shown.max(), len(shown)) == (first, last, last - first + 1)

"""What is heard in a clip in which nobody speaks (``media/fleece.py``)."""

from __future__ import annotations

import shutil
import subprocess

import numpy as np
import pytest

from src.media import fleece

RATE = 16000


def _noise(seconds: float, decibel: float) -> np.ndarray:
    return np.random.default_rng(1).normal(0, 32768 * 10 ** (decibel / 20), int(seconds * RATE)).astype(np.float32)


def test_a_loud_piece_after_a_quiet_one_does_not_jump():
    sound = np.concatenate([_noise(4, -18), _noise(4, -30), _noise(4, -19), _noise(4, -8)])
    gains = fleece._even(sound, RATE, [4.0, 8.0, 12.0])
    assert [start for start, _ in gains] == [0.0, 4.0, 8.0, 12.0]
    assert 6 <= gains[1][1] <= fleece.LEVEL_MOST[1] and -11 <= gains[3][1] <= -6 and abs(gains[0][1]) < 1
    after = [level + gain for level, (_, gain) in zip((-18, -30, -19, -8), gains)]
    assert after[3] == max(after), "a crash is still the loudest"
    assert fleece._gain_filter(gains).count("clip(") == 3


def test_a_roar_is_softer_than_taps_that_are_as_loud():
    taps = _noise(6, -10) * (np.arange(6 * RATE) % RATE < RATE // 3)
    gains = fleece._even(np.concatenate([taps, _noise(4, -10)]), RATE, [6.0])
    assert gains and gains[0][1] == 0.0 and gains[1][1] <= -2


def test_pieces_that_are_alike_or_silent_stay_as_they_are():
    assert fleece._even(np.concatenate([_noise(4, -18), _noise(4, -19)]), RATE, [4.0]) == []
    assert fleece._even(_noise(8, -18), RATE, []) == []
    gains = fleece._even(np.concatenate([_noise(4, -18), _noise(4, -80), _noise(4, -28)]), RATE, [4.0, 8.0])
    assert gains[1][1] == 0.0, "silence is not made louder"


def test_a_clip_that_ends_in_full_swing_is_known():
    assert fleece._ends_loud(_noise(4, -18), RATE)
    assert not fleece._ends_loud(np.concatenate([_noise(4, -18), _noise(1, -50)]), RATE), "a room after the last word"
    assert not fleece._ends_loud(_noise(4, -90), RATE)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_a_crowd_fades_after_the_last_word(tmp_path):
    def clip():
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "anoisesrc=d=3:a=0.3:r=48000", "-f", "lavfi", "-i", "color=c=red:s=64x64:d=3:r=30",
                        "-c:v", "libx264", "-c:a", "aac", "-shortest", str(tmp_path / "base.mp4")], check=True)
        return tmp_path / "base.mp4"

    def level(path, start, end):
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-ac", "1", "-ar", "16000", "-f", "s16le", "-"], capture_output=True, check=True).stdout
        sound = np.frombuffer(raw, np.int16).astype(float)[int(start * RATE):int(end * RATE)]
        return 20 * np.log10(np.sqrt((sound ** 2).mean()) + 1)

    path = clip()
    usual = level(path, 1, 2)
    fleece._fade_away(path, [{"end": 2.0}], 3.0)
    assert level(path, 2.94, 2.99) < usual - 12 and abs(level(path, 2.0, 2.5) - usual) < 1
    path = clip()
    fleece._fade_away(path, [{"end": 2.97}], 3.0)
    assert abs(level(path, 2.9, 2.96) - usual) < 2, "a word up to the end is not faded"


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
@pytest.mark.parametrize("hold", [False, True])
@pytest.mark.parametrize("gap", [0, 0.4])
def test_the_mixer_receives_the_exact_stereo_samples_after_the_last_fade(tmp_path, hold, gap):
    path = tmp_path / "base.mp4"
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=64x64:d=3:r=30",
        "-f", "lavfi", "-i", f"aevalsrc=0.3*sin(500*t)|0.5*sin(600*t):s=48000:d={3 - gap}",
        "-af", f"asetpts=PTS+{gap}*gte(T\\,1)/TB",
        "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(path),
    ], check=True)

    def samples(*filters):
        return subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(path), "-vn", *filters, "-f", "f32le", "-"])

    fade = "afade=t=out:st=2.97:d=0.03,apad=pad_dur=0.4" if hold else "afade=t=out:st=2.55:d=0.45:curve=qsin"
    # Fleece follows the audio timestamps when it reads a source into the mix.
    sync = "aresample=48000:async=1:first_pts=0"
    expected = samples("-af", f"{fade},{sync}" if gap else fade)
    if gap:
        stereo = np.frombuffer(expected, np.float32).reshape(-1, 2)
        assert not stereo[int(1.1 * 48000):int(1.3 * 48000)].any()
    if hold:
        assert fleece._hold(path, [{"end": 2.95}], 3.0) == pytest.approx(0.4)
    else:
        fleece._fade_away(path, [{"end": 2.0}], 3.0)
    assert samples("-af", sync) == expected

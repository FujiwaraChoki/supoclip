"""Speech that is easier to follow over an engine or a street."""

import shutil
import stat
import subprocess
import wave

import numpy as np
import pytest

from src.media import clearer


def test_the_cleaned_sound_plays_around_words_and_not_where_a_machine_is_on_its_own():
    words = [{"start": 1.0, "end": 1.4}, {"start": 3.0, "end": 3.5}, {"start": 12.0, "end": 12.4}]
    assert clearer.spoken_spans(words, 13.0) == [(0.0, 3.9), (11.6, 13.0)]
    assert clearer.spoken_spans([], 10.0) == []
    share = clearer._share([(0.0, 3.9), (11.6, 13.0)], 13 * 100, 100)
    assert share[0] == share[200] == share[-1] == 1 and share[700] == 0


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
@pytest.mark.parametrize("noise, scores, run_cleaner, changed", [
    (0.1, (0.0, 0.0, 0.8), True, True),
    (0.001, (0.0, 0.0, 0.8), True, False),
    (0.1, (0.5, 0.0, 0.8), False, False),
    (0.1, (0.0, 0.5, 0.8), False, False),
    (0.1, (0.0, 0.0, 0.1), False, False),
    (0.1, None, False, False),
])
def test_only_a_voice_that_is_hard_to_follow_is_cleaned(tmp_path, monkeypatch, noise, scores, run_cleaner, changed):
    """The program is stood in for by one that takes the hiss down and leaves the voice, as the real one does."""
    rate, seconds = clearer.RATE, 4
    at = np.arange(rate * seconds) / rate
    voice = 0.3 * np.sin(2 * np.pi * 220 * at) * (np.sin(2 * np.pi * 2 * at) > -0.5)
    hiss = np.random.default_rng(1).normal(0, noise, len(at))
    heard, soft = tmp_path / "heard.wav", tmp_path / "soft.wav"
    for path, sound in ((heard, voice + hiss), (soft, voice + hiss * 10 ** (-clearer.SOFTER / 20))):
        with wave.open(str(path), "wb") as out:
            out.setnchannels(2), out.setsampwidth(2), out.setframerate(rate)
            out.writeframes((np.repeat(np.clip(sound, -1, 1)[:, None], 2, axis=1) * 32767).astype(np.int16).tobytes())
    base = tmp_path / "base.mkv"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color=black:s=64x64:d={seconds}", "-i", str(heard), "-c:v", "libx264", "-c:a", "pcm_s16le", str(base)], check=True)
    cleaner = tmp_path / "deep-filter"
    called = tmp_path / "called"
    cleaner.write_text(f'#!/bin/sh\ntouch "{called}"\nwhile [ "$1" != "-o" ]; do shift; done\nmkdir -p "$2"\ncp "{soft}" "$2/heard.wav"\n')
    cleaner.chmod(cleaner.stat().st_mode | stat.S_IXUSR)

    def sound_scores(sound, *more):
        if scores is None:
            raise clearer.cv2.error("unavailable classifier")
        return np.array([scores] * 8)

    monkeypatch.setattr(clearer.source_music, "sound_scores", sound_scores)
    words = [{"start": 0.5, "end": 3.5}]
    was = base.read_bytes()
    monkeypatch.delenv(clearer.PROGRAM, raising=False)
    monkeypatch.setattr(clearer.shutil, "which", lambda name: None)
    assert not clearer.clear(base, words, seconds), "nothing happens where the program is not installed"
    monkeypatch.setenv(clearer.PROGRAM, str(cleaner))
    assert clearer.clear(base, words, seconds) is changed
    assert called.exists() is run_cleaner
    assert (base.read_bytes() != was) is changed


@pytest.mark.parametrize("frames", [clearer.RATE - 1, clearer.RATE * 2])
def test_short_or_silent_audio_needs_neither_model(tmp_path, monkeypatch, frames):
    heard = np.full((frames, 2), float(frames < clearer.RATE), dtype=np.float32)
    monkeypatch.setattr(clearer, "program", lambda: "deep-filter")
    monkeypatch.setattr(clearer, "_read", lambda _: heard)
    monkeypatch.setattr(clearer.source_music, "sound_scores", lambda *_: pytest.fail("unexpected classifier call"))
    calls = []
    monkeypatch.setattr(clearer.subprocess, "run", lambda cmd, **kwargs: calls.append(cmd[0]))
    assert not clearer.clear(tmp_path / "base.mp4", [{"start": 0.0, "end": 0.8}], frames / clearer.RATE)
    assert calls == ["ffmpeg"]

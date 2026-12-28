"""The background of one moment runs on under the next (``media/sound_joins.py``)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np
import pytest

from src.media import sound_joins as joins

RATE = joins.RATE


def _write(path: Path, sound: np.ndarray) -> Path:
    raw = (np.clip(sound, -1, 1) * 32767).astype(np.int16).tobytes()
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "s16le", "-ar", str(RATE), "-ac", "1", "-i", "-", "-f", "lavfi", "-i", "color=s=64x64:r=30",
                    "-shortest", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-b:a", "192k", str(path)], input=raw, check=True)
    return path


@pytest.fixture(scope="module")
def recording(tmp_path_factory):
    """Ten seconds of a cheering hall, then ten of a quiet room; and a clip of three seconds of each."""
    folder = tmp_path_factory.mktemp("joins")
    noise = np.random.default_rng(1).normal(0, 1, 20 * RATE)
    source = noise * np.repeat([0.12, 0.004], 10 * RATE)
    return folder, _write(folder / "source.mp4", source), source


def _clip(recording, ranges, name, louder=1.0):
    folder, _, source = recording
    return _write(folder / name, louder * np.concatenate([source[int(a * RATE):int(b * RATE)] for a, b in ranges]))


def _level(path, start, seconds):
    return joins.background(joins._sound(path, start, seconds))


WORDS = [{"start": 4.0, "end": 4.9}, {"start": 7.0, "end": 7.4}, {"start": 13.9, "end": 14.3}]


def test_a_crowd_dies_away_under_the_quiet_room(recording):
    ranges = [(2.0, 5.0), (13.0, 16.0)]
    clip = _clip(recording, ranges, "out.mp4", louder=0.5)
    hard, later = _level(clip, 3.02, 0.25), _level(clip, 4.2, 0.5)
    assert joins.bridge(clip, recording[1], ranges, [0.0, 3.0], WORDS, 6.0) == 1
    assert _level(clip, 3.02, 0.25) > hard + 15, "it goes on"
    assert _level(clip, 3.02, 0.25) == pytest.approx(_level(clip, 2.6, 0.3), abs=2.5), "as loud as it was on the clip"
    assert _level(clip, 4.2, 0.5) < later + 1, "and is gone after a second"


def test_a_crowd_stays_below_the_words_it_dies_away_under(recording):
    folder, _, source = recording
    ranges, spoken = [(2.0, 5.0), (13.0, 16.0)], source.copy()
    said = slice(int(13.1 * RATE), int(13.7 * RATE))
    spoken[said] += 0.1 * np.sin(2 * np.pi * 220 * np.arange(said.stop - said.start) / RATE)
    path = _write(folder / "spoken.mp4", spoken)
    clip = _clip((folder, path, spoken), ranges, "under.mp4")
    words = [*WORDS[:2], {"start": 13.1, "end": 13.7}]
    [free] = joins.plan(clip, path, ranges, [0.0, 3.0], WORDS, 6.0)
    [under] = joins.plan(clip, path, ranges, [0.0, 3.0], words, 6.0)
    voice, crowd = joins._strength(spoken[13 * RATE:int(13.8 * RATE)]), joins._strength(spoken[5 * RATE:int(5.8 * RATE)])
    assert under.gain < free.gain and 20 * np.log10(voice / (under.gain * crowd)) == pytest.approx(joins.ROAR_UNDER, abs=0.7)


def test_a_crowd_swells_up_before_it_is_seen(recording):
    ranges = [(13.0, 16.0), (2.0, 5.0)]
    clip = _clip(recording, ranges, "in.mp4")
    found = joins.plan(clip, recording[1], ranges, [0.0, 3.0], WORDS, 6.0)
    assert [(one.at, one.start, one.swells) for one in found] == [(pytest.approx(2.55), pytest.approx(1.55), True)]


def test_nobody_is_heard_who_was_cut_out(recording):
    ranges = [(2.0, 5.0), (13.0, 16.0)]
    clip = _clip(recording, ranges, "said.mp4")

    def after(start):
        return [one.seconds for one in joins.plan(clip, recording[1], ranges, [0.0, 3.0], [{"start": start, "end": start + 1}], 6.0)]

    assert after(5.5) == [pytest.approx(0.44)]
    assert after(5.1) == [], "somebody goes on talking at once"
    assert after(4.8) == [pytest.approx(joins.ROAR_AFTER)], "the end of the last word that is heard"


def test_pauses_and_places_that_sound_alike_stay_as_they_are(recording):
    def found(ranges, name):
        return joins.plan(_clip(recording, ranges, name), recording[1], ranges, [0.0, ranges[0][1] - ranges[0][0]], WORDS, sum(b - a for a, b in ranges))

    assert found([(11.0, 14.5), (15.5, 19.0)], "alike.mp4") == []
    assert found([(7.0, 9.8), (10.2, 13.0)], "pause.mp4") == []


def test_a_clip_with_other_sound_gets_none_of_the_source(recording):
    ranges = [(2.0, 5.0), (13.0, 16.0)]
    assert joins.plan(_clip(recording, ranges, "mute.mp4", louder=0.0), recording[1], ranges, [0.0, 3.0], WORDS, 6.0) == []


def test_the_words_of_the_whole_recording_are_known(recording, monkeypatch):
    from src.edit_fx import env
    from src.media import fleece, transcription

    ranges = [(2.0, 5.0), (13.0, 16.0)]
    clip = _clip(recording, ranges, "job.mp4")
    asked = []
    monkeypatch.setattr(joins, "bridge", lambda *args: asked.append(args))
    monkeypatch.setattr(env, "story_enabled", lambda: True)
    job = fleece.FleeceJob(duration=6.0, size=(64, 64), words=[], spoken=[], headline="", look=fleece.FleeceLook(captions=None),
                           recording=fleece.Recording(recording[1], ranges, starts=(0.0, 3.0)))
    monkeypatch.setattr(transcription, "load_cached_transcript_data", lambda path: None)
    fleece._bridge_joins(job, clip)
    assert asked == [], "without a transcript somebody who was cut out could be heard"
    monkeypatch.setattr(transcription, "load_cached_transcript_data", lambda path: {"words": [{"text": "hey", "start": 4000, "end": 4900}]})
    fleece._bridge_joins(job, clip)
    assert asked == [(clip, recording[1], ranges, [0.0, 3.0], [{"start": 4.0, "end": 4.9}], 6.0)]


def test_a_song_goes_over_into_its_later_bar(recording, monkeypatch):
    ranges = [(2.0, 5.0), (7.5, 9.5)]
    clip = _clip(recording, ranges, "song.mp4")
    [noise] = joins.plan(clip, recording[1], ranges, [0.0, 3.0], WORDS[:1], 5.0)
    assert (noise.swells, noise.seconds, noise.gain) == (False, joins.NOISE_AFTER, pytest.approx(joins.NOISE_GAIN, abs=0.05)), "a noise as loud on both sides fades"
    monkeypatch.setattr(joins, "_tune", lambda sound: True)
    assert [(one.swells, one.start, one.seconds) for one in joins.plan(clip, recording[1], ranges, [0.0, 3.0], WORDS[:1], 5.0)] == [
        (True, pytest.approx(7.05), pytest.approx(joins.BEFORE)), (False, pytest.approx(5.0), pytest.approx(joins.AFTER))]


def test_a_montage_to_a_song_gets_one_stretch_of_it(recording, monkeypatch):
    monkeypatch.setattr(joins, "_all_song", lambda source, start, end: end <= 10.0)
    ranges = [(0.5, 1.5), (3.0, 4.0), (8.5, 9.5)]
    talk = [{"start": 1.8, "end": 2.4}]
    clip = _clip(recording, ranges, "montage.mp4", louder=0.5)
    before = _level(clip, 1.0, 1.0)
    assert joins.song_stretch(recording[1], ranges, talk, 3.0) == pytest.approx(6.5), "it ends with the last picture"
    assert joins.bridge(clip, recording[1], ranges, [0.0, 1.0, 2.0], talk, 3.0) == 2
    assert _level(clip, 1.0, 1.0) == pytest.approx(before, abs=2.0)
    assert _level(clip, 2.75, 0.25) < before - 6, "and dies away"

    assert joins.song_stretch(recording[1], ranges, [{"start": 3.2, "end": 3.6}], 3.0) is None, "somebody speaks in it"
    assert joins.song_stretch(recording[1], ranges[:2], [], 2.0) is None, "two pieces go over into each other"
    assert joins.song_stretch(recording[1], [*ranges[:2], (12.0, 13.0)], [], 3.0) is None, "one of them has no song"
    everywhere = [{"start": at, "end": at + 0.3} for at in (1.8, 4.5, 6.5, 8.0, 9.8)]
    assert joins.song_stretch(recording[1], ranges, everywhere, 3.0) is None, "nowhere three seconds without a word"

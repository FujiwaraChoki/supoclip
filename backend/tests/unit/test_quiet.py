"""Music for a film without any sound (``media.quiet``)."""

import subprocess

import numpy as np
import pytest

from src.edit_fx.contracts import EditStyle
from src.media import quiet, recording, source_music
from src.services import video_service

RATE = source_music.SAMPLE_RATE


def _sound(monkeypatch, sound):
    monkeypatch.setattr(source_music, "_decode", lambda path, start, end: sound)


def test_hiss_is_silence_and_a_workshop_is_not(monkeypatch, tmp_path):
    noise = np.random.default_rng(1).normal(0, 1, RATE * 10).astype(np.float32)
    _sound(monkeypatch, noise * 0.0005)                 # -66 dB
    assert quiet.silent(tmp_path / "v.mp4", [(0.0, 10.0)])
    _sound(monkeypatch, noise * 0.01)                   # -40 dB
    assert not quiet.silent(tmp_path / "v.mp4", [(0.0, 10.0)])
    hammer = noise * 0.0005
    hammer[RATE * 2:RATE * 4] = noise[RATE * 2:RATE * 4] * 0.1
    _sound(monkeypatch, hammer)
    assert not quiet.silent(tmp_path / "v.mp4", [(0.0, 10.0)])


def test_a_film_without_a_sound_track_is_silent(tmp_path):
    film = tmp_path / "film.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=64x64:d=3", str(film)], check=True)
    assert quiet.silent(film, [(0.0, 3.0)])


@pytest.fixture
def looked(monkeypatch):
    """What is asked, with the answer to give in ``answer``."""
    seen = {"answer": "chill", "times": [], "asked": 0}

    def ask(system, parts, schema, key, model):
        seen["asked"] += 1
        return {"shows": "hands at work", "music": seen["answer"]}

    monkeypatch.setattr(quiet, "silent", lambda path, ranges: True)
    monkeypatch.setattr(recording, "_grab", lambda path, at: seen["times"].append(at) or b"jpeg")
    monkeypatch.setattr(quiet, "ask", ask)
    return seen


def test_the_mood_is_taken_from_pictures_of_the_clip_only(looked, tmp_path):
    assert quiet.mood(tmp_path / "v.mp4", [(10.0, 14.0), (50.0, 54.0)], "How it is sewn", "key", "model") == "chill"
    assert len(looked["times"]) == quiet.LOOKS
    assert all(10 <= t < 14 or 50 <= t < 54 for t in looked["times"])


def test_no_music_where_it_would_be_cruel_or_where_something_is_heard(looked, monkeypatch, tmp_path):
    looked["answer"] = "none"
    assert quiet.mood(tmp_path / "v.mp4", [(0.0, 8.0)], "", "key", "model") is None
    monkeypatch.setattr(quiet, "silent", lambda path, ranges: False)
    looked["answer"] = "chill"
    assert quiet.mood(tmp_path / "v.mp4", [(0.0, 8.0)], "", "key", "model") is None
    assert looked["asked"] == 1


async def _plan(monkeypatch, tmp_path, mood, style=None):
    calls = []

    def choose(*args):
        calls.append(args)
        return mood

    monkeypatch.setattr("src.media.fleece.model_key", lambda: "key")
    monkeypatch.setattr(quiet, "mood", choose)
    monkeypatch.setattr(video_service, "needs_no_song", lambda *a: False)
    result = await video_service._mood_of_silence(tmp_path / "v.mp4", [(0.0, 20.0)], style or EditStyle(intensity="bold", graphics=True), [], "Title")
    return result, calls


@pytest.mark.usefixtures("fleece_clip")
@pytest.mark.asyncio
async def test_nobody_is_asked_when_the_music_is_off_or_chosen(monkeypatch, tmp_path):
    assert (await _plan(monkeypatch, tmp_path, "chill"))[0] == "chill"
    for style in (EditStyle(intensity="bold", graphics=True, music=False), EditStyle(intensity="bold", graphics=True, music_mood="hype")):
        assert await _plan(monkeypatch, tmp_path, "chill", style) == (None, [])


@pytest.mark.asyncio
async def test_a_failed_look_leaves_the_clip_silent(monkeypatch, tmp_path):
    def fail(*_):
        raise RuntimeError("no answer")

    monkeypatch.setattr("src.media.fleece.model_key", lambda: "key")
    monkeypatch.setattr(quiet, "mood", fail)
    assert await video_service._mood_of_silence(tmp_path / "v.mp4", [(0.0, 20.0)], EditStyle(intensity="bold", graphics=True), [], "") is None


@pytest.mark.asyncio
async def test_the_song_of_a_silent_film_is_heard_and_stays_when_the_look_changes(monkeypatch, tmp_path):
    async def chosen(*_):
        return "chill"

    async def as_it_is(plan, *_):
        return plan

    film = tmp_path / "v.mp4"
    monkeypatch.setattr(video_service, "_mood_of_silence", chosen)
    monkeypatch.setattr(video_service, "_without_second_song", as_it_is)
    monkeypatch.setattr(video_service, "load_cached_transcript_data", lambda *a, **k: {"words": []}, raising=False)
    arguments = dict(video_path=film, keep_ranges=[(0.0, 20.0)], output_offsets=None, group_output_starts=[], template="default",
                     task_id="task", clip_index=0, hook_title="How it is sewn", max_clip_seconds=60.0)
    planned, _ = await video_service.plan_clip_fx(style=EditStyle(intensity="bold", graphics=True), **arguments)
    assert planned.plan.music.mood == "chill" and planned.plan.music.gain_db == quiet.GAIN_DB
    assert not [cue for cue in planned.plan.cues if cue.kind == "sfx"]
    again, _ = await video_service.plan_clip_fx(style=EditStyle(intensity="max", graphics=True), cached_beats=planned.beats.model_dump(mode="json"), **arguments)
    assert again.rule == "cached" and again.plan.music.gain_db == quiet.GAIN_DB

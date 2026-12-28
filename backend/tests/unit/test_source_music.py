"""No second song over a video's own music (``media.source_music``), and none on a guessed mood."""

import subprocess
from pathlib import Path

import numpy as np
import pytest

from src.edit_fx.contracts import EditStyle, FxPlan, MusicBed
from src.media import source_music
from src.services import video_service

SONG = Path(source_music.__file__).parents[1] / "fx_assets" / "music" / "chill-something-in-the-air.mp3"
RATE = source_music.SAMPLE_RATE


@pytest.fixture(scope="module")
def film(tmp_path_factory) -> Path:
    """50 s of a windy street, then 30 s with a song."""
    path = tmp_path_factory.mktemp("sound") / "film.m4a"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"anoisesrc=color=brown:amplitude=0.2:sample_rate={RATE}:duration=50",
         "-t", "30", "-i", str(SONG), "-filter_complex",
         f"[1:a]aresample={RATE},aformat=channel_layouts=mono[s];[0:a]aformat=channel_layouts=mono[n];[n][s]concat=n=2:v=0:a=1",
         str(path)], check=True)
    return path


def test_hears_a_song_where_the_clip_plays_and_right_around_it(film):
    assert source_music.needs_no_song(film, [(55.0, 75.0)])
    assert source_music.needs_no_song(film, [(20.0, 46.0)])          # it starts four seconds after the clip
    assert not source_music.needs_no_song(film, [(2.0, 12.0), (14.0, 25.0)])


def test_a_video_without_sound_has_no_music(tmp_path):
    silent = tmp_path / "silent.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=64x64:d=3", str(silent)], check=True)
    assert not source_music.needs_no_song(silent, [(0.0, 3.0)])


def test_one_chime_is_no_song(monkeypatch, tmp_path):
    scores = np.zeros((10, 2), np.float32)
    scores[4, 0] = 0.9
    monkeypatch.setattr(source_music, "_decode", lambda *a: np.zeros(RATE, np.float32))
    monkeypatch.setattr(source_music, "sound_scores", lambda sound: scores)
    assert not source_music.needs_no_song(tmp_path / "v.mp4", [(0.0, 5.0)])
    scores[5, 0] = 0.3
    assert source_music.needs_no_song(tmp_path / "v.mp4", [(0.0, 5.0)])


def test_an_audience_that_laughs_or_claps_needs_no_song(monkeypatch, tmp_path):
    scores = np.zeros((100, 2), np.float32)
    scores[[10, 40], 1] = 0.5
    monkeypatch.setattr(source_music, "_decode", lambda *a: np.zeros(RATE, np.float32))
    monkeypatch.setattr(source_music, "sound_scores", lambda sound: scores)
    assert not source_music.needs_no_song(tmp_path / "v.mp4", [(0.0, 5.0)])      # somebody chuckles twice
    scores[70, 1] = 0.2
    assert source_music.needs_no_song(tmp_path / "v.mp4", [(0.0, 5.0)])


def test_listens_to_a_bounded_part_of_a_long_clip():
    spans = source_music._spans([(100.0, 200.0), (210.0, 300.0), (1000.0, 1200.0)])
    assert len(spans) == 2 and sum(b - a for a, b in spans) == pytest.approx(source_music.LONGEST_SECONDS)


def _plan(mood: str = "auto") -> FxPlan:
    return FxPlan(style=EditStyle(intensity="bold", music_mood=mood), template="default", seed=1, edit_duration=20.0,
                  mood="hype", music=MusicBed(mood="hype", bed="hype-tent"))


@pytest.mark.parametrize("heard, mood, song", [(True, "auto", False), (False, "auto", True), (True, "hype", True)])
async def test_a_plan_loses_its_song_when_the_video_has_one(monkeypatch, heard, mood, song):
    monkeypatch.setattr(video_service, "needs_no_song", lambda path, ranges: heard)
    plan = await video_service._without_second_song(_plan(mood), Path("v.mp4"), [(0.0, 20.0)])
    assert (plan.music is not None) is song


async def test_sound_that_cannot_be_read_gets_no_song(monkeypatch):
    def broken(path, ranges):
        raise OSError("no such file")

    monkeypatch.setattr(video_service, "needs_no_song", broken)
    assert (await video_service._without_second_song(_plan(), Path("v.mp4"), [(0.0, 20.0)])).music is None

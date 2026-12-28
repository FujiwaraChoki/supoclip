"""Which clips are Fleece's: the ones that ask for graphics, or with ``FLEECE_DEFAULT=on`` every clip with dynamic edits."""

import asyncio
from types import SimpleNamespace

import pytest

from src.context_pool import ContextPool
from src.edit_fx import env
from src.edit_fx.settings import read_edit_style, task_edit_style
from src.services.task_service import TaskService


@pytest.fixture
def everywhere(monkeypatch):
    monkeypatch.setenv("FLEECE_DEFAULT", "on")
    monkeypatch.delenv("FLEECE_RUNTIME", raising=False)


def test_graphics_are_not_added_by_themselves(monkeypatch):
    monkeypatch.delenv("FLEECE_DEFAULT", raising=False)
    assert task_edit_style({"intensity": "bold"}).graphics is False


def test_clips_with_dynamic_edits_get_graphics(everywhere):
    assert task_edit_style({"intensity": "bold", "music": False}).graphics is True
    assert read_edit_style({"intensity": "bold"}).graphics is False      # what is stored is read as it is


def test_dynamic_edits_that_are_off_stay_off(everywhere):
    assert task_edit_style(None).to_json() == {}


def test_the_brake_wins(everywhere, monkeypatch):
    monkeypatch.setenv("FLEECE_RUNTIME", "off")
    assert task_edit_style({"intensity": "bold"}).graphics is False


def _key() -> str:
    config = SimpleNamespace(transcription_provider="assemblyai", transcription_language="")
    return TaskService._build_transcript_cache_key("media", config, "fast")


def test_what_is_chosen_for_fleece_is_not_reused_for_other_clips(monkeypatch):
    plain = _key()
    env.start_job(True)
    try:
        assert _key() != plain
        monkeypatch.setenv("FLEECE_RUNTIME", "off")
        assert _key() == plain
    finally:
        env.start_job(False)


def test_the_story_cut_and_the_framing_are_for_clips_with_graphics_only(monkeypatch):
    for name in ("STORY_CUT", "AIM_FRAMING", "FLEECE_RUNTIME"):
        monkeypatch.delenv(name, raising=False)
    assert not env.story_enabled() and not env.aim_enabled() and not env.final_look_enabled()
    env.start_job(True)
    try:
        assert env.story_enabled() and env.aim_enabled() and env.final_look_enabled()
        monkeypatch.setenv("STORY_CUT", "off")
        assert not env.story_enabled() and env.aim_enabled()
        monkeypatch.setenv("FLEECE_RUNTIME", "off")
        assert not env.aim_enabled()
    finally:
        env.start_job(False)


@pytest.mark.asyncio
async def test_two_jobs_side_by_side_do_not_see_each_other():
    async def job(graphics: bool) -> list[bool]:
        env.start_job(graphics)
        await asyncio.sleep(0)
        with ContextPool(2) as pool:
            return [env.fleece_job(), await asyncio.to_thread(env.fleece_job), *pool.map(lambda _: env.fleece_job(), range(3))]

    with_it, without = await asyncio.gather(asyncio.create_task(job(True)), asyncio.create_task(job(False)))
    assert with_it == [True] * 5 and without == [False] * 5
    assert env.fleece_job() is False

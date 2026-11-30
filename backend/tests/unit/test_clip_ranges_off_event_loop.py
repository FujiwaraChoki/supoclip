"""Resolving a clip's ranges must not block the worker's event loop.

Sentence edges can run ffmpeg and the local speech recogniser behind a lock that every
render shares. On the event loop that froze the whole worker: no polling, no heartbeat,
no progress for any task, until the lock came free.
"""
from __future__ import annotations

import asyncio
import threading
import time

from src.services import video_service
from src.services.video_service import VideoService

BLOCK_SECONDS = 0.5


async def test_range_resolution_runs_off_the_event_loop(monkeypatch, tmp_path):
    loop_thread = threading.get_ident()
    seen: dict = {}

    def slow_ranges(*_args):
        seen["thread"] = threading.get_ident()
        time.sleep(BLOCK_SECONDS)  # stands in for ffmpeg + the recogniser waiting on its lock
        raise RuntimeError("stop after resolving")

    monkeypatch.setattr(video_service, "resolve_render_ranges", slow_ranges)

    ticks = 0
    stop = asyncio.Event()

    async def ticker():
        nonlocal ticks
        while not stop.is_set():
            ticks += 1
            await asyncio.sleep(0.01)

    running = asyncio.create_task(ticker())
    segment = {"start_time": "00:10", "end_time": "00:19", "text": "text"}
    info = await VideoService.create_single_clip(tmp_path / "source.mp4", segment, 0, tmp_path)
    stop.set()
    await running

    assert info is None
    assert seen["thread"] != loop_thread
    # The loop kept running while the ranges were resolved (~50 ticks of 10 ms in 0.5 s).
    assert ticks >= 10, ticks

"""NPW pipeline overlap tests: fast cached audio peaks, transcription-overlapped upload copy and
peak prefetch, background source-metadata persistence, single-round edge review, prompt caching."""

from __future__ import annotations

import asyncio
import json
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import BaseModel

from src.transcription_profile import transcription_profile

from src import ai
from src.media import timeline
from src.services import video_service as vs_mod
from src.workflows import llm


def _make_burst_audio(path: Path, bursts=(5.0, 12.0, 20.0, 27.0), duration: float = 30.0) -> None:
    gate = "+".join(f"between(t,{start},{start + 0.3})" for start in bursts)
    result = subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", f"anoisesrc=d={duration}:c=white:r=48000:a=0.01",
            "-f", "lavfi", "-i", f"sine=frequency=700:sample_rate=48000:duration={duration}",
            "-filter_complex", f"[1:a]volume='0.9*({gate})':eval=frame[tone];[0:a][tone]amix=inputs=2:normalize=0[a]",
            "-map", "[a]", "-ac", "2", "-c:a", "aac", "-b:a", "128k",
            str(path),
        ],
        capture_output=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")


def _clear_peak_cache() -> None:
    with timeline._AUDIO_PEAK_LOCK:
        timeline._AUDIO_PEAK_CACHE.clear()
        timeline._AUDIO_PEAK_INFLIGHT.clear()


def test_detect_audio_peak_times_finds_bursts_from_pcm_and_caches(tmp_path, monkeypatch):
    audio = tmp_path / "talk.m4a"
    _make_burst_audio(audio)
    _clear_peak_cache()

    launched = []
    real_popen = subprocess.Popen

    def spy_popen(cmd, *args, **kwargs):
        launched.append(list(cmd))
        return real_popen(cmd, *args, **kwargs)

    monkeypatch.setattr(timeline.subprocess, "Popen", spy_popen)
    peaks = timeline.detect_audio_peak_times(audio, max_peaks=4)

    assert len(peaks) == 4
    for found, expected in zip(peaks, (5.0, 12.0, 20.0, 27.0)):
        assert expected - 0.1 <= found <= expected + 0.35, peaks
    decodes = [cmd for cmd in launched if Path(cmd[0]).name == "ffmpeg"]
    assert len(decodes) == 1
    assert "astats" not in " ".join(decodes[0])
    assert decodes[0][decodes[0].index("-ar") + 1] == str(timeline.AUDIO_PEAK_SAMPLE_RATE)

    # The same file answers from the cache without another decode or probe.
    launched.clear()
    assert timeline.detect_audio_peak_times(audio, max_peaks=4) == peaks
    assert launched == []


def test_detect_audio_peak_times_singleflights_concurrent_callers(tmp_path, monkeypatch):
    audio = tmp_path / "talk.m4a"
    audio.write_bytes(b"audio")
    _clear_peak_cache()
    calls = 0

    def slow_measure(_path, _max_peaks):
        nonlocal calls
        calls += 1
        time.sleep(0.1)
        return [3.0, 9.0]

    monkeypatch.setattr(timeline, "_measure_audio_peak_times", slow_measure)
    results = []
    threads = [threading.Thread(target=lambda: results.append(timeline.detect_audio_peak_times(audio))) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert calls == 1
    assert results == [[3.0, 9.0]] * 4


def test_loudest_spaced_windows_skips_silence_and_keeps_spacing():
    import numpy as np

    levels = np.zeros(400, dtype=np.float32)
    levels[[20, 22, 100, 120, 300]] = [5.0, 6.0, 4.5, 4.0, 3.0]
    # 20 is 0.1 s from 22 and 100 (5.0 s) is 3.9 s from it: both too close to a louder peak.
    assert timeline._loudest_spaced_windows(levels, 8) == [1.1, 6.0, 15.0]
    assert timeline._loudest_spaced_windows(np.zeros(10, dtype=np.float32), 8) == []


def _pipeline_config(**extra):
    return SimpleNamespace(
        max_video_duration=5400, clip_duration=30, max_clips=2, fast_mode_max_clips=2,
        monetization_enabled=False, transcription_provider="assemblyai", **extra,
    )


def _patch_upload_pipeline(monkeypatch, source: Path, *, copy_owed: bool):
    monkeypatch.setattr(vs_mod, "get_config", lambda: _pipeline_config())
    monkeypatch.setattr(vs_mod.VideoService, "resolve_local_video_path", staticmethod(lambda _: source))
    monkeypatch.setattr(vs_mod, "materialize_stored_upload", AsyncMock(return_value=source))
    monkeypatch.setattr(vs_mod, "upload_needs_remote_copy", AsyncMock(return_value=copy_owed))
    monkeypatch.setattr(vs_mod.VideoService, "_get_file_duration", staticmethod(lambda _: 60))
    monkeypatch.setattr(vs_mod.VideoService, "_drop_static_segments", staticmethod(lambda _p, segs, **_kw: segs))
    monkeypatch.setattr(vs_mod.VideoService, "_refine_segment_openings", staticmethod(lambda s, *_: s))
    monkeypatch.setattr(vs_mod.VideoService, "_review_segment_edges", AsyncMock(side_effect=lambda s, *_: s))
    monkeypatch.setattr(vs_mod, "persist_cache_sidecar", lambda *_: None)
    monkeypatch.setattr(vs_mod.MediaStorage, "save_source_metadata", lambda *_a, **_kw: None)
    monkeypatch.setattr(vs_mod, "prefetch_audio_peak_times", lambda _path: None)


ANALYSIS = json.dumps({
    "most_relevant_segments": [{"start_time": "00:00", "end_time": "00:20", "text": "hello"}],
    "summary": "s",
    "key_topics": [],
})


@pytest.mark.asyncio
async def test_upload_copy_overlaps_transcription_instead_of_blocking_it(monkeypatch, tmp_path):
    source = tmp_path / "fresh_upload.mp4"
    source.write_bytes(b"video")
    _patch_upload_pipeline(monkeypatch, source, copy_owed=True)

    events: list[str] = []
    upfront_copies: list[str] = []
    copy_done = asyncio.Event()

    async def upfront_copy(url):
        upfront_copies.append(url)

    async def prepare_with_copy(path: Path) -> Path:
        # prepare_source copies the upload to object storage before normalizing it.
        events.append("copy_start")
        await asyncio.sleep(0.15)
        events.append("copy_end")
        copy_done.set()
        return path

    async def transcribe(path: Path, **_kwargs) -> str:
        events.append("transcribe_start")
        path.with_suffix(".transcript_cache.json").write_text(
            json.dumps({
                "transcription_profile": transcription_profile(None),
                "words": [{"text": "hello", "start": 0, "end": 500}],
            }), encoding="utf-8"
        )
        return "[00:00 - 00:05] hello world"

    monkeypatch.setattr(vs_mod, "persist_local_upload", upfront_copy)
    monkeypatch.setattr(vs_mod.VideoService, "prepare_source", staticmethod(prepare_with_copy))
    monkeypatch.setattr(vs_mod.VideoService, "generate_transcript", staticmethod(transcribe))

    result = await vs_mod.VideoService.process_video_complete(
        "upload://fresh_upload.mp4", "upload", processing_mode="fast", cached_analysis_json=ANALYSIS,
    )

    assert upfront_copies == []  # no blocking copy before transcription
    assert events.index("transcribe_start") < events.index("copy_end")
    assert copy_done.is_set()
    assert len(result["segments_to_render"]) == 1


@pytest.mark.asyncio
async def test_upload_copy_still_runs_first_when_transcript_is_cached(monkeypatch, tmp_path):
    source = tmp_path / "upload.mp4"
    source.write_bytes(b"video")
    source.with_suffix(".transcript_cache.json").write_text(
        json.dumps({
            "transcription_profile": transcription_profile(None),
            "words": [{"text": "hello", "start": 0, "end": 500}],
        }), encoding="utf-8"
    )
    _patch_upload_pipeline(monkeypatch, source, copy_owed=True)
    events: list[str] = []

    async def upfront_copy(url):
        events.append(f"copy:{url}")

    async def prepare(path: Path) -> Path:
        events.append("prepare")
        return path

    monkeypatch.setattr(vs_mod, "persist_local_upload", upfront_copy)
    monkeypatch.setattr(vs_mod.VideoService, "prepare_source", staticmethod(prepare))
    monkeypatch.setattr(vs_mod.VideoService, "generate_transcript", AsyncMock(side_effect=AssertionError("cached")))

    await vs_mod.VideoService.process_video_complete(
        "upload://upload.mp4", "upload", processing_mode="fast",
        cached_transcript="[00:00 - 00:05] hello world", cached_analysis_json=ANALYSIS,
    )
    assert events == ["copy:upload://upload.mp4", "prepare"]


@pytest.mark.asyncio
async def test_prepare_source_copies_a_local_upload_before_normalizing(monkeypatch, tmp_path):
    from src.media import upload_ingest

    uploads = tmp_path / "uploads"
    uploads.mkdir()
    source = uploads / "clip.mp4"
    source.write_bytes(b"video")
    order: list[str] = []

    async def persist(url):
        order.append(f"copy:{url}")

    monkeypatch.setattr(upload_ingest, "get_config", lambda: SimpleNamespace(temp_dir=str(tmp_path)))
    monkeypatch.setattr(upload_ingest, "persist_local_upload", persist)
    monkeypatch.setattr(vs_mod, "normalize_source_media", lambda path: order.append("normalize") or path)

    assert await vs_mod.VideoService.prepare_source(source) == source
    assert order == ["copy:upload://clip.mp4", "normalize"]


@pytest.mark.asyncio
async def test_audio_peaks_prefetch_runs_next_to_transcription(monkeypatch, tmp_path):
    source = tmp_path / "talk.mp4"
    source.write_bytes(b"video")
    _patch_upload_pipeline(monkeypatch, source, copy_owed=False)
    prefetch_started = threading.Event()
    transcript_saw_prefetch = []

    def prefetch(path):
        assert Path(path) == source
        prefetch_started.set()

    async def transcribe(path: Path, **_kwargs) -> str:
        transcript_saw_prefetch.append(await asyncio.to_thread(prefetch_started.wait, 1.0))
        path.with_suffix(".transcript_cache.json").write_text(
            json.dumps({
                "transcription_profile": transcription_profile(None),
                "words": [{"text": "hello", "start": 0, "end": 500}],
            }), encoding="utf-8"
        )
        return "[00:00 - 00:05] hello world"

    monkeypatch.setattr(vs_mod, "prefetch_audio_peak_times", prefetch)
    monkeypatch.setattr(vs_mod.VideoService, "prepare_source", staticmethod(AsyncMock(side_effect=lambda p: p)))
    monkeypatch.setattr(vs_mod.VideoService, "generate_transcript", staticmethod(transcribe))

    await vs_mod.VideoService.process_video_complete(
        "upload://talk.mp4", "upload", processing_mode="fast", cached_analysis_json=ANALYSIS,
    )
    assert transcript_saw_prefetch == [True]


@pytest.mark.asyncio
async def test_source_metadata_upload_overlaps_analysis_and_finishes_before_return(monkeypatch, tmp_path):
    source = tmp_path / "talk.mp4"
    source.write_bytes(b"video")
    source.with_suffix(".transcript_cache.json").write_text(
        json.dumps({
            "transcription_profile": transcription_profile(None),
            "words": [{"text": "hello", "start": 0, "end": 500}],
        }), encoding="utf-8"
    )
    _patch_upload_pipeline(monkeypatch, source, copy_owed=False)
    monkeypatch.setattr(vs_mod.VideoService, "prepare_source", staticmethod(AsyncMock(side_effect=lambda p: p)))
    events: list[str] = []

    def slow_metadata(_self, _path):
        events.append("metadata_start")
        time.sleep(0.2)
        events.append("metadata_end")

    real_select = vs_mod.VideoService._select_highlight_segments

    async def select(**kwargs):
        events.append("analysis_start")
        return await real_select(**kwargs)

    monkeypatch.setattr(vs_mod.MediaStorage, "save_source_metadata", slow_metadata)
    monkeypatch.setattr(vs_mod.VideoService, "_select_highlight_segments", staticmethod(select))

    await vs_mod.VideoService.process_video_complete(
        "upload://talk.mp4", "upload", processing_mode="fast",
        cached_transcript="[00:00 - 00:05] hello world", cached_analysis_json=ANALYSIS,
    )
    assert events.index("analysis_start") < events.index("metadata_end")
    assert events[-1] == "metadata_end"


@pytest.mark.asyncio
async def test_failed_pipeline_still_finishes_source_metadata_upload(monkeypatch, tmp_path):
    source = tmp_path / "talk.mp4"
    source.write_bytes(b"video")
    source.with_suffix(".transcript_cache.json").write_text(
        json.dumps({
            "transcription_profile": transcription_profile(None),
            "words": [{"text": "hello", "start": 0, "end": 500}],
        }), encoding="utf-8"
    )
    _patch_upload_pipeline(monkeypatch, source, copy_owed=False)
    monkeypatch.setattr(vs_mod.VideoService, "prepare_source", staticmethod(AsyncMock(side_effect=lambda p: p)))
    finished = []

    def slow_metadata(_self, _path):
        time.sleep(0.15)
        finished.append(True)

    monkeypatch.setattr(vs_mod.MediaStorage, "save_source_metadata", slow_metadata)
    monkeypatch.setattr(
        vs_mod.VideoService, "_select_highlight_segments",
        staticmethod(AsyncMock(side_effect=RuntimeError("analysis down"))),
    )

    with pytest.raises(RuntimeError, match="analysis down"):
        await vs_mod.VideoService.process_video_complete(
            "upload://talk.mp4", "upload", processing_mode="fast",
            cached_transcript="[00:00 - 00:05] hello world",
        )
    assert finished == [True]


@pytest.mark.asyncio
async def test_edge_review_runs_every_clip_in_one_concurrent_round(monkeypatch):
    monkeypatch.setattr(ai, "get_clip_edge_agent", lambda: object())
    monkeypatch.setattr(ai, "get_config", lambda: SimpleNamespace(llm="openai:gpt-5", clip_edge_llm=None, rerank_llm=None))
    active = 0
    peak = 0

    async def fake_run(_agent, prompt, timeout_seconds=None):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.02)
        active -= 1
        number = int(prompt.split("CLIP ", 1)[1].split("\n", 1)[0])
        return SimpleNamespace(output=ai.ClipEdgeReview(clips=[ai.ClipEdges(
            clip=number, opening_problem="none", closing_problem="none", opening_id=1, closing_id=2,
        )]))

    monkeypatch.setattr(ai, "_run_transcript_analysis", fake_run)
    clips = [
        {"clip": n, "title": "", "about": "", "first": 1, "last": 2,
         "opening": [{"id": 1, "text": "a"}], "closing": [{"id": 2, "text": "b"}]}
        for n in range(1, 25)
    ]
    answers = await ai.review_clip_edges(clips)

    assert peak == 24
    assert answers == {n: (1, 2) for n in range(1, 25)}


class _Outline(BaseModel):
    chapters: list[str]


@pytest.mark.asyncio
async def test_native_anthropic_models_cache_the_system_prompt(monkeypatch):
    captured = []

    def handler(request):
        captured.append(json.loads(request.content))
        return httpx.Response(200, json={
            "id": "msg_test", "type": "message", "role": "assistant", "model": "claude-sonnet-5-5",
            "content": [{"type": "text", "text": _Outline(chapters=["intro"]).model_dump_json()}],
            "stop_reason": "end_turn", "stop_sequence": None,
            "usage": {"input_tokens": 100, "output_tokens": 20},
        })

    config = SimpleNamespace(
        llm="anthropic:claude-sonnet-5-5", rerank_llm=None, openai_api_key=None, openrouter_api_key=None,
        openrouter_fallback_model="x/y", google_api_key=None, anthropic_api_key="test-key",
        ollama_base_url=None, ollama_api_key=None, as_runtime_settings=lambda: {},
    )
    real_provider = ai.AnthropicProvider
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        monkeypatch.setattr(ai, "AnthropicProvider", type("TestProvider", (), {
            "model_profile": staticmethod(real_provider.model_profile),
            "__new__": lambda cls, api_key=None: real_provider(api_key=api_key, http_client=client),
        }))
        monkeypatch.setattr(llm, "get_config", lambda: config)
        monkeypatch.setattr(llm, "apply_settings_to_process_env", lambda settings: None)
        llm._agents.clear()
        try:
            agent = llm.build_agent(_Outline, "Outline the source carefully.", structural=True)
            await agent.run("Transcript units ...")
        finally:
            llm._agents.clear()

    body = captured[0]
    assert "cache_control" in json.dumps(body["system"])
    assert body["max_tokens"] == llm.MAX_OUTPUT_TOKENS


@pytest.mark.asyncio
async def test_edge_review_only_runs_on_kept_candidate_window(monkeypatch, tmp_path):
    video = tmp_path / "source.mp4"
    video.write_bytes(b"video")

    segments = [
        {"start_time": f"00:{i:02d}", "end_time": f"00:{i + 15:02d}", "text": f"clip {i}"}
        for i in range(18)
    ]
    seen_counts = []

    async def fake_edge_review(segs, _path, _clip_length):
        seen_counts.append(len(segs))
        return segs

    monkeypatch.setattr(vs_mod, "load_cached_transcript_data", lambda _p: None)
    monkeypatch.setattr(vs_mod, "build_clip_signal_summary", lambda *_a, **_k: None)
    monkeypatch.setattr(
        vs_mod.VideoService,
        "analyze_transcript",
        AsyncMock(return_value=SimpleNamespace(summary="s", key_topics=[], most_relevant_segments=segments)),
    )
    monkeypatch.setattr(vs_mod.VideoService, "_refine_segment_openings", staticmethod(lambda s, *_: s))
    monkeypatch.setattr(vs_mod.VideoService, "_review_segment_edges", staticmethod(fake_edge_review))

    _, kept, clip_limit, _ = await vs_mod.VideoService._select_highlight_segments(
        video_path=video,
        transcript="[00:00 - 00:30] hello",
        cached_analysis_json=None,
        performance_context=None,
        clip_length="auto",
        processing_mode="fast",
        file_duration=120.0,
        progress_callback=None,
        should_cancel=None,
        runtime_config=SimpleNamespace(max_clips=10, fast_mode_max_clips=5, clip_duration=30),
        checkpoint={},
        save_checkpoint=AsyncMock(),
        max_clips=3,
    )

    assert clip_limit == 3
    assert seen_counts == [6]
    assert len(kept) == 6


@pytest.mark.asyncio
async def test_plan_segments_fx_runs_clips_concurrently_and_preserves_order(monkeypatch, tmp_path):
    video = tmp_path / "source.mp4"
    video.write_bytes(b"video")
    active = 0
    peak = 0
    beats_events = []

    class _FakeStyle:
        def to_json(self):
            return {"mode": "test"}

    class _FakePlan:
        def __init__(self, idx):
            self.idx = idx

        def model_dump(self, mode="json"):
            return {"clip": self.idx}

    class _FakeBeats:
        def __init__(self, idx):
            self.idx = idx

        def model_dump(self, mode="json"):
            return {"beats": self.idx}

    monkeypatch.setattr(vs_mod, "fx_active", lambda *_a: True)
    monkeypatch.setattr(
        vs_mod,
        "resolve_render_ranges",
        lambda *_a: SimpleNamespace(keep_ranges=[(0.0, 10.0)], output_offsets=[0.0], group_output_starts=None),
    )

    async def fake_plan_clip_fx(**kwargs):
        nonlocal active, peak
        await kwargs["broll"]
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.03)
        active -= 1
        idx = kwargs["clip_index"]
        return (
            SimpleNamespace(
                rule="llm",
                plan=_FakePlan(idx),
                beats=_FakeBeats(idx),
                words=[{"text": f"w{idx}"}],
                face_track={"idx": idx},
            ),
            {},
        )

    async def fake_attach(plan, _scratch):
        return plan, {}

    async def on_beats(clip_index, payload):
        beats_events.append((clip_index, payload))

    monkeypatch.setattr(vs_mod, "plan_clip_fx", fake_plan_clip_fx)
    monkeypatch.setattr(vs_mod, "_attach_reaction_files", fake_attach)

    segments = [{"start_time": f"00:{i:02d}", "end_time": f"00:{i + 10:02d}"} for i in range(6)]
    fx_jobs = {
        i: vs_mod.FxJob(style=_FakeStyle(), task_id="task-test", clip_index=i, cached_beats=None, on_beats=on_beats)
        for i in range(6)
    }

    planned = await vs_mod.VideoService._plan_segments_fx(
        video, segments, fx_jobs, "default", None, 60.0, tmp_path
    )

    assert peak >= 4
    assert [seg["edit_fx"] for seg in planned] == [{"clip": i} for i in range(6)]
    assert [seg["face_track"] for seg in planned] == [{"idx": i} for i in range(6)]
    assert len(beats_events) == 6


def test_log_static_parts_runs_checks_in_parallel(monkeypatch, tmp_path):
    video = tmp_path / "source.mp4"
    video.write_bytes(b"video")
    barrier = threading.Barrier(3, timeout=2.0)

    def fake_picture_is_static(_path, _ranges):
        barrier.wait()
        return False

    monkeypatch.setattr(vs_mod.VideoService, "_picture_is_static", staticmethod(fake_picture_is_static))
    parts = [{"part_number": i, "source_ranges": [(float(i * 10), float(i * 10 + 5))]} for i in range(1, 4)]

    # Completes only if all 3 parts execute concurrently and pass the barrier.
    vs_mod.VideoService._log_static_parts(video, parts)

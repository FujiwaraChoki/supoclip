"""Unit tests for render pipeline performance optimizations."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from unittest.mock import AsyncMock, patch

import cv2
import numpy as np
import pytest

from src.transcription_profile import transcription_profile
from src.media import common, ffmpeg, reframing, screen_text
from tests.unit.test_task_service import build_task_service


class _OkResult:
    returncode = 0
    stdout = ""
    stderr = ""


def test_encode_args_use_fast_presets_and_bounded_threads():
    final_args = ffmpeg.build_final_video_encode_args()
    assert final_args[final_args.index("-preset") + 1] == common.FINAL_VIDEO_PRESET
    assert common.FINAL_VIDEO_PRESET == "superfast"
    assert "-threads" in final_args
    assert int(final_args[final_args.index("-threads") + 1]) == common.FFMPEG_ENCODE_THREADS

    inter_args = ffmpeg.build_intermediate_video_encode_args()
    assert inter_args[inter_args.index("-preset") + 1] == common.INTERMEDIATE_VIDEO_PRESET
    assert common.INTERMEDIATE_VIDEO_PRESET == "ultrafast"
    assert "-threads" in inter_args


def test_ffprobe_cache_reuses_result_and_invalidates_on_file_change(tmp_path):
    clip = tmp_path / "sample.mp4"
    clip.write_bytes(b"v1")

    calls = 0

    def fake_run(cmd, timeout=60):
        nonlocal calls
        calls += 1
        res = _OkResult()
        res.stdout = '{"streams": [{"codec_type": "video", "width": 1920, "height": 1080}]}'
        return res

    with patch.object(ffmpeg, "run_ffmpeg_command", side_effect=fake_run):
        assert ffmpeg.ffprobe_video_size(clip) == (1920, 1080)
        assert ffmpeg.ffprobe_video_size(clip) == (1920, 1080)
        assert calls == 1

        # Changing file size invalidates the stat-keyed cache entry.
        clip.write_bytes(b"v2-longer-content")
        assert ffmpeg.ffprobe_video_size(clip) == (1920, 1080)
        assert calls == 2


def test_short_side_scale_filter_inline_in_final_render(tmp_path):
    assert ffmpeg.short_side_scale_filter(1080, 1920, 720) == "scale=720:1280:flags=bicubic,setsar=1"
    assert ffmpeg.short_side_scale_filter(720, 1280, 720) is None
    assert ffmpeg.short_side_scale_filter(1080, 1920, None) is None

    commands = []

    def fake_run(cmd, timeout=900):
        commands.append(cmd)
        return _OkResult()

    with (
        patch.object(reframing, "ffprobe_video_size", return_value=(1920, 1080)),
        patch.object(reframing, "ffprobe_has_audio", return_value=True),
        patch.object(reframing, "run_ffmpeg_command", side_effect=fake_run),
    ):
        ok, _, _ = reframing.render_reframed_clip_ffmpeg(
            tmp_path / "in.mp4",
            tmp_path / "out.mp4",
            "vertical",
            vertical_plan=("crop=608:1080:656:0,scale=1080:1920:flags=lanczos,setsar=1", "vf"),
            max_short_side=720,
        )

    assert ok is True
    vf = commands[0][commands[0].index("-vf") + 1]
    assert "scale=720:1280:flags=lanczos" in vf
    assert "scale=1080:1920" not in vf


def test_compositor_trims_before_quarter_res_background_blur():
    graph = reframing.build_vertical_compositor_filter(
        f"crop=608:1080:0:0,{reframing.VERTICAL_SCALE_CHAIN}",
        [(0.0, 5.0)],
        [(5.0, 10.0)],
    )
    assert "scale=270:480:" in graph
    assert "gblur=sigma=7:steps=2," in graph
    assert re.search(r"trim=start=5(?:\.0+)?,split=2", graph)


def test_build_ocr_page_png_stacks_three_grayscale_variants():
    frame = np.full((360, 640, 3), 200, dtype=np.uint8)
    built = screen_text.build_ocr_page_png(frame, region=(0.5, 1.0))
    assert built is not None
    png_bytes, out_w, out_h, top, bottom = built
    assert out_w == screen_text.READ_WIDTH
    assert out_h == 360
    assert (top, bottom) == (0.5, 1.0)
    decoded = cv2.imdecode(np.frombuffer(png_bytes, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
    assert decoded is not None
    assert decoded.shape == (out_h * 3, out_w)


@pytest.mark.asyncio
@pytest.mark.parametrize("workers, slow", [(1, False), (2, False), (4, False), (4, True)])
async def test_parallel_clip_rendering_preserves_order_and_runs_concurrently(tmp_path, workers, slow):
    service = build_task_service()
    service.config.clip_render_concurrency = workers
    service.config.temp_dir = str(tmp_path)
    service.task_repo.get_task_by_id = AsyncMock(return_value={"status": "queued"})
    service.task_repo.load_source_metadata = AsyncMock(return_value={})
    service.task_repo.save_workflow_plan = AsyncMock()
    service.video_service.process_video_complete = AsyncMock(
        return_value={
            "video_path": str(tmp_path / "src.mp4"),
            "transcript": "hello world",
            "analysis_json": "{}",
            "segments": [],
            "segments_to_render": [
                {"start_time": "00:00", "end_time": "00:10", "text": "clip 1"},
                {"start_time": "00:10", "end_time": "00:20", "text": "clip 2"},
                {"start_time": "00:20", "end_time": "00:30", "text": "clip 3"},
            ],
        }
    )

    if workers == 4:
        segments = service.video_service.process_video_complete.return_value["segments_to_render"]
        segments.append({"start_time": "00:30", "end_time": "00:40", "text": "clip 4"})
    active = 0
    peak_active = 0
    created_filenames = []
    second_started = asyncio.Event()

    async def fake_create_single_clip(_video_path, seg, idx, out_dir, *_args, **_kwargs):
        nonlocal active, peak_active
        if idx == 1:
            if workers == 4:
                assert active == int(slow)
            second_started.set()
        active += 1
        peak_active = max(peak_active, active)
        # Clip 1 finishes slower than clip 2 to prove commit order stays deterministic.
        if slow and idx == 0:
            await asyncio.wait_for(second_started.wait(), timeout=3)
        await asyncio.sleep(0.06 if idx == 0 else 0.01)
        active -= 1
        p = Path(out_dir) / f"clip_{idx + 1}.mp4"
        p.write_bytes(b"mp4")
        return {
            "clip_id": idx + 1,
            "filename": p.name,
            "path": str(p),
            "start_time": seg["start_time"],
            "end_time": seg["end_time"],
            "duration": 10.0,
            "text": seg["text"],
        }

    async def fake_create_clip(_db, **kwargs):
        await asyncio.wait_for(second_started.wait(), timeout=2)
        created_filenames.append((kwargs["clip_order"], kwargs["filename"]))
        return f"clip-id-{kwargs['clip_order']}"

    service.video_service.create_single_clip = AsyncMock(side_effect=fake_create_single_clip)
    service.clip_repo.create_clip = AsyncMock(side_effect=fake_create_clip)

    await service.process_task(task_id="task-par", url="upload://src.mp4", source_type="upload")

    assert peak_active == (4 if slow else min(workers, 3))
    assert created_filenames == [(i, f"clip_{i}.mp4") for i in range(1, 5 if workers == 4 else 4)]
    timings = json.loads(service.task_repo.update_task_runtime_metadata.await_args.kwargs["stage_timings_json"])
    assert timings["first_saved_seconds"] >= 0
    assert timings["persist_seconds"] >= 0


@pytest.mark.asyncio
async def test_parallel_beat_checkpoint_and_clip_persistence_are_serialized(tmp_path):
    """Concurrent beat checkpoints must never overlap clip DB transactions on self.db."""
    service = build_task_service()
    service.config.clip_render_concurrency = 2
    service.config.temp_dir = str(tmp_path)
    service.task_repo.get_task_by_id = AsyncMock(
        return_value={"status": "queued", "edit_style": {"intensity": "bold"}}
    )
    service.task_repo.save_workflow_plan = AsyncMock()
    service.video_service.process_video_complete = AsyncMock(
        return_value={
            "video_path": str(tmp_path / "src.mp4"),
            "transcript": "hello world",
            "analysis_json": "{}",
            "segments": [],
            "segments_to_render": [
                {"start_time": "00:00", "end_time": "00:10", "text": "clip 1"},
                {"start_time": "00:10", "end_time": "00:20", "text": "clip 2"},
            ],
        }
    )

    in_db = False
    overlap_detected = False
    clip1_persisting = asyncio.Event()

    async def fake_create_clip(_db, **kwargs):
        nonlocal in_db, overlap_detected
        if in_db:
            overlap_detected = True
        in_db = True
        clip1_persisting.set()
        await asyncio.sleep(0.05)
        in_db = False
        return f"clip-id-{kwargs['clip_order']}"

    orig_save = service.checkpoint_repo.save

    async def checked_save(db, task_id, input_key, patch):
        nonlocal in_db, overlap_detected
        if "edit_beats" in patch and in_db:
            overlap_detected = True
        return await orig_save(db, task_id, input_key, patch)

    service.clip_repo.create_clip = AsyncMock(side_effect=fake_create_clip)
    service.checkpoint_repo.save = AsyncMock(side_effect=checked_save)

    async def fake_create_single_clip(_video_path, seg, idx, out_dir, *_args, fx=None, **_kwargs):
        if idx == 1 and fx is not None and fx.on_beats is not None:
            # Wait until clip 1 is mid-transaction, then fire clip 2's beat checkpoint.
            await clip1_persisting.wait()
            await fx.on_beats(idx, {"beats": []})
        p = Path(out_dir) / f"clip_{idx + 1}.mp4"
        p.write_bytes(b"mp4")
        return {
            "clip_id": idx + 1,
            "filename": p.name,
            "path": str(p),
            "start_time": seg["start_time"],
            "end_time": seg["end_time"],
            "duration": 10.0,
            "text": seg["text"],
        }

    service.video_service.create_single_clip = AsyncMock(side_effect=fake_create_single_clip)

    await service.process_task(task_id="task-lock", url="upload://src.mp4", source_type="upload")
    assert overlap_detected is False


@pytest.mark.asyncio
async def test_cancelled_single_clip_cleans_up_written_file(tmp_path):
    """When a concurrent clip task is cancelled mid-render, its output file is removed."""
    from src.services import video_service as vs_mod

    source = tmp_path / "src.mp4"
    source.write_bytes(b"src")
    out_dir = tmp_path / "clips"
    out_dir.mkdir()

    started = asyncio.Event()
    written_paths: list[Path] = []

    def fake_create_optimized_clip(_vp, _s, _e, clip_path, *_args, **_kwargs):
        written_paths.append(Path(clip_path))
        Path(clip_path).write_bytes(b"rendered-mp4")
        Path(clip_path).with_suffix(".source_map.json").write_text("{}", encoding="utf-8")
        return True

    async def fake_run_in_thread(fn, *args, **kwargs):
        if fn is vs_mod.render_check.render_checked:
            fn(*args, **kwargs)
            started.set()
            await asyncio.sleep(5)
        return fn(*args, **kwargs)

    with (
        patch.object(vs_mod, "create_optimized_clip", fake_create_optimized_clip),
        patch.object(vs_mod, "run_in_thread", side_effect=fake_run_in_thread),
    ):
        task = asyncio.create_task(
            vs_mod.VideoService.create_single_clip(
                source,
                {"start_time": "00:00", "end_time": "00:10", "text": "hello"},
                0,
                out_dir,
            )
        )
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    assert len(written_paths) == 1
    assert not written_paths[0].exists()
    assert not written_paths[0].with_suffix(".source_map.json").exists()


@pytest.mark.asyncio
async def test_lazy_reserve_skips_reserve_download_when_primary_clips_pass(monkeypatch, tmp_path):
    """YouTube audio-first downloads only top clip_limit segments when none are static."""
    import json
    from types import SimpleNamespace
    from src.services import video_service as vs_mod
    from src.youtube_source import build_time_map, save_time_map

    audio = tmp_path / "audio.m4a"
    audio.write_bytes(b"audio")
    audio.with_suffix(".transcript_cache.json").write_text(
        json.dumps({
            "transcription_profile": transcription_profile(None),
            "words": [{"text": "hi", "start": 0, "end": 500}],
        }), encoding="utf-8"
    )
    render_file = tmp_path / "youtube-work" / "run1" / "render.mp4"
    render_file.parent.mkdir(parents=True)
    render_file.write_bytes(b"render")
    save_time_map(render_file, build_time_map([(0.0, 30.0), (40.0, 70.0)]))

    monkeypatch.setattr(vs_mod, "get_config", lambda: SimpleNamespace(
        max_video_duration=5400, clip_duration=30, max_clips=2, fast_mode_max_clips=2,
        youtube_download_max_bytes=2_000_000_000, youtube_proxy_url="http://proxy.example",
        monetization_enabled=False, transcription_provider="assemblyai",
    ))
    monkeypatch.setattr(vs_mod, "async_get_youtube_video_info", AsyncMock(return_value={"duration": 600}))
    monkeypatch.setattr(vs_mod, "cached_full_media", lambda *_a, **_kw: None)
    monkeypatch.setattr(vs_mod, "proxy_configured", lambda *_a, **_kw: True)
    monkeypatch.setattr(vs_mod, "download_analysis_source", lambda *_a, **_kw: (audio, True))
    monkeypatch.setattr(vs_mod.VideoService, "_get_file_duration", staticmethod(lambda _: 600))
    monkeypatch.setattr(vs_mod.VideoService, "prepare_source", AsyncMock(side_effect=lambda p: p))
    monkeypatch.setattr(vs_mod.VideoService, "_refine_segment_openings", staticmethod(lambda s, *_: s))
    monkeypatch.setattr(vs_mod.VideoService, "_review_segment_edges", AsyncMock(side_effect=lambda s, *_: s))
    monkeypatch.setattr(vs_mod, "persist_cache_sidecar", lambda *_: None)
    monkeypatch.setattr(vs_mod.MediaStorage, "save_source_metadata", lambda *_a, **_kw: None)

    materialized_calls: list[list[str]] = []

    def fake_materialize(_url, _vid, segments, **_kwargs):
        materialized_calls.append([seg["start_time"] for seg in segments])
        return render_file

    monkeypatch.setattr(vs_mod, "materialize_clip_source", fake_materialize)
    monkeypatch.setattr(vs_mod.VideoService, "_drop_static_segments", staticmethod(lambda _p, segs, **_kw: segs))

    candidates = [
        {"start_time": "00:00", "end_time": "00:30", "text": "clip 1"},
        {"start_time": "00:40", "end_time": "01:10", "text": "clip 2"},
        {"start_time": "02:00", "end_time": "02:30", "text": "reserve 1"},
        {"start_time": "03:00", "end_time": "03:30", "text": "reserve 2"},
    ]
    result = await vs_mod.VideoService.process_video_complete(
        "https://www.youtube.com/watch?v=abcdefghijk",
        "youtube",
        processing_mode="fast",
        cached_transcript="Existing transcript",
        cached_analysis_json=json.dumps({"most_relevant_segments": candidates}),
    )

    assert materialized_calls == [["00:00", "00:40"]]
    assert [s["start_time"] for s in result["segments_to_render"]] == ["00:00", "00:40"]


@pytest.mark.asyncio
async def test_lazy_reserve_backfills_only_dropped_segments_and_rejects_static_reserve(monkeypatch, tmp_path):
    """When primary clip #1 and reserve #1 are static, backfill fetches them incrementally and finalizes TimeMap."""
    import json
    from types import SimpleNamespace
    from src.services import video_service as vs_mod
    from src.youtube_source import build_time_map, save_time_map

    audio = tmp_path / "audio.m4a"
    audio.write_bytes(b"audio")
    audio.with_suffix(".transcript_cache.json").write_text(
        json.dumps({
            "transcription_profile": transcription_profile(None),
            "words": [{"text": "hi", "start": 0, "end": 500}],
        }), encoding="utf-8"
    )

    monkeypatch.setattr(vs_mod, "get_config", lambda: SimpleNamespace(
        max_video_duration=5400, clip_duration=30, max_clips=2, fast_mode_max_clips=2,
        youtube_download_max_bytes=2_000_000_000, youtube_proxy_url="http://proxy.example",
        monetization_enabled=False, transcription_provider="assemblyai",
    ))
    monkeypatch.setattr(vs_mod, "async_get_youtube_video_info", AsyncMock(return_value={"duration": 600}))
    monkeypatch.setattr(vs_mod, "cached_full_media", lambda *_a, **_kw: None)
    monkeypatch.setattr(vs_mod, "proxy_configured", lambda *_a, **_kw: True)
    monkeypatch.setattr(vs_mod, "download_analysis_source", lambda *_a, **_kw: (audio, True))
    monkeypatch.setattr(vs_mod.VideoService, "_get_file_duration", staticmethod(lambda _: 600))
    monkeypatch.setattr(vs_mod.VideoService, "prepare_source", AsyncMock(side_effect=lambda p: p))
    monkeypatch.setattr(vs_mod.VideoService, "_refine_segment_openings", staticmethod(lambda s, *_: s))
    monkeypatch.setattr(vs_mod.VideoService, "_review_segment_edges", AsyncMock(side_effect=lambda s, *_: s))
    monkeypatch.setattr(vs_mod, "persist_cache_sidecar", lambda *_: None)
    monkeypatch.setattr(vs_mod.MediaStorage, "save_source_metadata", lambda *_a, **_kw: None)

    materialized_calls: list[list[str]] = []
    cleaned_paths: list[Path] = []

    def fake_materialize(_url, _vid, segments, **_kwargs):
        idx = len(materialized_calls) + 1
        materialized_calls.append([seg["start_time"] for seg in segments])
        out = tmp_path / "youtube-work" / f"run{idx}" / "render.mp4"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"render")
        save_time_map(out, build_time_map([(float(i * 40), float(i * 40 + 30)) for i in range(len(segments))]))
        return out

    monkeypatch.setattr(vs_mod, "materialize_clip_source", fake_materialize)
    monkeypatch.setattr(
        vs_mod, "cleanup_downloaded_files", lambda _vid, source_path=None: cleaned_paths.append(Path(source_path))
    )

    static_starts = {"00:00", "02:00"}
    allow_all_flags: list[bool] = []

    def fake_drop(_path, segs, *, allow_all_static=True):
        allow_all_flags.append(allow_all_static)
        kept = [s for s in segs if s["start_time"] not in static_starts]
        if not kept and allow_all_static:
            return segs
        return kept

    monkeypatch.setattr(vs_mod.VideoService, "_drop_static_segments", staticmethod(fake_drop))

    candidates = [
        {"start_time": "00:00", "end_time": "00:30", "text": "static primary 1"},
        {"start_time": "00:40", "end_time": "01:10", "text": "good primary 2"},
        {"start_time": "02:00", "end_time": "02:30", "text": "static reserve 1"},
        {"start_time": "03:00", "end_time": "03:30", "text": "good reserve 2"},
    ]
    result = await vs_mod.VideoService.process_video_complete(
        "https://www.youtube.com/watch?v=abcdefghijk",
        "youtube",
        processing_mode="fast",
        cached_transcript="Existing transcript",
        cached_analysis_json=json.dumps({"most_relevant_segments": candidates}),
    )

    # Initial primary pass -> backfill reserve 1 -> reserve 1 rejected -> backfill reserve 2.
    assert materialized_calls == [
        ["00:00", "00:40"],
        ["00:40", "02:00"],
        ["00:40", "03:00"],
    ]
    assert allow_all_flags == [False, False, False]
    assert [s["start_time"] for s in result["segments_to_render"]] == ["00:40", "03:00"]
    assert Path(result["video_path"]).parent.name == "run3"
    assert sorted(p.parent.name for p in cleaned_paths) == ["run1", "run2"]


@pytest.mark.asyncio
async def test_lazy_reserve_replaces_all_static_primary_when_reserve_has_motion(monkeypatch, tmp_path):
    """With clip_limit=1, a plain static primary is replaced if a reserve clip has moving footage."""
    import json
    from types import SimpleNamespace
    from src.services import video_service as vs_mod
    from src.youtube_source import build_time_map, save_time_map

    audio = tmp_path / "audio.m4a"
    audio.write_bytes(b"audio")
    audio.with_suffix(".transcript_cache.json").write_text(
        json.dumps({
            "transcription_profile": transcription_profile(None),
            "words": [{"text": "hi", "start": 0, "end": 500}],
        }), encoding="utf-8"
    )

    monkeypatch.setattr(vs_mod, "get_config", lambda: SimpleNamespace(
        max_video_duration=5400, clip_duration=30, max_clips=1, fast_mode_max_clips=1,
        youtube_download_max_bytes=2_000_000_000, youtube_proxy_url="http://proxy.example",
        monetization_enabled=False, transcription_provider="assemblyai",
    ))
    monkeypatch.setattr(vs_mod, "async_get_youtube_video_info", AsyncMock(return_value={"duration": 600}))
    monkeypatch.setattr(vs_mod, "cached_full_media", lambda *_a, **_kw: None)
    monkeypatch.setattr(vs_mod, "proxy_configured", lambda *_a, **_kw: True)
    monkeypatch.setattr(vs_mod, "download_analysis_source", lambda *_a, **_kw: (audio, True))
    monkeypatch.setattr(vs_mod.VideoService, "_get_file_duration", staticmethod(lambda _: 600))
    monkeypatch.setattr(vs_mod.VideoService, "prepare_source", AsyncMock(side_effect=lambda p: p))
    monkeypatch.setattr(vs_mod.VideoService, "_refine_segment_openings", staticmethod(lambda s, *_: s))
    monkeypatch.setattr(vs_mod.VideoService, "_review_segment_edges", AsyncMock(side_effect=lambda s, *_: s))
    monkeypatch.setattr(vs_mod, "persist_cache_sidecar", lambda *_: None)
    monkeypatch.setattr(vs_mod.MediaStorage, "save_source_metadata", lambda *_a, **_kw: None)

    materialized_calls: list[list[str]] = []

    def fake_materialize(_url, _vid, segments, **_kwargs):
        idx = len(materialized_calls) + 1
        materialized_calls.append([seg["start_time"] for seg in segments])
        out = tmp_path / "youtube-work" / f"run{idx}" / "render.mp4"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"render")
        save_time_map(out, build_time_map([(float(i * 40), float(i * 40 + 30)) for i in range(len(segments))]))
        return out

    monkeypatch.setattr(vs_mod, "materialize_clip_source", fake_materialize)
    monkeypatch.setattr(vs_mod, "cleanup_downloaded_files", lambda *_a, **_kw: None)
    # Clip 00:00 is static without notice; reserve 01:00 has motion.
    monkeypatch.setattr(vs_mod, "local_ranges_for", lambda _p, ranges: ranges)
    monkeypatch.setattr(vs_mod, "segment_static_fraction", lambda _p, ranges: 1.0 if ranges[0][0] == 0.0 else 0.0)
    monkeypatch.setattr(vs_mod, "segment_shows_interruption_notice", lambda *_a: False)
    monkeypatch.setattr(vs_mod, "still_picture_shows_face", lambda *_a: False)

    candidates = [
        {"start_time": "00:00", "end_time": "00:30", "text": "static card"},
        {"start_time": "01:00", "end_time": "01:30", "text": "moving clip"},
    ]
    result = await vs_mod.VideoService.process_video_complete(
        "https://www.youtube.com/watch?v=abcdefghijk",
        "youtube",
        processing_mode="fast",
        cached_transcript="Existing transcript",
        cached_analysis_json=json.dumps({"most_relevant_segments": candidates}),
    )

    assert materialized_calls == [["00:00"], ["01:00"]]
    assert [s["start_time"] for s in result["segments_to_render"]] == ["01:00"]
    assert Path(result["video_path"]).parent.name == "run2"


@pytest.mark.asyncio
async def test_lazy_reserve_keeps_primary_for_static_podcast_when_all_reserves_are_static(monkeypatch, tmp_path):
    """When primary and every reserve are plain still frames (audio podcast), fall back to keeping primary."""
    import json
    from types import SimpleNamespace
    from src.services import video_service as vs_mod
    from src.youtube_source import build_time_map, save_time_map

    audio = tmp_path / "audio.m4a"
    audio.write_bytes(b"audio")
    audio.with_suffix(".transcript_cache.json").write_text(
        json.dumps({
            "transcription_profile": transcription_profile(None),
            "words": [{"text": "hi", "start": 0, "end": 500}],
        }), encoding="utf-8"
    )

    monkeypatch.setattr(vs_mod, "get_config", lambda: SimpleNamespace(
        max_video_duration=5400, clip_duration=30, max_clips=1, fast_mode_max_clips=1,
        youtube_download_max_bytes=2_000_000_000, youtube_proxy_url="http://proxy.example",
        monetization_enabled=False, transcription_provider="assemblyai",
    ))
    monkeypatch.setattr(vs_mod, "async_get_youtube_video_info", AsyncMock(return_value={"duration": 600}))
    monkeypatch.setattr(vs_mod, "cached_full_media", lambda *_a, **_kw: None)
    monkeypatch.setattr(vs_mod, "proxy_configured", lambda *_a, **_kw: True)
    monkeypatch.setattr(vs_mod, "download_analysis_source", lambda *_a, **_kw: (audio, True))
    monkeypatch.setattr(vs_mod.VideoService, "_get_file_duration", staticmethod(lambda _: 600))
    monkeypatch.setattr(vs_mod.VideoService, "prepare_source", AsyncMock(side_effect=lambda p: p))
    monkeypatch.setattr(vs_mod.VideoService, "_refine_segment_openings", staticmethod(lambda s, *_: s))
    monkeypatch.setattr(vs_mod.VideoService, "_review_segment_edges", AsyncMock(side_effect=lambda s, *_: s))
    monkeypatch.setattr(vs_mod, "persist_cache_sidecar", lambda *_: None)
    monkeypatch.setattr(vs_mod.MediaStorage, "save_source_metadata", lambda *_a, **_kw: None)

    materialized_calls: list[list[str]] = []
    cleaned_paths: list[Path] = []

    def fake_materialize(_url, _vid, segments, **_kwargs):
        idx = len(materialized_calls) + 1
        materialized_calls.append([seg["start_time"] for seg in segments])
        out = tmp_path / "youtube-work" / f"run{idx}" / "render.mp4"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"render")
        save_time_map(out, build_time_map([(float(i * 40), float(i * 40 + 30)) for i in range(len(segments))]))
        return out

    monkeypatch.setattr(vs_mod, "materialize_clip_source", fake_materialize)
    monkeypatch.setattr(
        vs_mod, "cleanup_downloaded_files", lambda _vid, source_path=None: cleaned_paths.append(Path(source_path))
    )
    monkeypatch.setattr(vs_mod, "local_ranges_for", lambda _p, ranges: ranges)
    monkeypatch.setattr(vs_mod, "segment_static_fraction", lambda *_a: 1.0)
    monkeypatch.setattr(vs_mod, "segment_shows_interruption_notice", lambda *_a: False)
    monkeypatch.setattr(vs_mod, "still_picture_shows_face", lambda *_a: False)

    candidates = [
        {"start_time": "00:00", "end_time": "00:30", "text": "podcast clip 1"},
        {"start_time": "01:00", "end_time": "01:30", "text": "podcast clip 2"},
    ]
    result = await vs_mod.VideoService.process_video_complete(
        "https://www.youtube.com/watch?v=abcdefghijk",
        "youtube",
        processing_mode="fast",
        cached_transcript="Existing transcript",
        cached_analysis_json=json.dumps({"most_relevant_segments": candidates}),
    )

    assert materialized_calls == [["00:00"], ["01:00"]]
    assert [s["start_time"] for s in result["segments_to_render"]] == ["00:00"]
    assert Path(result["video_path"]).parent.name == "run1"
    assert [p.parent.name for p in cleaned_paths] == ["run2"]


def test_assemble_timeline_trims_in_parallel_and_uses_intermediate_preset(monkeypatch, tmp_path):
    """assemble_timeline trims slices concurrently, keeps exact order, and uses ultrafast/CRF 16."""
    import threading
    import time
    from src import youtube_source as ys

    piece_file = tmp_path / "piece.mp4"
    piece_file.write_bytes(b"piece")
    piece = ys.CachedPiece(start=0.0, end=60.0, path=piece_file)

    lock = threading.Lock()
    active = 0
    peak_active = 0

    def fake_trim(_source, dest, _offset, _duration):
        nonlocal active, peak_active
        with lock:
            active += 1
            peak_active = max(peak_active, active)
        time.sleep(0.05)
        dest.write_bytes(dest.name.encode("utf-8"))
        with lock:
            active -= 1

    concat_order: list[str] = []

    def fake_concat(files, dest, *, durations=None):
        concat_order.extend(p.name for p in files)
        dest.write_bytes(b"joined")

    monkeypatch.setattr(ys, "_trim_local", fake_trim)
    monkeypatch.setattr(ys, "_concat_local", fake_concat)

    dest = tmp_path / "render.mp4"
    tmap = ys.assemble_timeline(
        [(piece, 0.0, 10.0), (piece, 15.0, 25.0), (piece, 30.0, 40.0), (piece, 45.0, 55.0)],
        dest,
    )
    assert peak_active >= 2
    assert concat_order == ["slice-0.mkv", "slice-1.mkv", "slice-2.mkv", "slice-3.mkv"]
    assert len(tmap.spans) == 4


def test_trim_local_uses_intermediate_video_preset_and_crf(monkeypatch, tmp_path):
    from src import youtube_source as ys

    recorded_cmd: list[str] = []

    def fake_run(cmd, **_kwargs):
        recorded_cmd.extend(cmd)
        Path(cmd[-1]).write_bytes(b"mkv")
        return _OkResult()

    monkeypatch.setattr(ys.subprocess, "run", fake_run)
    ys._trim_local(tmp_path / "in.mp4", tmp_path / "out.mkv", 1.0, 5.0)
    assert recorded_cmd[recorded_cmd.index("-preset") + 1] == common.INTERMEDIATE_VIDEO_PRESET
    assert recorded_cmd[recorded_cmd.index("-crf") + 1] == str(common.INTERMEDIATE_CRF)


def test_section_cache_reuses_info_and_hls_across_windows_and_invalidates_on_error(monkeypatch, tmp_path):
    from src import youtube_proxy as yp

    extract_calls = 0
    expand_calls = 0
    v_fmt = {"format_id": "v", "protocol": "m3u8_native", "ext": "mp4", "height": 1080, "vcodec": "avc1", "acodec": "none", "fragments": [{"url": "https://v", "duration": 20.0}]}
    a_fmt = {"format_id": "a", "protocol": "m3u8_native", "ext": "m4a", "vcodec": "none", "acodec": "aac", "fragments": [{"url": "https://a", "duration": 20.0}]}

    def fake_live_info(_url, _opts):
        nonlocal extract_calls
        extract_calls += 1
        return {"duration": 20.0, "formats": [v_fmt, a_fmt]}

    def fake_expand(fmt, *_args):
        nonlocal expand_calls
        expand_calls += 1
        return fmt

    def fake_native(_opts, _url, _vid, _fmt, stem, _frags):
        p = Path(str(stem) + ".mp4")
        p.write_bytes(b"data")
        return p

    def fake_mux(_v, _a, dest, **_kw):
        dest.write_bytes(b"muxed")

    monkeypatch.setattr(yp, "_live_info", fake_live_info)
    monkeypatch.setattr(yp, "expand_hls_format", fake_expand)
    monkeypatch.setattr(yp, "native_download_format", fake_native)
    monkeypatch.setattr(yp, "_mux_local_window", fake_mux)

    budget = yp.ByteBudget(10_000_000)
    opts = {
        "proxy": "http://proxy.example:8080",
        "_youtube_deadline": 1e12,
        "_youtube_overall_deadline": 1e12,
    }
    cache: dict = {}
    yp._download_section_attempt(
        "https://youtube.com/watch?v=abcdefghijk", "abcdefghijk", 0.0, 5.0,
        tmp_path / "w1.mp4", task_id="t1", budget=budget, fallback=None, options=dict(opts),
        section_cache=cache,
    )
    yp._download_section_attempt(
        "https://youtube.com/watch?v=abcdefghijk", "abcdefghijk", 10.0, 15.0,
        tmp_path / "w2.mp4", task_id="t1", budget=budget, fallback=None, options=dict(opts),
        section_cache=cache,
    )
    assert extract_calls == 1
    assert expand_calls == 2  # once for video + once for audio, reused for window 2

    # Failure invalidates the cached session entry.
    monkeypatch.setattr(yp, "native_download_format", lambda *_a, **_kw: (_ for _ in ()).throw(yp.YouTubeDownloadError("boom")))
    with pytest.raises(yp.YouTubeDownloadError):
        yp._download_section_attempt(
            "https://youtube.com/watch?v=abcdefghijk", "abcdefghijk", 15.0, 19.0,
            tmp_path / "w3.mp4", task_id="t1", budget=budget, fallback=None, options=dict(opts),
            section_cache=cache,
        )
    assert cache == {}


def test_frame_reader_prefetch_runs_in_parallel_and_respects_budget():
    import threading
    import time

    lock = threading.Lock()
    active = 0
    peak_active = 0
    called: list[float] = []

    def slow_read(_path, moment):
        nonlocal active, peak_active
        with lock:
            active += 1
            peak_active = max(peak_active, active)
            called.append(moment)
        time.sleep(0.04)
        with lock:
            active -= 1
        return [screen_text.ScreenWord(f"w{moment}", 0.1, 0.1, 0.2, 0.2, 90.0)]

    reader = screen_text.FrameReader(Path("clip.mp4"), budget=4, read=slow_read)
    # 1.04 quantizes to 1.0 (deduplicated); 5.0 exceeds budget=4 and must not be read.
    reader.prefetch([1.0, 1.04, 2.0, 3.0, 4.0, 5.0])

    assert peak_active >= 2
    assert sorted(called) == [1.0, 2.0, 3.0, 4.0]
    assert reader.budget == 0
    # Cached hits do not invoke slow_read again; un-read moment past budget returns None.
    assert reader(1.0)[0].text == "w1.0"
    assert reader(5.0) is None
    assert len(called) == 4


@pytest.mark.asyncio
async def test_upload_normalization_overlaps_with_transcription(monkeypatch, tmp_path):
    """prepare_source and generate_transcript execute concurrently for uploads needing transcription."""
    import json
    from types import SimpleNamespace
    from src.services import video_service as vs_mod

    source = tmp_path / "4k_upload.mp4"
    source.write_bytes(b"4k")

    monkeypatch.setattr(vs_mod, "get_config", lambda: SimpleNamespace(
        max_video_duration=5400, clip_duration=30, max_clips=2, fast_mode_max_clips=2,
        monetization_enabled=False, transcription_provider="assemblyai",
    ))
    monkeypatch.setattr(vs_mod.VideoService, "resolve_local_video_path", staticmethod(lambda _: source))
    monkeypatch.setattr(vs_mod, "materialize_stored_upload", AsyncMock(return_value=source))
    monkeypatch.setattr(vs_mod, "upload_needs_remote_copy", AsyncMock(return_value=False))
    monkeypatch.setattr(vs_mod.VideoService, "_get_file_duration", staticmethod(lambda _: 60))
    monkeypatch.setattr(vs_mod.VideoService, "_drop_static_segments", staticmethod(lambda _p, segs, **_kw: segs))
    monkeypatch.setattr(vs_mod.VideoService, "_refine_segment_openings", staticmethod(lambda s, *_: s))
    monkeypatch.setattr(vs_mod.VideoService, "_review_segment_edges", AsyncMock(side_effect=lambda s, *_: s))
    monkeypatch.setattr(vs_mod, "persist_cache_sidecar", lambda *_: None)
    monkeypatch.setattr(vs_mod.MediaStorage, "save_source_metadata", lambda *_a, **_kw: None)

    prepare_started = asyncio.Event()
    transcript_started = asyncio.Event()
    overlap_seen = False

    async def slow_prepare(path: Path) -> Path:
        nonlocal overlap_seen
        prepare_started.set()
        try:
            await asyncio.wait_for(transcript_started.wait(), timeout=1.0)
            overlap_seen = True
        except asyncio.TimeoutError:
            pass
        return path

    async def slow_transcript(path: Path, **_kwargs) -> str:
        nonlocal overlap_seen
        transcript_started.set()
        try:
            await asyncio.wait_for(prepare_started.wait(), timeout=1.0)
            overlap_seen = True
        except asyncio.TimeoutError:
            pass
        path.with_suffix(".transcript_cache.json").write_text(
            json.dumps({
                "transcription_profile": transcription_profile(None),
                "words": [{"text": "hello", "start": 0, "end": 500}],
            }), encoding="utf-8"
        )
        return "[00:00 - 00:05] hello world"

    monkeypatch.setattr(vs_mod.VideoService, "prepare_source", staticmethod(slow_prepare))
    monkeypatch.setattr(vs_mod.VideoService, "generate_transcript", staticmethod(slow_transcript))

    analysis = json.dumps({
        "most_relevant_segments": [{"start_time": "00:00", "end_time": "00:20", "text": "hello"}],
        "summary": "s",
        "key_topics": [],
    })
    result = await vs_mod.VideoService.process_video_complete(
        "upload://4k_upload.mp4",
        "upload",
        processing_mode="fast",
        cached_analysis_json=analysis,
    )
    assert overlap_seen is True
    assert len(result["segments_to_render"]) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("fail_save", [False, True])
async def test_single_encoder_cancellation_and_failed_save_cleanup(tmp_path, fail_save):
    from src.repositories.edit_transaction import TaskCancelled

    service = build_task_service()
    service.config.clip_render_concurrency = 1
    service.config.temp_dir = str(tmp_path)
    service.task_repo.get_task_by_id = AsyncMock(return_value={"status": "queued"})
    service.task_repo.load_source_metadata = AsyncMock(return_value={})
    service.video_service.process_video_complete = AsyncMock(return_value={
        "video_path": str(tmp_path / "source.mp4"),
        "transcript": "hello",
        "analysis_json": "{}",
        "segments": [],
        "segments_to_render": [
            {"start_time": "00:00", "end_time": "00:10"},
            {"start_time": "00:10", "end_time": "00:20"},
        ],
    })
    rendered = []
    second_started = asyncio.Event()
    save_failed = asyncio.Event()

    async def render(_video_path, _segment, index, out_dir, *args, **kwargs):
        if index == 1 and fail_save:
            second_started.set()
            await asyncio.wait_for(save_failed.wait(), timeout=2)
            await asyncio.sleep(0)
        output = Path(out_dir) / f"clip-{index}.mp4"
        output.write_bytes(b"video")
        rendered.append(output)
        return {**_segment, "path": str(output), "filename": output.name, "duration": 10}

    async def cancelled():
        return bool(rendered) and not fail_save

    async def fail_persistence(*args, **kwargs):
        await asyncio.wait_for(second_started.wait(), timeout=2)
        save_failed.set()
        raise RuntimeError("upload failed")

    service.video_service.create_single_clip = render
    service.clip_repo.create_clip = fail_persistence
    with pytest.raises(RuntimeError if fail_save else TaskCancelled):
        await service.process_task(task_id="cancelled", url="upload://source.mp4",
                                   source_type="upload", should_cancel=cancelled)
    assert len(rendered) == (2 if fail_save else 1)
    assert not any(path.exists() for path in rendered)

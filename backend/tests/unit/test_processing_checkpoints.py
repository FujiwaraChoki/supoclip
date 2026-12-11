import copy
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.config import Config, set_config_override
from src.repositories.task_checkpoint_repository import checkpoint_input_key
from src.services import video_service as module
from src.services.video_service import VideoService
from src.workflows.contracts import WorkflowOptions, WorkflowSpec


@pytest.fixture
def pipeline(tmp_path, monkeypatch):
    config = Config()
    config.temp_dir = str(tmp_path)
    config.media_storage = "local"
    config.transcription_provider = "assemblyai"
    config.transcription_language = "en"
    config.max_clips = 2
    set_config_override(config)
    source = tmp_path / "audio.m4a"
    source.write_bytes(b"audio")
    render = tmp_path / "render.mp4"
    render.write_bytes(b"video")
    words = {"words": [{"text": "Hello", "start": 0, "end": 500}], "text": "Hello"}
    segments = [{"start_time": "00:00", "end_time": "00:20", "text": "Hello",
                 "relevance_score": .9, "virality": {"total_score": 80}}]

    async def transcribe(*_args, **_kwargs):
        source.with_suffix(".transcript_cache.json").write_text(json.dumps(words))
        return "[00:00 - 00:20] Hello"

    transcription = AsyncMock(side_effect=transcribe)
    analysis = AsyncMock(return_value=SimpleNamespace(
        summary="A useful conversation", key_topics=["hello"], most_relevant_segments=segments,
    ))
    monkeypatch.setattr(module, "async_get_youtube_video_info", AsyncMock(return_value={"duration": 120}))
    monkeypatch.setattr(module, "cached_full_media", lambda *_: None)
    monkeypatch.setattr(module, "proxy_configured", lambda *_: True)
    monkeypatch.setattr(module, "download_analysis_source", lambda *a, **kw: (source, True))
    monkeypatch.setattr(module, "cleanup_downloaded_files", lambda *a, **kw: None)
    monkeypatch.setattr(module, "persist_cache_sidecar", lambda *_: None)
    monkeypatch.setattr(module, "MediaStorage", lambda: SimpleNamespace(save_source_metadata=lambda *_: None))
    monkeypatch.setattr(module, "build_clip_signal_summary", lambda *_: None)
    monkeypatch.setattr(VideoService, "prepare_source", AsyncMock(side_effect=lambda path: path))
    monkeypatch.setattr(VideoService, "_get_file_duration", lambda _: 120)
    monkeypatch.setattr(VideoService, "generate_transcript", transcription)
    monkeypatch.setattr(VideoService, "analyze_transcript", analysis)
    monkeypatch.setattr(VideoService, "_refine_segment_openings", lambda s, *_: s)
    monkeypatch.setattr(VideoService, "_drop_static_segments", lambda _, s: s)
    monkeypatch.setattr(VideoService, "download_video", AsyncMock(return_value=None))
    state = {"checkpoint": {}, "fail_sections": True, "downloaded_plans": []}

    def materialize(_url, _id, selected, **_kwargs):
        state["downloaded_plans"].append(copy.deepcopy(selected))
        if state["fail_sections"]:
            raise RuntimeError("Tunnel connection failed: 502 NO_HOST_CONNECTION")
        return render

    monkeypatch.setattr(module, "materialize_clip_source", materialize)

    async def save(patch):
        state["checkpoint"].update(copy.deepcopy(patch))

    async def run(**kwargs):
        return await VideoService.process_video_complete(
            "https://youtu.be/abcdefghijk", "youtube", task_id="task-1",
            checkpoint=copy.deepcopy(state["checkpoint"]), checkpoint_callback=save, **kwargs,
        )

    yield SimpleNamespace(run=run, state=state, source=source, words=words,
                          transcription=transcription, analysis=analysis, config=config)
    set_config_override(None)


@pytest.mark.parametrize("provider,setting", [
    ("soniox", "soniox_model"), ("whisper", "whisper_model"),
    ("assemblyai", "fast_mode_transcript_model"), ("assemblyai", "assembly_ai_speech_model"),
])
def test_transcription_settings_partition_both_caches(provider, setting):
    from src.services.task_service import TaskService

    config = SimpleNamespace(transcription_provider=provider, transcription_language="en")
    def keys():
        args = ("upload://one.mp4", "upload", "fast")
        return (TaskService._build_transcript_cache_key(TaskService._build_cache_key(*args), config, "fast"),
                checkpoint_input_key(*args, "auto", config))

    initial = keys()
    config.transcription_language = "de"
    assert all(a != b for a, b in zip(initial, keys()))
    config.transcription_language = "en"
    setattr(config, setting, "nano" if provider == "assemblyai" else "changed")
    assert all(a != b for a, b in zip(initial, keys()))
    config.transcription_provider = "youtube_captions"
    assert all(a != b for a, b in zip(initial, keys()))


@pytest.mark.asyncio
@pytest.mark.parametrize("tagged", [True, False])
async def test_untrusted_word_timings_force_a_fresh_analysis(pipeline, tagged):
    p = pipeline
    p.state["fail_sections"] = False
    timings = dict(p.words)
    if tagged:
        timings["transcription_profile"] = {"provider": "whisper", "language": "en", "model": "base"}
    p.source.with_suffix(".transcript_cache.json").write_text(json.dumps(timings))
    await p.run(cached_transcript="old", cached_analysis_json=json.dumps({
        "most_relevant_segments": [{"start_time": "00:00", "end_time": "00:20"}],
    }))
    p.transcription.assert_awaited_once()
    p.analysis.assert_awaited_once()


@pytest.mark.asyncio
async def test_fast_and_balanced_reuse_timings_for_the_same_resolved_models(pipeline):
    from src.transcription_profile import transcription_profile

    p = pipeline
    p.config.assembly_ai_speech_model = ""
    p.config.fast_mode_transcript_model = "universal-3-5-pro"
    p.state["fail_sections"] = False
    p.source.with_suffix(".transcript_cache.json").write_text(json.dumps({
        **p.words, "transcription_profile": transcription_profile(p.config, "fast"),
    }))
    await p.run(cached_transcript="Hello", processing_mode="balanced")
    p.transcription.assert_not_awaited()


def test_youtube_captions_replace_previous_provider_timings(tmp_path, monkeypatch):
    from src.media import transcription

    source = tmp_path / "source.mp4"
    source.with_suffix(".transcript_cache.json").write_text(json.dumps({"words": [{"text": "old"}]}))
    config = SimpleNamespace(transcription_provider="youtube_captions")
    monkeypatch.setattr(transcription, "get_config", lambda: config)
    monkeypatch.setattr(transcription, "_get_transcript_with_youtube_captions", lambda _: "New")
    assert transcription.get_video_transcript(source, source_url="https://example.com/video") == "New"
    data = transcription.load_cached_transcript_data(source)
    assert data["words"] == []
    assert data["transcription_profile"]["provider"] == "youtube_captions"


@pytest.mark.parametrize("provider", ["assemblyai", "whisper"])
def test_transcriber_writes_the_profile_that_processing_expects(provider, monkeypatch, tmp_path):
    from src.media import transcription
    from src.transcription_profile import transcription_profile

    config = SimpleNamespace(
        transcription_provider=provider, transcription_language="en", fast_mode_transcript_model="nano",
        assembly_ai_api_key="test", assembly_ai_http_timeout_seconds=5, whisper_model="base",
    )
    source = tmp_path / "recording.mp4"
    monkeypatch.setattr(transcription, "get_config", lambda: config)
    monkeypatch.setattr(transcription, "_prepare_audio_for_transcription", lambda path: path)
    monkeypatch.setattr(transcription, "format_transcript_for_analysis", lambda _: ["Hello"])
    monkeypatch.setattr(
        transcription, "_submit_and_wait_for_assemblyai_transcript",
        lambda *_: SimpleNamespace(text="Hello", words=[], status="completed"),
    )
    monkeypatch.setattr(transcription, "transcribe_with_whisper", lambda *_: {"text": "Hello", "segments": []})
    transcription.get_video_transcript(source, speech_model=config.fast_mode_transcript_model)
    saved = transcription.load_cached_transcript_data(source)
    assert saved["transcription_profile"] == transcription_profile(config, "fast")


@pytest.mark.asyncio
async def test_section_failure_reuses_paid_stages_and_restores_missing_word_timings(pipeline):
    p = pipeline
    with pytest.raises(Exception, match="Failed to download selected segments"):
        await p.run()
    assert p.state["checkpoint"]["transcript_data"]["words"] == p.words["words"]
    assert p.state["checkpoint"]["analysis"]
    assert p.state["checkpoint"]["candidates"]
    assert "segments" not in p.state["checkpoint"]
    p.source.with_suffix(".transcript_cache.json").unlink()
    p.state["fail_sections"] = False
    result = await p.run()
    p.transcription.assert_awaited_once()
    p.analysis.assert_awaited_once()
    assert p.state["downloaded_plans"][0] == p.state["downloaded_plans"][1]
    assert json.loads(p.source.with_suffix(".transcript_cache.json").read_text())["words"] == p.words["words"]
    assert p.state["checkpoint"]["segments"] == result["segments_to_render"]


@pytest.mark.asyncio
async def test_analysis_failure_does_not_repeat_transcription(pipeline):
    p = pipeline
    answer = p.analysis.return_value
    p.analysis.side_effect = [RuntimeError("provider unavailable"), answer]
    with pytest.raises(RuntimeError, match="provider unavailable"):
        await p.run()
    assert p.state["checkpoint"]["transcript"]
    assert "analysis" not in p.state["checkpoint"]
    p.state["fail_sections"] = False
    await p.run()
    p.transcription.assert_awaited_once()
    assert p.analysis.await_count == 2


@pytest.mark.asyncio
async def test_final_plan_is_frozen_even_if_later_visual_review_would_differ(pipeline, monkeypatch):
    p = pipeline
    p.state["fail_sections"] = False
    first = await p.run()
    monkeypatch.setattr(VideoService, "_drop_static_segments", lambda *_: [])
    monkeypatch.setattr(VideoService, "_refine_segment_openings", lambda *_: [])
    second = await p.run()
    assert first["segments_to_render"] == second["segments_to_render"]
    p.analysis.assert_awaited_once()
    p.transcription.assert_awaited_once()


@pytest.mark.asyncio
async def test_empty_analysis_with_saved_fallback_does_not_repeat_ai(pipeline):
    p = pipeline
    p.analysis.return_value.most_relevant_segments = []
    with pytest.raises(Exception, match="Failed to download selected segments"):
        await p.run()
    p.state["fail_sections"] = False
    await p.run()
    p.analysis.assert_awaited_once()


def test_checkpoint_keys_invalidate_changed_inputs_but_not_styling(pipeline):
    config = pipeline.config
    def key(url="upload://one.mp4", mode="balanced", length="auto"):
        return checkpoint_input_key(url, "upload", mode, length, config)
    original = key()
    assert key(url="upload://two.mp4") != original
    assert key(mode="fast") != original
    assert key(length="long") != original
    config.transcription_language = "de"
    assert key() != original


@pytest.mark.asyncio
@pytest.mark.parametrize("metadata_failure", ["geo", "timeout"])
async def test_metadata_failure_still_uses_saved_full_media(pipeline, monkeypatch, metadata_failure):
    from src.youtube_proxy import YouTubeGeoRestrictedError
    p = pipeline
    failure = YouTubeGeoRestrictedError() if metadata_failure == "geo" else TimeoutError("deadline")
    monkeypatch.setattr(module, "async_get_youtube_video_info", AsyncMock(side_effect=failure))
    monkeypatch.setattr(module, "cached_full_media", lambda *_: p.source)
    downloaded = AsyncMock(side_effect=AssertionError("Saved source should be used"))
    monkeypatch.setattr(VideoService, "download_video", downloaded)

    result = await p.run()

    assert result["video_path"] == str(p.source)
    p.transcription.assert_awaited_once()
    downloaded.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("metadata_failure", ["geo", "timeout"])
async def test_metadata_and_audio_failure_still_tries_independent_full_provider(pipeline, monkeypatch, metadata_failure):
    from unittest.mock import Mock
    from src import youtube_source
    from src.youtube_proxy import YouTubeGeoRestrictedError
    p = pipeline
    p.config.youtube_source_cache = False
    failure = YouTubeGeoRestrictedError() if metadata_failure == "geo" else TimeoutError("deadline")
    monkeypatch.setattr(module, "async_get_youtube_video_info", AsyncMock(side_effect=failure))
    monkeypatch.setattr(module, "download_analysis_source", youtube_source.download_analysis_source)
    monkeypatch.setattr(youtube_source, "download_audio_for_job", Mock(side_effect=YouTubeGeoRestrictedError()))
    full = Mock(return_value=p.source)
    monkeypatch.setattr(module, "download_youtube_video", full)

    result = await p.run()

    assert result["video_path"] == str(p.source)
    assert full.call_args.kwargs["skip_proxy"] is True
    p.transcription.assert_awaited_once()


@pytest.mark.asyncio
async def test_worker_shares_metadata_route_budget_with_media(pipeline, monkeypatch):
    from unittest.mock import Mock
    p = pipeline
    metadata = AsyncMock(return_value={"duration": 120})
    media = Mock(return_value=(p.source, False))
    monkeypatch.setattr(module, "async_get_youtube_video_info", metadata)
    monkeypatch.setattr(module, "download_analysis_source", media)

    await p.run()

    assert metadata.call_args.kwargs["budget"] is media.call_args.kwargs["budget"]


@pytest.mark.asyncio
async def test_worker_does_not_mask_storage_failure_after_geo_sections(pipeline, monkeypatch):
    from unittest.mock import Mock
    from src.youtube_proxy import YouTubeGeoRestrictedError
    p = pipeline
    monkeypatch.setattr(module, "materialize_clip_source", Mock(side_effect=YouTubeGeoRestrictedError()))
    error = OSError("disk full while restoring media")
    fallback = AsyncMock(side_effect=error)
    monkeypatch.setattr(VideoService, "download_video", fallback)

    with pytest.raises(OSError) as result:
        await p.run()

    assert result.value is error
    assert error.__context__ is None
    fallback.assert_awaited_once()


@pytest.fixture
def series(pipeline, monkeypatch):
    p = pipeline
    p.state["fail_sections"] = False
    planned = SimpleNamespace(
        segments=[{"start_time": "00:00", "end_time": "00:50", "workflow_meta": {"title": "One"}, "planned": True}],
        plan={"version": "wf-v1", "workflow": "series"},
        summary="A story", key_topics=["story"], to_cache_json=lambda: '{"version": "wf-v1"}',
    )
    plan = AsyncMock(return_value=planned)
    monkeypatch.setattr(VideoService, "_plan_workflow_segments", plan)
    monkeypatch.setattr(VideoService, "_log_static_parts", lambda *_: None)
    kwargs = {"workflow_spec": WorkflowSpec("series", WorkflowOptions(part_count=2), "short")}
    return SimpleNamespace(p=p, plan=plan, run=lambda: p.run(**kwargs))


@pytest.mark.asyncio
async def test_workflow_retry_finishes_the_frozen_plan_without_planning_again(series):
    first = await series.run()
    assert first["workflow_plan_restored"] is False
    series.plan.return_value = SimpleNamespace(segments=[], plan={"different": True})

    second = await series.run()

    series.plan.assert_awaited_once()
    assert second["workflow_plan_restored"] is True
    assert second["segments_to_render"] == first["segments_to_render"]
    assert second["workflow_plan"] == first["workflow_plan"]
    assert (second["summary"], second["analysis_json"]) == (first["summary"], first["analysis_json"])
    assert "candidates" not in series.p.state["checkpoint"]


@pytest.mark.asyncio
@pytest.mark.parametrize("requested, expected", [(None, 2), (1, 1), (3, 3)])
async def test_highlights_max_clips_replaces_the_default_count(pipeline, requested, expected):
    p = pipeline
    p.state["fail_sections"] = False
    # The default for this source is 2; the setting goes below it, or up to MAX_CLIPS above it.
    p.config.max_clips = 3 if requested == 3 else 2
    moments = [
        {"start_time": f"00:{start:02d}", "end_time": f"00:{start + 20:02d}", "text": "Hello",
         "relevance_score": .9, "virality": {"total_score": 80}}
        for start in (0, 20, 30)
    ]
    from src.services.video_service import VideoService as Service

    Service.analyze_transcript.return_value.most_relevant_segments = moments
    advanced = {"max_clips": requested} if requested else {}
    result = await p.run(workflow_spec=WorkflowSpec("highlights", WorkflowOptions(advanced=advanced), "auto"))
    assert len(result["segments_to_render"]) == expected


@pytest.mark.asyncio
async def test_a_retry_keeps_the_cold_open_of_the_frozen_plan(series):
    cold_open = {"first_unit": 40, "last_unit": 41, "range_count": 1, "from_part": 3}
    series.plan.return_value.segments[0]["workflow_meta"]["cold_open"] = cold_open
    series.plan.return_value.segments[0]["source_ranges"] = [[120.0, 125.0], [0.0, 50.0]]
    first = await series.run()
    series.plan.return_value = SimpleNamespace(segments=[], plan={"different": True})

    second = await series.run()

    assert second["workflow_plan_restored"] is True
    restored = second["segments_to_render"][0]
    assert restored["workflow_meta"]["cold_open"] == cold_open
    assert restored["source_ranges"] == first["segments_to_render"][0]["source_ranges"]


@pytest.mark.asyncio
async def test_new_word_timings_discard_a_frozen_workflow_plan(series):
    await series.run()
    series.p.source.with_suffix(".transcript_cache.json").unlink()
    series.p.state["checkpoint"].pop("transcript")
    series.p.state["checkpoint"].pop("transcript_data")

    result = await series.run()

    assert series.plan.await_count == 2
    assert result["workflow_plan_restored"] is False


@pytest.mark.asyncio
async def test_final_highlight_plan_needs_only_timing_sidecar(pipeline, monkeypatch):
    p = pipeline
    p.state["fail_sections"] = False
    first = await p.run()
    p.source.unlink()
    p.source.with_suffix(".transcript_cache.json").unlink()
    monkeypatch.setattr(module, "download_analysis_source", lambda *a, **kw: pytest.fail("fetched audio"))
    materialize = module.materialize_clip_source
    paths = []

    def check_words(*args, **kwargs):
        path = kwargs["audio_path"].with_suffix(".transcript_cache.json")
        paths.append(path)
        assert json.loads(path.read_text())["words"] == p.words["words"]
        return materialize(*args, **kwargs)

    monkeypatch.setattr(module, "materialize_clip_source", check_words)
    resumed = await p.run()
    assert resumed["segments_to_render"] == first["segments_to_render"]
    assert paths and not paths[0].exists()
    p.transcription.assert_awaited_once()
    p.analysis.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("cached", [False, True])
async def test_resumed_highlights_keep_words_on_full_media(pipeline, monkeypatch, tmp_path, cached):
    p = pipeline
    p.state["fail_sections"] = False
    first = await p.run()
    p.state["fail_sections"] = True
    full = tmp_path / "full.mp4"
    full.write_bytes(b"video")
    monkeypatch.setattr(module, "cached_full_media", lambda *_: full if cached else None)
    monkeypatch.setattr(module, "download_analysis_source", lambda *a, **kw: pytest.fail("fetched audio"))
    VideoService.download_video.return_value = full
    result = await p.run()
    assert result["segments_to_render"] == first["segments_to_render"]
    assert len(p.state["downloaded_plans"]) == (1 if cached else 2)
    assert VideoService.download_video.await_count == (0 if cached else 1)
    assert json.loads(full.with_suffix(".transcript_cache.json").read_text())["words"] == p.words["words"]


@pytest.mark.asyncio
async def test_changed_transcription_profile_requires_actual_audio(pipeline):
    p = pipeline
    p.state["fail_sections"] = False
    await p.run()
    p.state["checkpoint"]["transcript_data"]["transcription_profile"] = {
        "provider": "whisper", "language": "en", "model": "base",
    }
    await p.run()
    assert p.transcription.await_count == 2
    assert p.transcription.await_args.args[0] == p.source

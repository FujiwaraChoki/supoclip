"""A submitted Twitch clip comes back whole: its own first frame to its last.

The creator already chose the cut. Speech that starts late or stops early, a
trimmed plan left in the shared cache, a length preset the clip is too short
for and the free preview must all leave the range alone.

Only the download, the transcription and the database are replaced. The first
test renders with real ffmpeg; the others stop at the renderer's arguments.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from src import stream_source
from src.clip_cleanup import new_task_cleanup_settings
from src.clip_source_map import load_clip_source_ranges
from src.config import Config
from src.services import video_service as video_module
from src.services.video_service import VideoService
from tests.unit.test_task_service import build_task_service

CLIP_URL = "https://www.twitch.tv/example_channel/clip/ExamplePlay-01"
# Speech covers only the middle of the clip, with a pause and a filler inside it.
WORDS = [
    {"text": "No,", "start": 2600, "end": 2900},
    {"text": "um,", "start": 2950, "end": 3200},
    {"text": "wait.", "start": 3250, "end": 3600},
    {"text": "Look", "start": 5200, "end": 5500},
    {"text": "at", "start": 5500, "end": 5650},
    {"text": "that.", "start": 5650, "end": 6000},
]
TRANSCRIPT = "[00:02 - 00:03] No, um, wait.\n[00:05 - 00:06] Look at that."
# What a worker that treated the clip like a long video left behind: the spoken range only.
TRIMMED = {
    "start_time": "00:02", "end_time": "00:06", "text": "No, um, wait. Look at that.",
    "relevance_score": 0.9, "reasoning": "The spoken exchange.", "hook_title": "Look at that",
    "virality_score": 60, "hook_score": 15, "engagement_score": 15, "value_score": 15,
    "shareability_score": 15, "hook_type": "reaction", "opening_reviewed": True,
    "source_ranges": [[2.6, 6.0]],
}
TRIMMED_ANALYSIS = {"summary": "", "key_topics": [], "most_relevant_segments": [TRIMMED]}


@pytest.fixture
def clip_config(monkeypatch, tmp_path):
    config = Config()
    config.temp_dir = str(tmp_path)
    monkeypatch.setattr(video_module, "get_config", lambda: config)
    monkeypatch.setattr(stream_source, "get_config", lambda: config)
    monkeypatch.setattr("src.config.get_config", lambda: config)
    stream_source._operations.clear()
    yield config
    stream_source._operations.clear()


def _pipeline(config, monkeypatch, source: Path, *, task_row=None, cache=None, checkpoint=None):
    """The real task and video services around a local file standing in for the download."""
    downloads = []

    def download_video(url, duration=None, task_id=None, *, max_duration=None, operation=None):
        downloads.append(url)
        return source

    async def transcribe(path, processing_mode="fast", source_url=None):
        Path(path).with_suffix(".transcript_cache.json").write_text(
            json.dumps({"words": WORDS, "utterances": [], "text": "No, um, wait. Look at that."})
        )
        return TRANSCRIPT

    monkeypatch.setattr(video_module, "download_stream_video", download_video)
    monkeypatch.setattr(video_module, "download_stream_audio", lambda *a, **k: pytest.fail("audio-first download"))
    monkeypatch.setattr(video_module, "download_stream_sections", lambda *a, **k: pytest.fail("section download"))
    monkeypatch.setattr(VideoService, "generate_transcript", staticmethod(transcribe))
    monkeypatch.setattr(VideoService, "analyze_transcript", AsyncMock(side_effect=AssertionError("AI selection")))
    monkeypatch.setattr(VideoService, "prepare_source", AsyncMock(return_value=source))
    monkeypatch.setattr(VideoService, "_drop_static_segments", lambda _, segments, **__: segments)

    service = build_task_service()
    service.config.temp_dir = config.temp_dir
    service.video_service = VideoService()
    service.task_repo.get_task_by_id.return_value = {
        "status": "queued", "source_title": "Twitch Video", **(task_row or {}),
    }
    service.task_repo.load_source_metadata = AsyncMock(return_value={})
    service.task_repo.merge_preview = AsyncMock()
    if cache is not None:
        service.cache_repo.get_cache = AsyncMock(return_value=cache)
    if checkpoint is not None:
        service.checkpoint_repo.get.return_value = checkpoint
    return service, downloads


def _stub_source(config) -> Path:
    path = Path(config.temp_dir) / "stream-work" / "task" / "job" / "call" / "source.mp4"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"media")
    return path


def _mock_render(monkeypatch, duration):
    render = Mock(return_value=True)
    monkeypatch.setattr(VideoService, "_get_file_duration", lambda _: duration)
    monkeypatch.setattr(video_module, "create_optimized_clip", render)
    monkeypatch.setattr(video_module, "rendered_clip_duration", lambda *_: duration)
    return render


def _mean_colour(path: Path, at: float) -> tuple[float, float, float]:
    frame = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", f"{at:.3f}", "-i", str(path), "-frames:v", "1",
         "-vf", "scale=32:32", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        check=True, capture_output=True,
    ).stdout
    assert frame, f"no picture at {at:.2f}s"
    return tuple(sum(frame[channel::3]) / (len(frame) / 3) for channel in range(3))


def _duration(path: Path, stream: str = "") -> float:
    entry = "stream=duration" if stream else "format=duration"
    result = subprocess.run(
        ["ffprobe", "-v", "error", *(["-select_streams", stream] if stream else []),
         "-show_entries", entry, "-of", "csv=p=0", str(path)],
        check=True, capture_output=True, text=True,
    )
    return float(result.stdout.split()[0])


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg is required")
async def test_twitch_clip_renders_from_first_frame_to_last(clip_config, monkeypatch):
    """Red plays before anyone speaks, blue during the speech, green after it."""
    source = Path(clip_config.temp_dir) / "stream-work" / "task" / "job" / "call" / "source.mp4"
    source.parent.mkdir(parents=True)
    subprocess.run([
        "ffmpeg", "-v", "error", "-y",
        "-f", "lavfi", "-i", "color=c=red:s=320x180:r=30:d=2.5",
        "-f", "lavfi", "-i", "color=c=blue:s=320x180:r=30:d=3.5",
        "-f", "lavfi", "-i", "color=c=green:s=320x180:r=30:d=1.2",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=7.2",
        "-filter_complex", "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]", "-map", "[v]", "-map", "3:a",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(source),
    ], check=True, capture_output=True)
    length = _duration(source)
    monkeypatch.setattr("src.media.captions.emoji_rendering_supported", lambda: False)
    # A long preset the clip is far too short for, and a trimmed plan from an earlier attempt.
    service, downloads = _pipeline(
        clip_config, monkeypatch, source,
        cache={"transcript_text": TRANSCRIPT, "analysis_json": json.dumps(TRIMMED_ANALYSIS)},
        checkpoint={"analysis": TRIMMED_ANALYSIS, "candidates": [TRIMMED], "segments": [TRIMMED]},
    )

    await service.process_task(
        task_id="task", url=CLIP_URL, source_type="twitch", clip_length="long",
        cleanup_settings=new_task_cleanup_settings({}),
    )

    assert downloads == [CLIP_URL]
    saved = service.clip_repo.create_clip.await_args.kwargs
    clip = Path(saved["file_path"])
    assert (saved["start_time"], saved["end_time"]) == ("00:00", "00:07")
    assert load_clip_source_ranges(clip) == [(0.0, pytest.approx(length))]
    # Picture and sound both run the source's length; neither is cut to the speech.
    assert _duration(clip, "v:0") == pytest.approx(length, abs=0.1)
    assert _duration(clip, "a:0") == pytest.approx(length, abs=0.1)
    red, _, blue = _mean_colour(clip, 0.3)
    assert red > 150 and blue < 80, "the lead-in before the first word is missing"
    _, green, blue = _mean_colour(clip, _duration(clip, "v:0") - 0.3)
    assert green > 80 and blue < 80, "the ending after the last word is missing"


@pytest.mark.parametrize("clip_length", ["auto", "short", "long"])
async def test_trimmed_plan_in_the_shared_cache_never_trims_a_twitch_clip(clip_config, monkeypatch, clip_length):
    """A new task for a link an earlier worker trimmed: the cache holds its spoken-range plan."""
    duration = 13.226
    render = _mock_render(monkeypatch, duration)
    service, _ = _pipeline(
        clip_config, monkeypatch, _stub_source(clip_config),
        cache={"transcript_text": TRANSCRIPT, "analysis_json": json.dumps(TRIMMED_ANALYSIS)},
    )

    await service.process_task(
        task_id="task", url=CLIP_URL, source_type="twitch", clip_length=clip_length,
        cleanup_settings=new_task_cleanup_settings({"cut_long_pauses": False, "remove_filler_words": False}),
    )

    render.assert_called_once()
    args, kwargs = render.call_args
    assert args[1:3] == (0.0, duration)
    assert args[10] == [(0.0, duration)]
    assert kwargs["output_offsets"] == [0.0]
    saved = service.clip_repo.create_clip.await_args.kwargs
    assert saved["start_time"] == "00:00"
    assert saved["text"] == "No, um, wait. Look at that."
    # The whole clip replaces the trimmed plan for the next task that reads the cache.
    stored, = [
        json.loads(call.kwargs["analysis_json"])
        for call in service.cache_repo.upsert_cache.await_args_list
        if call.kwargs.get("analysis_json")
    ][-1]["most_relevant_segments"]
    assert stored["source_ranges"] == [[0.0, duration]]


async def test_free_preview_of_a_twitch_clip_is_the_whole_clip(clip_config, monkeypatch):
    """Default settings on a free preview: pause and filler cleanup are on, and still cut nothing."""
    duration = 28.4
    render = _mock_render(monkeypatch, duration)
    service, _ = _pipeline(clip_config, monkeypatch, _stub_source(clip_config), task_row={"preview": {}})

    await service.process_task(
        task_id="task", url=CLIP_URL, source_type="twitch",
        cleanup_settings=new_task_cleanup_settings({}),
    )

    render.assert_called_once()
    args, _ = render.call_args
    assert args[1:3] == (0.0, duration)
    assert args[10] == [(0.0, duration)]
    preview = service.task_repo.merge_preview.await_args.args[-1]
    assert (preview["found"], preview["rendered_position"], preview["locked"]) == (1, 1, [])
    service.clip_repo.create_clip.assert_awaited_once()

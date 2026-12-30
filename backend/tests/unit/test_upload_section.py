"""A part of a long upload, read from the bucket by a worker that doesn't have the file."""
from __future__ import annotations

import functools
import json
import logging
import subprocess
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.config import Config
from src.media import upload_section as module
from src.services import video_service as video_module
from src.services.task_service import TaskService
from src.services.video_service import VideoService
from src.source_range import SourceRange
from src.youtube_source import load_time_map

LENGTH = 120.0
SECRET = "X-Amz-Signature=secret"


class _RangeHandler(SimpleHTTPRequestHandler):
    """A static file with ranged reads, as a bucket serves a signed URL."""

    def do_GET(self):
        path = Path(self.translate_path(self.path))
        if not path.is_file():
            return self.send_error(404)
        size = path.stat().st_size
        wanted = self.headers.get("Range", "bytes=0-").removeprefix("bytes=").split("-")
        first, last = int(wanted[0]), int(wanted[1]) if wanted[1] else size - 1
        self.send_response(206)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Range", f"bytes {first}-{last}/{size}")
        self.send_header("Content-Length", str(last - first + 1))
        self.end_headers()
        with path.open("rb") as handle:
            handle.seek(first)
            try:
                self.wfile.write(handle.read(last - first + 1))
            except (BrokenPipeError, ConnectionResetError):
                pass

    def log_message(self, *_args):
        pass


@pytest.fixture(scope="module")
def bucket(tmp_path_factory):
    """Two minutes of video whose frames get brighter once a second, a keyframe every four seconds."""
    root = tmp_path_factory.mktemp("bucket")
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color=black:s=64x64:r=10:d={LENGTH:g},geq=lum='floor(T)*2':cb=128:cr=128",
        "-f", "lavfi", "-i", f"sine=440:d={LENGTH:g}", "-c:v", "libx264", "-preset", "ultrafast", "-g", "40", "-bf", "2",
        "-c:a", "aac", "-movflags", "+faststart", str(root / "day.mp4"),
    ], check=True)
    for name in ("day.mkv", "day.ts"):
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(root / "day.mp4"), "-c", "copy", str(root / name)], check=True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_RangeHandler, directory=str(root)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


@pytest.fixture
def remote(bucket, monkeypatch, tmp_path):
    """This machine has no copy of ``upload://s3/owner/id/day.<ext>``; the bucket does."""
    signed = []

    class Storage:
        enabled = True

        def source_reference(self, url):
            return url.replace("upload://s3/", "s3://media/uploads/")

        def signed_url(self, reference, _name, *, expires_in):
            signed.append(expires_in)
            return f"{bucket}/{Path(reference).name}?{SECRET}"

    config = Config()
    config.temp_dir = str(tmp_path / "worker")
    config.clip_edge_review = False
    monkeypatch.setattr(module, "MediaStorage", Storage)
    monkeypatch.setattr(module, "get_config", lambda: config)
    monkeypatch.setattr(video_module, "get_config", lambda: config)
    monkeypatch.setattr("src.services.task_service.get_config", lambda: config)
    monkeypatch.setattr("src.config.get_config", lambda: config)
    return SimpleNamespace(url="upload://s3/owner/id/day.mp4", signed=signed, temp=Path(config.temp_dir), config=config)


def _second_shown(path: Path, at: float) -> int:
    """Which second of the whole video the frame at ``at`` of this file comes from."""
    raw = subprocess.run([
        "ffmpeg", "-v", "error", "-ss", f"{at:.3f}", "-i", str(path), "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "yuv420p", "-",
    ], check=True, capture_output=True).stdout
    return round(raw[64 * 32 + 32] / 2)


@pytest.mark.parametrize("name", ["day.mp4", "day.mkv"])
async def test_only_the_part_is_read_and_its_timeline_is_exact(remote, name, tmp_path):
    section = await module.fetch_upload_section(
        remote.url.replace("day.mp4", name), 61.0, 90.0, tmp_path / "part", source_duration=LENGTH)
    span = load_time_map(section).spans[0]
    # Ten seconds either side, opening on the keyframe before.
    assert 47.0 <= span.original_start <= 51.0 and 99.0 <= span.original_end <= 101.0
    for source_time in (61.5, 75.5, 89.5):
        assert _second_shown(section, source_time - span.original_start) == int(source_time)
    assert remote.signed == [module.URL_LIFETIME_SECONDS]


@pytest.mark.parametrize("url,start,end,duration", [
    ("upload://s3/owner/id/day.ts", 60, 90, LENGTH),  # no index to seek by
    ("upload://s3/owner/id/day.mp4", 0, 100, LENGTH),  # most of the video
    ("upload://s3/owner/id/day.mp4", 60, 90, None),
    ("https://example.com/day.mp4", 60, 90, LENGTH),
])
async def test_the_whole_file_is_used_when_a_part_wont_do(remote, tmp_path, url, start, end, duration):
    assert await module.fetch_upload_section(url, start, end, tmp_path / "part", source_duration=duration) is None
    assert remote.signed == []


async def test_a_failed_read_falls_back_without_logging_the_signed_url(remote, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    missing = await module.fetch_upload_section(
        "upload://s3/owner/id/gone.mp4", 60, 90, tmp_path / "part", source_duration=LENGTH)
    # A file that ends before the part does is not passed off as the part.
    short = await module.fetch_upload_section(remote.url, 100, 200, tmp_path / "part", source_duration=400.0)
    assert missing is None and short is None
    assert not [path for path in (tmp_path / "part").iterdir() if path.suffix in {".mp4", ".mkv"}]
    assert "using the whole file" in caplog.text and "secret" not in caplog.text


async def test_a_file_on_this_machines_disk_is_used_as_it_is(remote, monkeypatch, tmp_path):
    local = tmp_path / "day.mp4"
    local.write_bytes(b"video")
    monkeypatch.setattr("src.media.upload_ingest.local_upload_path", lambda _url: local)
    assert await module.fetch_upload_section("upload://day.mp4", 60, 90, tmp_path / "part", source_duration=LENGTH) is None
    assert remote.signed == []


async def test_a_worker_without_the_file_transcribes_and_renders_only_its_part(remote, monkeypatch):
    from tests.unit.test_source_range import _Analysis, _duration, _segment

    def whole(*_args, **_kwargs):
        pytest.fail("the whole upload was downloaded")

    monkeypatch.setattr(VideoService, "resolve_local_video_path", staticmethod(whole))
    monkeypatch.setattr(video_module, "materialize_stored_upload", whole)
    monkeypatch.setattr(video_module, "upload_needs_remote_copy", AsyncMock(return_value=False))
    monkeypatch.setattr(VideoService, "prepare_source", staticmethod(AsyncMock(side_effect=lambda path: path)))
    monkeypatch.setattr(VideoService, "_drop_static_segments", staticmethod(lambda _path, segments: segments))
    monkeypatch.setattr(video_module, "build_clip_signal_summary", lambda *_: None)
    transcribed = []

    async def transcript(path, processing_mode="fast", source_url=None):
        transcribed.append(_duration(Path(path)))
        Path(path).with_suffix(".transcript_cache.json").write_text(json.dumps({
            "words": [{"text": "hello", "start": 2000, "end": 2500}], "utterances": [],
        }))
        return "[00:02 - 00:03] hello world"

    monkeypatch.setattr(VideoService, "generate_transcript", staticmethod(transcript))
    monkeypatch.setattr(
        VideoService, "analyze_transcript", staticmethod(AsyncMock(return_value=_Analysis([_segment("00:01", "00:09")]))))

    result = await VideoService.process_video_complete(
        remote.url, "video_url", task_id="task1", max_video_duration=7200, source_range=SourceRange(60, 90.0, LENGTH))

    assert transcribed == [pytest.approx(30.0, abs=0.2)]
    segment = result["segments_to_render"][0]
    assert (segment["start_time"], segment["end_time"]) == ("01:01", "01:09")
    render = Path(result["video_path"])
    opens = load_time_map(render).spans[0].original_start
    assert _duration(render) < 60
    # The word spoken at 62 s of the video, on the section's own clock, over the picture of 62 s.
    word = json.loads(render.with_suffix(".transcript_cache.json").read_text())["words"][0]
    assert word["start"] / 1000 == pytest.approx(62.0 - opens, abs=0.02)
    assert _second_shown(render, word["start"] / 1000 + 0.3) == 62
    # The job's own directory, removed when the task is done.
    assert render.parent == Path(result["source_range_dir"])


async def test_editing_a_clip_of_a_part_reads_just_its_footage(remote):
    metadata = {"source_range": SourceRange(50, 110.0, LENGTH).to_metadata()}
    section = await module.section_for_edit(remote.url, [[70.0, 75.0], [80.0, 85.0]], metadata)
    assert section.parent.parent == remote.temp / "source-ranges"
    span = load_time_map(section).spans[0]
    assert 55.0 <= span.original_start <= 60.5 and span.original_end <= 96.0
    # A clip of a whole video keeps using the whole file, and nothing is left behind when a part can't be read.
    assert await module.section_for_edit(remote.url, [[70.0, 75.0]], {}) is None
    assert await module.section_for_edit("upload://s3/owner/id/gone.mp4", [[70.0, 75.0]], metadata) is None
    assert list((remote.temp / "source-ranges").iterdir()) == [section.parent]
    TaskService(db=None, config=remote.config)._cleanup_source_video(section, "video_url", remote.url)
    assert not section.parent.exists()

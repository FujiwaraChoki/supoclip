"""Full-format proxy downloads of DASH formats keep their fragment list."""
import functools
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import logging
import threading

import pytest

from src import youtube_proxy as mod

VIDEO_ID = "abcdefghijk"
URL = f"https://www.youtube.com/watch?v={VIDEO_ID}"


class Quiet:
    def debug(self, *args): pass
    def info(self, *args): pass
    def warning(self, *args): pass
    def error(self, *args): pass


@pytest.fixture
def dash_server(tmp_path):
    served = tmp_path / "served"
    served.mkdir()
    for index in range(3):
        (served / f"seg{index}").write_bytes(f"segment-{index};".encode() * 64)
    requests = []

    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *args): pass

        def do_GET(self):
            requests.append(self.path)
            super().do_GET()

    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Handler, directory=str(served)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/", tmp_path, requests
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def _dash_audio(base: str) -> dict:
    # The shape yt-dlp's YouTube extractor gives a format from a DASH manifest.
    return {
        "format_id": "140",
        "ext": "m4a",
        "protocol": "http_dash_segments",
        "url": base + "manifest.mpd",
        "manifest_url": base + "manifest.mpd",
        "fragment_base_url": base,
        "fragments": [{"path": f"seg{index}", "duration": 5.0} for index in range(3)],
        "vcodec": "none",
        "acodec": "mp4a.40.2",
        "abr": 128,
    }


def test_full_download_of_a_dash_format_fetches_its_fragments(dash_server):
    base, directory, requests = dash_server
    options = {"quiet": True, "logger": Quiet(), "proxy": "", "socket_timeout": 5}

    path = mod.native_download_format(options, URL, VIDEO_ID, _dash_audio(base), directory / "audio")

    expected = b"".join(f"segment-{index};".encode() * 64 for index in range(3))
    assert path.read_bytes() == expected
    assert requests == ["/seg0", "/seg1", "/seg2"]


def test_full_download_of_a_dash_format_with_lazy_fragments(dash_server):
    base, directory, _requests = dash_server
    options = {"quiet": True, "logger": Quiet(), "proxy": "", "socket_timeout": 5}
    fmt = _dash_audio(base)
    listed = fmt["fragments"]
    fmt["fragments"] = lambda ctx: iter(listed)
    fmt["protocol"] = "http_dash_segments_generator"

    path = mod.native_download_format(options, URL, VIDEO_ID, fmt, directory / "audio")

    assert path.stat().st_size == sum(len(f"segment-{index};") * 64 for index in range(3))


def test_dash_format_without_fragments_fails_as_a_download_error(tmp_path):
    fmt = {"format_id": "140", "ext": "m4a", "protocol": "http_dash_segments",
           "url": "https://example.invalid/manifest.mpd", "vcodec": "none", "acodec": "mp4a.40.2"}
    options = {"quiet": True, "logger": Quiet(), "proxy": ""}

    with pytest.raises(mod.YouTubeDownloadError, match="no fragment list"):
        mod.native_download_format(options, URL, VIDEO_ID, fmt, tmp_path / "audio")


def test_audio_failure_logs_the_exception_type_and_traceback(monkeypatch, tmp_path, caplog):
    def broken_download(*_args, **_kwargs):
        raise KeyError("fragments")

    monkeypatch.setattr(mod, "extract_video_info", lambda *_a, **_kw: {
        "formats": [{"format_id": "140", "ext": "m4a", "protocol": "https",
                     "url": "https://example.invalid/a", "vcodec": "none", "acodec": "mp4a.40.2"}],
    })
    monkeypatch.setattr(mod, "native_download_format", broken_download)

    with caplog.at_level(logging.WARNING, logger=mod.logger.name):
        with pytest.raises(KeyError):
            mod._download_audio_attempt(
                URL, VIDEO_ID, tmp_path / "audio", task_id=None,
                budget=mod.ByteBudget(10**6), options={},
            )

    text = "\n".join(record.getMessage() for record in caplog.records)
    assert "error_type=KeyError" in text
    assert "broken_download" in text  # the traceback names the failing frame

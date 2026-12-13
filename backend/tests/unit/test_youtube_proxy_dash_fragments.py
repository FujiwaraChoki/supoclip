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


# A finished live stream (live-VOD), as yt-dlp's YouTube extractor gives it:
# _prepare_live_from_start_formats sets ``fragments = LazyList(gen({}))`` over
# _live_adaptive_fragments, which yields ``{"url": base?sq=N, "fragment_count": n}``
# with no fragment_base_url and protocol ``http_dash_segments``.
@pytest.fixture
def live_vod_server(tmp_path):
    from urllib.parse import parse_qs, urlparse

    segments = [f"live-{index};".encode() * 64 for index in range(4)]
    requests = []

    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *args): pass

        def do_GET(self):
            sequence = int(parse_qs(urlparse(self.path).query)["sq"][0])
            requests.append(sequence)
            body = segments[sequence]
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/videoplayback?itag=140", tmp_path, segments, requests
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def _live_vod_format(base: str, count: int, pulled: list | None = None, delay: float = 0.0) -> dict:
    import time
    from yt_dlp.utils import LazyList, update_url_query

    def gen(_ctx):
        if delay:
            time.sleep(delay)  # the HEAD request for X-Head-Seqnum
        for index in range(count):
            if pulled is not None:
                pulled.append(index)
            yield {"url": update_url_query(base, {"sq": str(index)}), "fragment_count": count}

    return {
        "format_id": "140",
        "ext": "m4a",
        "protocol": "http_dash_segments",
        "url": base,
        "target_duration": 5.0,
        "fragments": LazyList(gen({})),
        "vcodec": "none",
        "acodec": "mp4a.40.2",
        "abr": 128,
    }


def test_full_download_of_a_finished_live_stream_reads_its_lazy_fragment_list(live_vod_server):
    base, directory, segments, requests = live_vod_server
    options = {"quiet": True, "logger": Quiet(), "proxy": "", "socket_timeout": 5}

    path = mod.native_download_format(options, URL, VIDEO_ID, _live_vod_format(base, 4), directory / "audio")

    assert path.read_bytes() == b"".join(segments)
    assert requests == [0, 1, 2, 3]


def test_a_live_vod_fragment_list_is_also_sliceable_for_a_section(live_vod_server):
    base, _directory, _segments, _requests = live_vod_server
    fmt = _live_vod_format(base, 4)
    assert [fragment["url"].rsplit("sq=", 1)[1] for fragment in mod.resolve_fragments(fmt)] == ["0", "1", "2", "3"]


def test_a_fragment_list_over_the_size_cap_stops_reading_and_fails_clearly(live_vod_server, monkeypatch):
    base, directory, _segments, requests = live_vod_server
    monkeypatch.setattr(mod, "FRAGMENT_LIST_MAX_ITEMS", 3)
    pulled: list[int] = []
    fmt = _live_vod_format(base, 10_000, pulled)
    options = {"quiet": True, "logger": Quiet(), "proxy": "", "socket_timeout": 5}

    with pytest.raises(mod.FragmentListUnavailable, match="more than 3 fragments"):
        mod.native_download_format(options, URL, VIDEO_ID, fmt, directory / "audio")

    # Reading stopped at the cap instead of building the whole list, and nothing was downloaded.
    assert len(pulled) <= 4
    assert requests == []
    # A section download can't slice it either, and falls back as before.
    assert mod.select_window(_live_vod_format(base, 10_000), 0.0, 10.0) is None


def test_a_fragment_list_that_stalls_fails_within_the_time_cap(live_vod_server, monkeypatch):
    import time

    base, directory, _segments, requests = live_vod_server
    monkeypatch.setattr(mod, "FRAGMENT_LIST_MAX_SECONDS", 0.3)
    fmt = _live_vod_format(base, 4, delay=5.0)
    options = {"quiet": True, "logger": Quiet(), "proxy": "", "socket_timeout": 5}

    started = time.monotonic()
    with pytest.raises(mod.FragmentListUnavailable, match="took longer"):
        mod.native_download_format(options, URL, VIDEO_ID, fmt, directory / "audio")
    assert time.monotonic() - started < 2.0
    assert requests == []


def test_the_attempt_deadline_tightens_the_time_cap(live_vod_server):
    import time

    base, directory, _segments, _requests = live_vod_server
    fmt = _live_vod_format(base, 4, delay=5.0)
    options = {"quiet": True, "logger": Quiet(), "proxy": "", "socket_timeout": 5,
               "_youtube_deadline": time.monotonic() + 0.3}

    started = time.monotonic()
    with pytest.raises(mod.FragmentListUnavailable):
        mod.native_download_format(options, URL, VIDEO_ID, fmt, directory / "audio")
    assert time.monotonic() - started < 2.0

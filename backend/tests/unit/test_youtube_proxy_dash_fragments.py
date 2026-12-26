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
# _live_adaptive_fragments, which HEADs the base URL for X-Head-Seqnum and then
# yields ``{"url": base?sq=N, "fragment_count": n}`` for N < X-Head-Seqnum - 1,
# with no fragment_base_url and protocol ``http_dash_segments``.
@pytest.fixture
def live_vod_server(tmp_path):
    import time
    from urllib.parse import parse_qs, urlparse

    segments = [f"live-{index};".encode() * 64 for index in range(4)]
    state = {"head_delay": 0.0, "seqnum": len(segments) + 1, "drip": False,
             "drip_started": None, "drip_sent": 0, "drip_ended": None}
    requests = []
    heads = []

    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *args): pass

        def do_HEAD(self):
            heads.append(self.path)
            if state.get("head_status"):
                self.send_response(state["head_status"])
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if state["drip"]:
                # Never idle long enough for an inactivity timeout: one byte
                # every 50 ms, for about 15 s, before the headers end.
                state["drip_started"] = time.monotonic()
                payload = b"HTTP/1.1 200 OK\r\nX-Pad: " + b"a" * 300
                try:
                    for byte in payload:
                        self.wfile.write(bytes([byte]))
                        self.wfile.flush()
                        state["drip_sent"] += 1
                        time.sleep(0.05)
                except OSError:
                    pass
                state["drip_ended"] = time.monotonic()
                self.close_connection = True
                return
            if state["head_delay"]:
                time.sleep(state["head_delay"])
            self.send_response(200)
            self.send_header("X-Head-Seqnum", str(state["seqnum"]))
            self.send_header("Content-Length", "0")
            self.end_headers()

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
        yield {
            "base": f"http://127.0.0.1:{server.server_port}/videoplayback?itag=140",
            "dir": tmp_path, "segments": segments, "requests": requests, "heads": heads, "state": state,
        }
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def _live_vod_format(base: str, count: int, pulled: list | None = None) -> dict:
    from yt_dlp.utils import LazyList, update_url_query

    def gen(_ctx):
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


def _options(**extra):
    return {"quiet": True, "logger": Quiet(), "proxy": "", "socket_timeout": 5, **extra}


def test_full_download_of_a_finished_live_stream_reads_its_lazy_fragment_list(live_vod_server):
    server = live_vod_server
    pulled: list[int] = []

    path = mod.native_download_format(
        _options(), URL, VIDEO_ID, _live_vod_format(server["base"], 4, pulled), server["dir"] / "audio",
    )

    assert path.read_bytes() == b"".join(server["segments"])
    assert server["requests"] == [0, 1, 2, 3]
    # The list came from our own bounded HEAD request; yt-dlp's generator never ran.
    assert len(server["heads"]) == 1
    assert pulled == []


def test_a_live_vod_fragment_list_is_also_sliceable_for_a_section(live_vod_server):
    fmt = _live_vod_format(live_vod_server["base"], 4)
    listed = mod.resolve_fragments(fmt, options=_options())
    assert [fragment["url"].rsplit("sq=", 1)[1] for fragment in listed] == ["0", "1", "2", "3"]


def test_a_fragment_list_over_the_size_cap_fails_clearly_without_reading_it(live_vod_server, monkeypatch):
    server = live_vod_server
    server["state"]["seqnum"] = 10_001
    monkeypatch.setattr(mod, "FRAGMENT_LIST_MAX_ITEMS", 3)
    pulled: list[int] = []

    with pytest.raises(mod.FragmentListUnavailable, match="more than 3 fragments"):
        mod.native_download_format(
            _options(), URL, VIDEO_ID, _live_vod_format(server["base"], 10_000, pulled), server["dir"] / "audio",
        )

    assert pulled == []
    assert server["requests"] == []
    # A section download can't slice it either, and falls back as before.
    assert mod.select_window(_live_vod_format(server["base"], 10_000), 0.0, 10.0, _options()) is None


def test_a_stalled_fragment_list_request_is_cut_off_at_the_time_cap(live_vod_server, monkeypatch):
    import time

    server = live_vod_server
    server["state"]["head_delay"] = 5.0
    monkeypatch.setattr(mod, "FRAGMENT_LIST_MAX_SECONDS", 0.5)

    started = time.monotonic()
    with pytest.raises(mod.FragmentListUnavailable, match="took longer"):
        mod.native_download_format(
            _options(), URL, VIDEO_ID, _live_vod_format(server["base"], 4), server["dir"] / "audio",
        )
    # The request itself carried the remaining time as its timeout.
    assert time.monotonic() - started < 2.0
    assert server["requests"] == []


def test_the_attempt_deadline_tightens_the_time_cap(live_vod_server):
    import time

    server = live_vod_server
    server["state"]["head_delay"] = 5.0

    started = time.monotonic()
    with pytest.raises(mod.FragmentListUnavailable):
        mod.native_download_format(
            _options(_youtube_deadline=time.monotonic() + 0.5), URL, VIDEO_ID,
            _live_vod_format(server["base"], 4), server["dir"] / "audio",
        )
    assert time.monotonic() - started < 2.0


def test_a_deadline_that_already_passed_reads_nothing(live_vod_server):
    import time

    server = live_vod_server
    pulled: list[int] = []

    with pytest.raises(mod.FragmentListUnavailable, match="No time was left"):
        mod.native_download_format(
            _options(_youtube_deadline=time.monotonic() - 1), URL, VIDEO_ID,
            _live_vod_format(server["base"], 4, pulled), server["dir"] / "audio",
        )
    assert server["heads"] == [] and server["requests"] == [] and pulled == []


def test_any_other_lazy_list_stops_at_the_deadline_and_is_not_read_afterwards(monkeypatch):
    import time

    monkeypatch.setattr(mod, "FRAGMENT_LIST_MAX_SECONDS", 0.5)
    pulled: list[int] = []

    def slow(_ctx):
        for index in range(1_000):
            pulled.append(index)
            time.sleep(0.1)
            yield {"path": f"seg{index}", "duration": 5.0}

    fmt = {"format_id": "140", "protocol": "http_dash_segments_generator", "fragments": slow}
    started = time.monotonic()
    with pytest.raises(mod.FragmentListUnavailable, match="took longer"):
        mod.resolve_fragments(fmt)
    assert time.monotonic() - started < 1.5
    # Read in the caller's thread: nothing keeps reading once it has given up.
    read = len(pulled)
    time.sleep(0.4)
    assert len(pulled) == read


def test_a_stream_that_is_still_live_is_not_expanded():
    calls = []
    fmt = {"format_id": "140", "protocol": "http_dash_segments_generator", "is_live": True,
           "fragments": lambda ctx: calls.append(ctx) or iter(())}
    with pytest.raises(mod.FragmentListUnavailable, match="still live"):
        mod.resolve_fragments(fmt)
    assert calls == []


def test_a_server_that_keeps_trickling_bytes_is_cut_off_at_the_deadline(live_vod_server, monkeypatch):
    import time

    server = live_vod_server
    state = server["state"]
    state["drip"] = True
    # Room to start the request process on a busy machine (well under a
    # second normally), and still far shorter than the ~15 s the server drips.
    cap = 4.0
    monkeypatch.setattr(mod, "FRAGMENT_LIST_MAX_SECONDS", cap)

    started = time.monotonic()
    with pytest.raises(mod.FragmentListUnavailable, match="took longer"):
        mod.native_download_format(
            _options(), URL, VIDEO_ID, _live_vod_format(server["base"], 4), server["dir"] / "audio",
        )
    returned = time.monotonic()

    # The request really started before the deadline, and data was flowing.
    assert state["drip_started"] is not None
    assert state["drip_started"] < started + cap
    assert state["drip_sent"] > 0
    # An absolute deadline: the call ended at the cap, although the server was
    # still sending bytes and had ~11 s of them left.
    assert returned - started < cap + 1.0
    # The connection was closed, not left trickling: the server notices the
    # close well before its own bytes would have run out.
    wait_until = returned + 2.0
    while state["drip_ended"] is None and time.monotonic() < wait_until:
        time.sleep(0.05)
    assert state["drip_ended"] is not None
    assert state["drip_ended"] - returned < 2.0
    assert state["drip_ended"] - state["drip_started"] < 14.0
    assert server["requests"] == []


def test_the_request_process_keeps_the_proxy_and_drops_what_it_cannot_take():
    from src.youtube_head_probe import _child_params

    params = _child_params({
        "proxy": "http://proxy.invalid:8080", "http_headers": {"User-Agent": "x"},
        "logger": Quiet(), "_youtube_deadline": 1.0, "match_filter": lambda *_: None,
    }, 3.0)
    assert params["proxy"] == "http://proxy.invalid:8080"
    assert params["http_headers"] == {"User-Agent": "x"}
    assert "logger" not in params and "_youtube_deadline" not in params and "match_filter" not in params
    assert params["socket_timeout"] == 3.0


def test_an_http_error_from_the_request_process_is_a_download_error(live_vod_server):
    server = live_vod_server
    server["state"]["head_status"] = 403
    with pytest.raises(mod.YouTubeDownloadError, match="HTTP 403"):
        mod.native_download_format(
            _options(), URL, VIDEO_ID, _live_vod_format(server["base"], 4), server["dir"] / "audio",
        )
    assert server["requests"] == []

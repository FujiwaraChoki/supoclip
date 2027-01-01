"""Transient download failures recover with fresh URLs and bounded resources."""

import copy
import logging
import ssl

import pytest
from yt_dlp.networking.exceptions import CertificateVerifyError, SSLError

from src import youtube_proxy as proxy
from src.config import Config, set_config_override
from tests.unit.test_youtube_audio_fallback import FORMATS, PROXY, URL, VIDEO_ID


@pytest.fixture
def downloads(tmp_path, monkeypatch):
    config = Config()
    config.youtube_proxy_url = PROXY
    config.youtube_proxy_country = ""
    config.youtube_pot_provider_url = ""
    config.youtube_proxy_timeout_seconds = 300
    config.youtube_download_max_bytes = 1000
    set_config_override(config)
    state = {"metadata": [], "media": [], "failures": 1, "clock": 100.0,
             "error": RuntimeError("Tunnel connection failed: 502 NO_HOST_CONNECTION"),
             "bytes": 5}
    monkeypatch.setattr(proxy.time, "monotonic", lambda: state["clock"])

    def metadata(_url, options):
        state["metadata"].append(dict(options))
        return {"duration": 20, "formats": copy.deepcopy(FORMATS)}

    def download(options, _url, _id, fmt, stem, fragments=None):
        state["media"].append(dict(options))
        target = stem.with_suffix(".mp4")
        target.parent.mkdir(parents=True, exist_ok=True)
        # New attempts must not reuse fragments from a different proxy session.
        assert not target.exists()
        target.write_bytes(b"x" * state["bytes"])
        options["progress_hooks"][0]({
            "status": "downloading", "filename": str(target), "downloaded_bytes": state["bytes"],
        })
        if state["failures"]:
            state["failures"] -= 1
            if isinstance(state["error"], proxy.DownloadDeadlineExceeded):
                state["clock"] = options["_youtube_deadline"] + 0.1
            raise state["error"]
        return target

    monkeypatch.setattr(proxy, "extract_video_info", metadata)
    monkeypatch.setattr(proxy, "native_download_format", download)
    monkeypatch.setattr(proxy, "_mux_local_window", lambda _v, _a, dest, **kw: dest.write_bytes(b"mux"))

    def run(kind, budget=None):
        if kind == "audio":
            return proxy.download_audio(URL, VIDEO_ID, tmp_path / "audio", task_id="task12345678", budget=budget)
        return proxy.download_section_file(URL, VIDEO_ID, 0, 10, tmp_path / "section.mp4",
                                           task_id="task12345678", budget=budget)[0]

    yield state, run
    set_config_override(None)


@pytest.mark.parametrize("kind", ["audio", "section"])
def test_transport_failure_reextracts_on_new_session_and_keeps_byte_budget(downloads, kind, caplog):
    state, run = downloads
    caplog.set_level(logging.INFO)
    budget = proxy.ByteBudget(1000)
    assert run(kind, budget).exists()
    first, retry = state["metadata"]
    assert first["proxy"] != retry["proxy"]
    assert all(item["proxy"] == retry["proxy"] for item in state["media"][1:])
    assert retry["_youtube_deadline"] == 160
    assert budget.total == (15 if kind == "section" else 10)
    assert "youtube_proxy_retry attempt=2" in caplog.text
    assert "super-secret-password" not in caplog.text


@pytest.mark.parametrize("kind", ["audio", "section"])
def test_timeout_gets_only_sixty_extra_seconds(downloads, kind):
    state, run = downloads
    state["error"] = proxy.DownloadDeadlineExceeded("Residential proxy download attempt timed out")
    run(kind)
    first, retry = state["metadata"]
    assert first["_youtube_deadline"] == 400
    assert retry["_youtube_deadline"] == 460  # shared deadline, not another 300 seconds


@pytest.mark.parametrize("kind", ["audio", "section"])
def test_retry_exhaustion_returns_control_to_existing_fallback(downloads, kind, tmp_path):
    state, run = downloads
    state["failures"] = 10
    with pytest.raises(RuntimeError, match="502 NO_HOST_CONNECTION"):
        run(kind)
    assert len(state["metadata"]) == 2
    assert not list(tmp_path.rglob("*.mp4"))


def test_section_retry_with_new_bytes_can_finish_after_sixty_seconds(downloads, monkeypatch):
    state, run = downloads
    download = proxy.native_download_format

    def slow_retry(options, url, video_id, fmt, stem, fragments=None):
        if not state["failures"] and stem.name == "video":
            # Each new fragment arrives within the idle limit. Check using the
            # copied options that yt-dlp's socket client actually receives.
            socket_options = dict(options)
            for received in (1, 2, 3):
                state["clock"] += 45
                assert proxy._check_deadline(socket_options) > 0
                options["progress_hooks"][0]({
                    "status": "downloading", "filename": str(stem.with_suffix(".mp4")),
                    "downloaded_bytes": received,
                })
        return download(options, url, video_id, fmt, stem, fragments)

    monkeypatch.setattr(proxy, "native_download_format", slow_retry)
    budget = proxy.ByteBudget(100)
    assert run("section", budget).exists()
    assert state["clock"] == 235
    assert len(state["metadata"]) == 2
    assert budget.snapshot() == 15


@pytest.mark.parametrize("stall", [False, True], ids=["hard-cap", "idle"])
def test_section_byte_progress_cannot_extend_past_limits(downloads, monkeypatch, stall):
    state, run = downloads
    failed_at = []

    def slow_download(options, url, video_id, fmt, stem, fragments=None):
        hook = options["progress_hooks"][0]
        hook({"status": "downloading", "filename": str(stem),
              "downloaded_bytes": 0, "total_bytes": 1_000_000})
        for i in range(1, 20):
            state["clock"] += 30
            try:
                hook({"status": "downloading", "filename": str(stem),
                      "downloaded_bytes": 1 if stall else i})
            except proxy.DownloadDeadlineExceeded:
                failed_at.append(state["clock"])
                raise
        pytest.fail("section download must stop")

    monkeypatch.setattr(proxy, "native_download_format", slow_download)
    with pytest.raises(proxy.DownloadDeadlineExceeded):
        run("section")
    # A duplicate count never buys more time. The idle case rotates the
    # connection once; the hard cap exhausts the original provider allowance.
    assert failed_at == ([190, 280] if stall else [460])


@pytest.mark.parametrize("kind", ["audio", "section"])
def test_failed_bytes_cannot_get_a_new_allowance_on_retry(downloads, kind):
    state, run = downloads
    with pytest.raises(proxy.DownloadBudgetExceeded):
        run(kind, proxy.ByteBudget(8))
    assert len(state["metadata"]) == 2


@pytest.mark.parametrize("error", [
    proxy.DownloadBudgetExceeded("over cap"),
    proxy.PartialDownloadUnavailable("Selected formats have no timed fragments"),
    RuntimeError("Tunnel connection failed: 407 TRAFFIC_EXHAUSTED"),
    RuntimeError("HTTP Error 407: Proxy Authentication Required"),
    RuntimeError("Video is private"),
])
def test_nontransient_failures_do_not_retry(downloads, error):
    state, run = downloads
    state["error"] = error
    with pytest.raises(type(error)):
        run("audio")
    assert len(state["metadata"]) == 1


@pytest.mark.parametrize("message", [
    "ERROR: [youtube] abcdefghijk: Sign in to confirm you're not a bot.",
    "ERROR: [youtube] abcdefghijk: Sign in to confirm you\u2019re not a bot.",
])
def test_bot_check_rotates_session_once_and_updates_cached_route(downloads, message):
    state, run = downloads
    state["error"] = RuntimeError(message)
    budget = proxy.ByteBudget(1000)
    assert run("audio", budget).exists()
    first, retry = state["metadata"]
    assert first["proxy"] != retry["proxy"]
    # Subsequent section downloads reuse the new clean session rather than the flagged one.
    assert run("section", budget).exists()
    assert state["metadata"][-1]["proxy"] == retry["proxy"]


def test_bot_check_stops_after_one_session_rotation(downloads):
    state, run = downloads
    state["error"] = RuntimeError("Sign in to confirm you're not a bot")
    state["failures"] = 10
    budget = proxy.ByteBudget(1000)
    with pytest.raises(RuntimeError, match="not a bot"):
        run("audio", budget)
    assert len(state["metadata"]) == 2
    assert state["metadata"][0]["proxy"] != state["metadata"][1]["proxy"]
    # Even when no route was cached before the first bot-check, the rotated
    # session is cached so a subsequent operation does not reuse the flagged IP.
    cached = budget.proxy_route("task12345678", VIDEO_ID)
    assert cached is not None
    assert cached[1] != proxy.sticky_session_id("task12345678", VIDEO_ID)


def test_bot_check_does_not_retry_without_session_placeholder(downloads):
    state, run = downloads
    cfg = proxy.get_config()
    cfg.youtube_proxy_url = "http://user:pass@gw.example:823"
    state["error"] = RuntimeError("Sign in to confirm you're not a bot")
    with pytest.raises(RuntimeError, match="not a bot"):
        run("audio")
    assert len(state["metadata"]) == 1


def test_retry_has_no_socket_budget_after_overall_deadline(monkeypatch):
    now = [0]
    monkeypatch.setattr(proxy.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(proxy, "download_options", lambda *a, **kw: {})
    attempts = []

    def fail(options):
        attempts.append(options)
        now[0] = 1000
        raise TimeoutError("timed out")

    with pytest.raises(TimeoutError):
        proxy._with_proxy_retry(fail, task_id="task", video_id=VIDEO_ID,
                               budget=proxy.ByteBudget(100), cleanup=lambda: None)
    assert len(attempts) == 1


def _wrapped(wrapper, cause):
    try:
        raise cause
    except Exception as exc:
        try:
            raise wrapper(cause=exc) from exc
        except Exception as wrapped:
            return wrapped


_TLS_EOF = "[SSL: UNEXPECTED_EOF_WHILE_READING] EOF occurred in violation of protocol (_ssl.c:1006)"


@pytest.mark.parametrize("kind", ["audio", "section"])
@pytest.mark.parametrize("error", [
    lambda: _wrapped(SSLError, ssl.SSLEOFError(8, _TLS_EOF)),
    lambda: RuntimeError(f"ERROR: [youtube] abc: Unable to download webpage: {_TLS_EOF}"),
], ids=["ssl-chain", "text-only"])
def test_tls_eof_from_a_dropped_exit_retries_on_a_new_session(downloads, kind, error):
    state, run = downloads
    state["error"] = error()
    budget = proxy.ByteBudget(1000)
    assert run(kind, budget).exists()
    first, retry = state["metadata"]
    assert first["proxy"] != retry["proxy"]
    # The dropped attempt's bytes still count against the job.
    assert budget.total == (15 if kind == "section" else 10)


@pytest.mark.parametrize("error", [
    lambda: _wrapped(CertificateVerifyError, ssl.SSLCertVerificationError(
        1, "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: self-signed certificate (_ssl.c:1006)",
    )),
    lambda: RuntimeError(
        "Unable to download webpage: [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed (_ssl.c:1006)"
    ),
], ids=["ssl-chain", "text-only"])
def test_certificate_verification_failures_do_not_retry(downloads, error):
    state, run = downloads
    state["error"] = error()
    with pytest.raises(type(state["error"])):
        run("audio")
    assert len(state["metadata"]) == 1

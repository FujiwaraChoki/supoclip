"""One HEAD request that ends at a deadline, however the server behaves.

A socket timeout only covers inactivity: a server that keeps sending a byte
now and then holds a request open for as long as it likes. The request runs
in a short-lived child process instead, through yt-dlp's own networking (so
the configured proxy, HTTP or SOCKS, still applies). The caller waits until
the deadline at most, then terminates the child, and the operating system
closes its connection. Nothing keeps running after the caller gives up.

The child is spawned, not forked, so it never inherits locks other threads
of the worker held. It imports only yt-dlp, so it starts in a fraction of a
second.
"""
from __future__ import annotations

import multiprocessing
import pickle
from typing import Any, Optional


class HeadProbeTimeout(Exception):
    """The request did not finish before the deadline."""


class HeadProbeFailed(Exception):
    """The request failed; ``status`` is the HTTP status when there was one."""

    def __init__(self, kind: str, message: str, status: Optional[int]):
        super().__init__(message)
        self.kind = kind
        self.status = status


def _probe(conn, url: str, headers: dict, params: dict, header: str) -> None:
    try:
        import yt_dlp
        from yt_dlp.networking import HEADRequest

        with yt_dlp.YoutubeDL(params) as ydl:
            response = ydl.urlopen(HEADRequest(url, headers=headers))
            try:
                value = response.headers.get(header)
            finally:
                response.close()
        conn.send(("ok", value))
    except BaseException as exc:  # noqa: BLE001 - reported to the parent
        conn.send(("error", type(exc).__name__, str(exc), getattr(exc, "status", None)))
    finally:
        conn.close()


def _child_params(options: dict, timeout: float) -> dict:
    """The yt-dlp params a fresh process can take: public keys with plain values."""
    params: dict[str, Any] = {}
    for key, value in options.items():
        if key.startswith("_") or key == "logger":
            continue
        try:
            pickle.dumps(value)
        except Exception:  # noqa: BLE001 - objects stay with the parent
            continue
        params[key] = value
    params.update(quiet=True, no_warnings=True, socket_timeout=max(0.1, timeout))
    return params


def head_header(url: str, headers: dict, options: dict, header: str, timeout: float) -> Optional[str]:
    """``header`` from a HEAD of ``url``, within ``timeout`` seconds in total.

    Raises ``HeadProbeTimeout`` at the deadline (the request is ended, not
    abandoned) and ``HeadProbeFailed`` when the request itself failed.
    """
    if timeout <= 0:
        raise HeadProbeTimeout("No time was left for the request")
    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(
        target=_probe,
        args=(sender, url, dict(headers or {}), _child_params(options, timeout), header),
        name="youtube-head-probe",
        daemon=True,
    )
    process.start()
    sender.close()
    try:
        if not receiver.poll(timeout):
            raise HeadProbeTimeout(f"The request took longer than {timeout:.1f} s")
        try:
            result = receiver.recv()
        except EOFError:
            raise HeadProbeFailed("ChildExited", "The request process exited without an answer", None) from None
    finally:
        if process.is_alive():
            process.terminate()
            process.join(1)
            if process.is_alive():
                process.kill()
        process.join(1)
        receiver.close()
    if result[0] == "ok":
        return result[1]
    _kind, name, message, status = result
    raise HeadProbeFailed(name, message, status)

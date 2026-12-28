"""Streaming-safe Brotli and GZip HTTP response compression middleware.

Compresses text and JSON responses according to the client's ``Accept-Encoding``
header while strictly bypassing Server-Sent Events (``text/event-stream``),
partial/range responses, and already-compressed binary media.
"""

from __future__ import annotations

import gzip
import zlib
from typing import Iterable, Optional

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

try:
    import brotli as _brotli
except ImportError:  # pragma: no cover - brotli is installed, gzip is fallback
    _brotli = None

_COMPRESSIBLE_EXACT_TYPES = frozenset(
    {
        "application/json",
        "application/javascript",
        "application/ecmascript",
        "application/xml",
        "application/xhtml+xml",
        "application/manifest+json",
        "application/ld+json",
        "application/problem+json",
        "image/svg+xml",
    }
)
_NO_BODY_STATUSES = frozenset({204, 205, 206, 304})


def _is_compressible_content_type(content_type: str) -> bool:
    """Return True if *content_type* benefits from lossless HTTP compression."""
    if not content_type:
        return False
    mime = content_type.split(";", 1)[0].strip().lower()
    if not mime or mime == "text/event-stream":
        return False
    if mime.startswith("text/"):
        return True
    if mime in _COMPRESSIBLE_EXACT_TYPES:
        return True
    return mime.endswith("+json") or mime.endswith("+xml")


def select_encoding(accept_encoding: str, *, brotli_available: bool = _brotli is not None) -> Optional[str]:
    """Select the best supported encoding (``br`` or ``gzip``) per RFC 9110."""
    if not accept_encoding:
        return None

    supported = ("br", "gzip") if brotli_available else ("gzip",)
    weights: dict[str, float] = {}
    wildcard_q: Optional[float] = None

    for raw_item in accept_encoding.split(","):
        item = raw_item.strip()
        if not item:
            continue
        parts = [p.strip() for p in item.split(";")]
        coding = parts[0].lower()
        q = 1.0
        for param in parts[1:]:
            if param.lower().startswith("q="):
                try:
                    q = float(param[2:].strip())
                except ValueError:
                    q = 0.0
                break
        if coding == "*":
            wildcard_q = q
        elif coding in supported or coding == "x-gzip":
            canonical = "gzip" if coding == "x-gzip" else coding
            weights[canonical] = max(weights.get(canonical, 0.0), q)

    best_encoding: Optional[str] = None
    best_q = 0.0
    for coding in supported:
        q = weights.get(coding, wildcard_q if wildcard_q is not None else 0.0)
        if q > best_q:
            best_q = q
            best_encoding = coding
    return best_encoding


def _append_vary_accept_encoding(headers: MutableHeaders) -> None:
    existing = headers.get("vary")
    if not existing:
        headers["vary"] = "Accept-Encoding"
        return
    tokens = [token.strip().lower() for token in existing.split(",") if token.strip()]
    if "*" in tokens or "accept-encoding" in tokens:
        return
    headers["vary"] = f"{existing}, Accept-Encoding"


def _weaken_etag(headers: MutableHeaders) -> None:
    """Convert a strong ETag to a weak ETag when applying content coding (RFC 9110)."""
    etag = headers.get("etag")
    if etag and not etag.startswith("W/"):
        headers["etag"] = f"W/{etag}"


class CompressionMiddleware:
    """Pure ASGI compression middleware supporting Brotli (br) and GZip.

    Never buffers ``text/event-stream`` or binary/range responses.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        minimum_size: int = 512,
        gzip_level: int = 5,
        brotli_quality: int = 4,
    ) -> None:
        self.app = app
        self.minimum_size = minimum_size
        self.gzip_level = gzip_level
        self.brotli_quality = brotli_quality

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("method") == "HEAD":
            await self.app(scope, receive, send)
            return

        req_headers = Headers(scope=scope)
        encoding = select_encoding(req_headers.get("accept-encoding", ""))
        if encoding is None:
            await self.app(scope, receive, send)
            return

        responder = _CompressionResponder(
            send=send,
            encoding=encoding,
            minimum_size=self.minimum_size,
            gzip_level=self.gzip_level,
            brotli_quality=self.brotli_quality,
        )
        await self.app(scope, receive, responder.send)


class _CompressionResponder:
    def __init__(
        self,
        *,
        send: Send,
        encoding: str,
        minimum_size: int,
        gzip_level: int,
        brotli_quality: int,
    ) -> None:
        self._send = send
        self._encoding = encoding
        self._minimum_size = minimum_size
        self._gzip_level = gzip_level
        self._brotli_quality = brotli_quality

        self._initial_message: Optional[Message] = None
        self._passthrough = False
        self._started = False
        self._compressor = None

    def _should_compress_start(self, message: Message) -> bool:
        status = int(message.get("status", 200))
        if status < 200 or status in _NO_BODY_STATUSES:
            return False
        headers = Headers(raw=message.get("headers", []))
        if "content-encoding" in headers or "content-range" in headers:
            return False
        return _is_compressible_content_type(headers.get("content-type", ""))

    def _compress_oneshot(self, body: bytes) -> bytes:
        if self._encoding == "br" and _brotli is not None:
            return _brotli.compress(
                body,
                mode=_brotli.MODE_TEXT,
                quality=self._brotli_quality,
            )
        return gzip.compress(body, compresslevel=self._gzip_level)

    def _start_stream_compressor(self):
        if self._encoding == "br" and _brotli is not None:
            return _brotli.Compressor(
                mode=_brotli.MODE_TEXT,
                quality=self._brotli_quality,
            )
        return zlib.compressobj(
            self._gzip_level,
            zlib.DEFLATED,
            16 + zlib.MAX_WBITS,
        )

    def _stream_compress_chunk(self, chunk: bytes, *, final: bool) -> bytes:
        assert self._compressor is not None
        if self._encoding == "br" and _brotli is not None:
            out = self._compressor.process(chunk) if chunk else b""
            if final:
                out += self._compressor.finish()
            return out
        out = self._compressor.compress(chunk) if chunk else b""
        if final:
            out += self._compressor.flush()
        return out

    async def send(self, message: Message) -> None:
        msg_type = message["type"]

        if msg_type == "http.response.start":
            if not self._should_compress_start(message):
                self._passthrough = True
                await self._send(message)
                return
            self._initial_message = message
            return

        if msg_type != "http.response.body":
            await self._send(message)
            return

        if self._passthrough:
            await self._send(message)
            return

        body = message.get("body", b"")
        more_body = bool(message.get("more_body", False))

        if not self._started:
            assert self._initial_message is not None
            headers = MutableHeaders(raw=list(self._initial_message.get("headers", [])))
            _append_vary_accept_encoding(headers)

            if not more_body:
                # Single-chunk response (standard JSONResponse / Response).
                if len(body) >= self._minimum_size:
                    compressed = self._compress_oneshot(body)
                    if len(compressed) < len(body):
                        headers["content-encoding"] = self._encoding
                        headers["content-length"] = str(len(compressed))
                        _weaken_etag(headers)
                        body = compressed
                self._initial_message["headers"] = headers.raw
                self._started = True
                await self._send(self._initial_message)
                await self._send({"type": "http.response.body", "body": body, "more_body": False})
                return

            # Multi-chunk streaming compressible response: stream-compress incrementally.
            self._compressor = self._start_stream_compressor()
            headers["content-encoding"] = self._encoding
            if "content-length" in headers:
                del headers["content-length"]
            _weaken_etag(headers)
            self._initial_message["headers"] = headers.raw
            self._started = True
            await self._send(self._initial_message)
            compressed = self._stream_compress_chunk(body, final=False)
            await self._send({"type": "http.response.body", "body": compressed, "more_body": True})
            return

        # Subsequent streaming chunks.
        compressed = self._stream_compress_chunk(body, final=not more_body)
        await self._send({"type": "http.response.body", "body": compressed, "more_body": more_body})

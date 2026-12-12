"""HTTP conditional-request helpers (ETag / If-None-Match -> 304 Not Modified)."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Mapping, Optional

from fastapi import Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import Response


def compute_etag(payload: bytes, *, weak: bool = True) -> str:
    """Return a deterministic HTTP entity tag for *payload*."""
    digest = hashlib.blake2b(payload, digest_size=16).hexdigest()
    return f'W/"{digest}"' if weak else f'"{digest}"'


def _strip_weak_prefix(tag: str) -> str:
    tag = tag.strip()
    if tag.startswith("W/") or tag.startswith("w/"):
        return tag[2:].strip()
    return tag


def etag_matches(if_none_match: Optional[str], etag: str) -> bool:
    """RFC 9110 weak comparison for ``If-None-Match`` against *etag*."""
    if not if_none_match or not etag:
        return False
    target = _strip_weak_prefix(etag)
    for candidate in if_none_match.split(","):
        token = candidate.strip()
        if not token:
            continue
        if token == "*":
            return True
        if _strip_weak_prefix(token) == target:
            return True
    return False


def encode_compact_json(content: Any) -> bytes:
    """Encode *content* to compact UTF-8 JSON bytes (no wasted whitespace)."""
    encoded = jsonable_encoder(content)
    return json.dumps(encoded, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _request_header(request: Optional[Request], name: str) -> Optional[str]:
    if request is None:
        return None
    headers = getattr(request, "headers", None)
    getter = getattr(headers, "get", None)
    if getter is None:
        return None
    return getter(name)


def json_response_with_etag(
    request: Optional[Request],
    content: Any,
    *,
    cache_control: str = "private, no-cache",
    status_code: int = 200,
    extra_headers: Optional[Mapping[str, str]] = None,
    weak: bool = True,
) -> Response:
    """Serialize *content* as compact JSON with ETag and 304 Not Modified support."""
    body = encode_compact_json(content)
    etag = compute_etag(body, weak=weak)
    headers: dict[str, str] = {
        "ETag": etag,
        "Cache-Control": cache_control,
    }
    if extra_headers:
        headers.update(extra_headers)

    if status_code == 200 and etag_matches(_request_header(request, "if-none-match"), etag):
        return Response(status_code=304, headers=headers)

    return Response(
        content=body,
        status_code=status_code,
        media_type="application/json",
        headers=headers,
    )

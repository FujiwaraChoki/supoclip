"""Conditional JSON response helper (compact JSON + ETag + 304 Not Modified)."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Mapping, Optional

from fastapi import Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import Response


def _strip_weak(tag: str) -> str:
    tag = tag.strip()
    if tag.startswith(("W/", "w/")):
        return tag[2:].strip()
    return tag


def matches_if_none_match(if_none_match: Optional[str], etag: str) -> bool:
    """RFC 9110 weak comparison for ``If-None-Match``."""
    if not if_none_match or not etag:
        return False
    target = _strip_weak(etag)
    for token in if_none_match.split(","):
        cleaned = token.strip()
        if not cleaned:
            continue
        if cleaned == "*" or _strip_weak(cleaned) == target:
            return True
    return False


def conditional_json_response(
    request: Optional[Request],
    content: Any,
    *,
    cache_control: str = "private, no-cache",
    status_code: int = 200,
    extra_headers: Optional[Mapping[str, str]] = None,
) -> Response:
    """Return compact JSON with a deterministic weak ETag, or 304 when unchanged."""
    body = json.dumps(
        jsonable_encoder(content),
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    etag = f'W/"{hashlib.blake2b(body, digest_size=16).hexdigest()}"'
    headers: dict[str, str] = {
        "ETag": etag,
        "Cache-Control": cache_control,
    }
    if extra_headers:
        headers.update(extra_headers)

    req_headers = getattr(request, "headers", None)
    if_none_match = req_headers.get("if-none-match") if req_headers is not None else None
    if status_code == 200 and matches_if_none_match(if_none_match, etag):
        return Response(status_code=304, headers=headers)

    return Response(
        content=body,
        status_code=status_code,
        media_type="application/json",
        headers=headers,
    )

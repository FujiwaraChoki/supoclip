"""
Thin async HTTP client for the SupoClip backend API.

Authentication is resolved from :class:`~supoclip_mcp.config.Settings` and
supports three modes, tried in priority order:

1. ``api_key``         -> ``Authorization: Bearer <key>`` (recommended; the
   default for the hosted service).
2. ``signed_headers``  -> the frontend's HMAC scheme, when a user id and the
   backend auth secret are both provided (useful for self-hosting).
3. ``unsigned_user_id`` -> a bare ``x-supoclip-user-id`` header, for a
   self-hosted backend running with ``ALLOW_UNSIGNED_BACKEND_AUTH=true``.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import urljoin, urlsplit

import httpx

from . import __version__
from .config import DEFAULT_APP_URL, Settings

# Lets the backend tell MCP traffic apart from other API-key clients in its
# product analytics.
USER_AGENT = f"supoclip-mcp/{__version__}"


class SupoClipError(Exception):
    """A friendly, already-formatted error suitable for returning to the model."""

    # Set when the API answered: its HTTP status and the machine-readable code of a structured error.
    status: Optional[int] = None
    code: Optional[str] = None


class AuthNotConfiguredError(SupoClipError):
    """Raised when an authenticated operation is attempted without credentials."""


def _signed_headers(user_id: str, secret: str) -> Dict[str, str]:
    timestamp = str(int(time.time()))
    payload = f"{user_id}:{timestamp}".encode("utf-8")
    signature = hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
    return {
        "x-supoclip-user-id": user_id,
        "x-supoclip-ts": timestamp,
        "x-supoclip-signature": signature,
    }


class SupoClipClient:
    """Async client wrapping the SupoClip REST API."""

    def __init__(self, settings: Settings):
        self.settings = settings

    # -- auth ---------------------------------------------------------------
    def _auth_headers(self) -> Dict[str, str]:
        mode = self.settings.auth_mode
        if mode == "api_key":
            return {"Authorization": f"Bearer {self.settings.api_key}"}
        if mode == "signed_headers":
            return _signed_headers(self.settings.user_id, self.settings.auth_secret)  # type: ignore[arg-type]
        if mode == "unsigned_user_id":
            return {"x-supoclip-user-id": self.settings.user_id}  # type: ignore[dict-item]
        return {}

    def _require_auth(self) -> None:
        if not self.settings.is_authenticated:
            raise AuthNotConfiguredError(
                "No credentials configured. Set SUPOCLIP_API_KEY to a key created "
                "in your SupoClip account (Settings -> API Keys). For a self-hosted "
                "backend you may instead set SUPOCLIP_USER_ID (+ SUPOCLIP_AUTH_SECRET "
                "if signing is enforced)."
            )

    # -- requests -----------------------------------------------------------
    async def request(
        self,
        method: str,
        path: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        json_body: Optional[Dict[str, Any]] = None,
        authenticated: bool = True,
        timeout: Optional[float] = None,
    ) -> Any:
        """Make a JSON request and return the decoded body. ``timeout`` raises the configured one for slow routes."""
        timeout = max(timeout or 0, self.settings.timeout)
        if authenticated:
            self._require_auth()

        headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
        if authenticated:
            headers.update(self._auth_headers())

        url = f"{self.settings.api_url}{path}"
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await client.request(
                    method, url, params=params, json=json_body, headers=headers
                )
        except httpx.TimeoutException as exc:
            raise SupoClipError(
                f"Request to {path} timed out after {timeout:g}s."
            ) from exc
        except httpx.HTTPError as exc:
            raise SupoClipError(f"Could not reach SupoClip at {url}: {exc}") from exc

        return self._parse(response, path)

    async def link(self, path: str) -> Optional[str]:
        """The signed storage address a file route redirects to, or None when the API sends the file itself."""
        self._require_auth()
        try:
            async with httpx.AsyncClient(timeout=self.settings.timeout) as client:
                async with client.stream(
                    "GET", f"{self.settings.api_url}{path}", headers={**self._auth_headers(), "User-Agent": USER_AGENT}
                ) as response:
                    if response.is_redirect:
                        location = response.headers.get("location") or ""
                        return location if urlsplit(location).scheme == "https" else None
                    if response.status_code >= 400:
                        await response.aread()
                        self._parse(response, path)
                    return None
        except httpx.HTTPError as exc:
            raise SupoClipError(f"Could not get a link for {path} ({type(exc).__name__}).") from exc

    async def read_file(self, path: str, max_bytes: int) -> bytes:
        """A small file, such as a picture, following a redirect to storage without the credentials."""
        self._require_auth()
        headers = {**self._auth_headers(), "User-Agent": USER_AGENT}
        address = await self.link(path)
        try:
            async with httpx.AsyncClient(timeout=self.settings.timeout) as client:
                response = await client.get(address or f"{self.settings.api_url}{path}", headers={} if address else headers)
        except httpx.HTTPError as exc:
            raise SupoClipError(f"Could not read {path} ({type(exc).__name__}).") from exc
        if response.status_code != 200:
            raise SupoClipError(f"Could not read {path} ({response.status_code}).")
        if len(response.content) > max_bytes:
            raise SupoClipError(f"{path} is too large to show.")
        return response.content

    async def upload(self, path: str, field: str, file: Path) -> Any:
        """Send a file from this computer as multipart form data."""
        self._require_auth()
        headers = {**self._auth_headers(), "Accept": "application/json", "User-Agent": USER_AGENT}
        try:
            with file.open("rb") as handle:
                async with httpx.AsyncClient(timeout=httpx.Timeout(self.settings.timeout, write=None, read=600)) as client:
                    response = await client.post(
                        f"{self.settings.api_url}{path}", headers=headers, files={field: (file.name, handle)}
                    )
        except OSError as exc:
            raise SupoClipError(f"Could not read {file.name}: {exc.strerror}") from exc
        except httpx.HTTPError as exc:
            raise SupoClipError(f"Uploading {file.name} failed ({type(exc).__name__}).") from exc
        return self._parse(response, path)

    async def download(
        self,
        path: str,
        destination_dir: str,
        filename: str,
        *,
        params: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Stream a binary file (a clip) to ``destination_dir`` and return its path."""
        self._require_auth()
        headers = {**self._auth_headers(), "User-Agent": USER_AGENT}
        url = f"{self.settings.api_url}{path}"

        dest_dir = Path(destination_dir).expanduser()
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_path = dest_dir / filename

        bytes_written = 0
        temporary = dest_path.with_name(f".{dest_path.name}.{uuid.uuid4().hex}.part")
        backend_origin = urlsplit(self.settings.api_url)[:2]
        try:
            async with httpx.AsyncClient(timeout=None) as client:
                download_url = url
                for _ in range(6):
                    async with client.stream("GET", download_url, params=params, headers=headers) as response:
                        if response.is_redirect:
                            location = response.headers.get("location")
                            if not location:
                                raise SupoClipError("Download redirect has no destination.")
                            download_url = urljoin(download_url, location)
                            target = urlsplit(download_url)
                            same_backend = target[:2] == backend_origin
                            if target.scheme not in {"http", "https"} or (not same_backend and target.scheme != "https"):
                                raise SupoClipError("Download redirect must use HTTPS for external storage.")
                            # HTTP clients do not automatically strip custom HMAC
                            # headers on a cross-origin redirect. Send no backend
                            # credentials to storage; the URL carries its own grant.
                            headers = {**self._auth_headers(), "User-Agent": USER_AGENT} if same_backend else {}
                            params = None
                            continue
                        if response.status_code not in {200, 206}:
                            if urlsplit(download_url)[:2] != backend_origin:
                                raise SupoClipError(f"Storage download failed ({response.status_code}). Please retry.")
                            body = (await response.aread()).decode("utf-8", "replace")
                            raise SupoClipError(
                                _error_message(response.status_code, body, path, self.settings.app_url)
                            )
                        with temporary.open("wb") as handle:
                            async for chunk in response.aiter_bytes(chunk_size=1 << 16):
                                handle.write(chunk)
                                bytes_written += len(chunk)
                        temporary.replace(dest_path)
                        break
                else:
                    raise SupoClipError("Download redirected too many times.")
        except httpx.HTTPError as exc:
            # Exceptions may contain signed storage URLs. Keep them out of the
            # user-visible error while retaining the exception type for support.
            raise SupoClipError(f"Download from {path} failed ({type(exc).__name__}).") from exc
        finally:
            temporary.unlink(missing_ok=True)

        return {
            "path": str(dest_path.resolve()),
            "filename": filename,
            "bytes": bytes_written,
        }

    # -- helpers ------------------------------------------------------------
    def _parse(self, response: httpx.Response, path: str) -> Any:
        if response.status_code >= 400:
            error = SupoClipError(
                _error_message(response.status_code, response.text, path, self.settings.app_url)
            )
            error.status, error.code = response.status_code, _error_code(response.text)
            raise error
        if not response.content:
            return {}
        try:
            return response.json()
        except ValueError:
            return {"raw": response.text}


def _error_code(body: str) -> Optional[str]:
    try:
        detail = json.loads(body).get("detail")
    except (ValueError, AttributeError):
        return None
    code = detail.get("code") if isinstance(detail, dict) else None
    return code if isinstance(code, str) else None


def _plan_message(detail: dict, app_url: str) -> str:
    """Explain a 402 from the backend (``SUBSCRIPTION_REQUIRED``) in plain words."""
    upgrade_url = f"{app_url.rstrip('/')}/settings#plan"
    billing = detail.get("billing") if isinstance(detail.get("billing"), dict) else {}
    reason = str(detail.get("message") or billing.get("reason") or "").strip()
    no_plan = not billing.get("minute_limit") and billing.get("remaining_minutes") in (0, None) and (
        str(billing.get("plan") or "free").lower() == "free"
        or reason.startswith("Choose a paid plan")
    )
    if no_plan:
        return (
            "This SupoClip account has no paid plan, and making clips needs one "
            f"(Pro or Creator). Choose a plan at {upgrade_url}, then try again. "
            "Nothing was charged and no task was created."
        )
    parts = [reason or "This account has no video minutes left for this video."]
    if billing.get("minute_limit") is not None and billing.get("usage_minutes") is not None:
        parts.append(
            f"Used {billing['usage_minutes']} of {billing['minute_limit']} minutes this month."
        )
    if billing.get("period_end"):
        parts.append(f"Minutes reset at {billing['period_end']}.")
    parts.append(f"Upgrade or check your plan at {upgrade_url}. No minutes were used.")
    return " ".join(parts)


def _error_message(status: int, body: str, path: str, app_url: str = DEFAULT_APP_URL) -> str:
    """Turn a backend error response into an actionable message."""
    detail: Any = body
    try:
        parsed = json.loads(body)
        detail = parsed.get("detail", parsed) if isinstance(parsed, dict) else parsed
    except ValueError:
        pass

    code = detail.get("code") if isinstance(detail, dict) else None
    if status == 402 or code == "SUBSCRIPTION_REQUIRED":
        return _plan_message(detail if isinstance(detail, dict) else {"message": str(detail)}, app_url)

    if isinstance(detail, dict) and detail.get("message"):
        # Structured errors ({"code", "message", ...}): the message is written for people.
        detail = f"{detail['message']} ({code})" if code else detail["message"]

    if status == 401:
        return (
            "Authentication failed (401). Check your SupoClip API key is valid and not "
            f"revoked; create a new one at {app_url.rstrip('/')}/settings/api-keys. "
            f"Backend said: {detail}"
        )
    if status == 403:
        if isinstance(detail, str) and "paid plan" in detail.lower():
            return f"{detail}. Choose a plan at {app_url.rstrip('/')}/settings#plan."
        return f"Permission denied (403): {detail}"
    if status == 404:
        return f"Not found (404) for {path}: {detail}"
    if status == 429:
        # A daily limit says so itself; waiting a moment won't help there.
        said = detail.strip() if isinstance(detail, str) else ""
        plain = said and len(said) <= 300 and not said.startswith("<")
        return f"Rate limited (429). {said if plain else 'Wait a moment and try again.'}"
    return f"SupoClip API error ({status}) for {path}: {detail}"

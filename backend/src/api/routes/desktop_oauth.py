"""
The desktop app's own OAuth, the same on the hosted service and on every self-hosted server.

OAuth 2.1 for one built-in public client (``supoclip-desktop``: PKCE S256, no secret, no registration, returns
to a port on the same computer). It never gets an API key but an access token for an hour and a refresh token
that changes with every use (``services/desktop_session_service.py``). The consent page and pending requests are
shared with the MCP server's OAuth (``mcp_oauth.py``), but neither that server nor ``MCP_OAUTH_SECRET`` is needed.

* ``GET /oauth/desktop``: is this a SupoClip server the app can sign in to?
* ``GET /oauth/authorize``: sends the browser to the consent page.
* ``POST /oauth/token``: swaps a code, or a refresh token, for new tokens.
* ``POST /oauth/revoke``: signs this computer out.
* ``GET /oauth/sessions``, ``DELETE /oauth/sessions/{id}``: the signed-in computers, for the web app.
"""

from __future__ import annotations

import logging
from typing import Optional
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from ...auth_headers import ACCOUNT_SUSPENDED_MESSAGE, get_authenticated_user_id
from ...config import get_config
from ...database import get_db
from ...onboarding.preview_ip_limit import client_network
from ...services.desktop_session_service import DesktopSessionError, DesktopSessionService
from ...services.mcp_oauth_service import DESKTOP_CLIENT_ID, McpOAuthError, McpOAuthService
from .mcp_oauth import get_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/oauth", tags=["desktop-oauth"])

NO_STORE = {"Cache-Control": "no-store"}
DEVICES = {"Mac", "Windows", "Linux"}


async def _limit(bucket: str, request: Request, service: McpOAuthService) -> None:
    allowed, retry_after = await service.hit_rate_limit(bucket, client_network(request) or "unknown")
    if not allowed:
        raise HTTPException(
            status_code=429, detail="Too many sign-in attempts. Try again later.",
            headers={"Retry-After": str(max(retry_after, 1))},
        )


def _refused(error: str, message: str, status: int = 400) -> JSONResponse:
    return JSONResponse({"error": error, "error_description": message}, status_code=status, headers=NO_STORE)


@router.get("/desktop")
async def describe_server():
    config = get_config()
    return {"name": "SupoClip", "self_host": bool(config.self_host), "app_url": config.app_base_url.rstrip("/")}


@router.get("/authorize")
async def authorize(
    request: Request,
    response_type: str,
    client_id: str,
    code_challenge_method: str,
    redirect_uri: str = Query(max_length=2000),
    code_challenge: str = Query(min_length=43, max_length=128),
    state: Optional[str] = Query(default=None, max_length=2000),
    device: str = Query(default="", max_length=100),
    service: McpOAuthService = Depends(get_service),
):
    await _limit("desktop", request, service)
    # Nothing is sent to redirect_uri before it was checked, so mistakes are answered here.
    if client_id != DESKTOP_CLIENT_ID or response_type != "code" or code_challenge_method != "S256":
        raise HTTPException(status_code=400, detail="Unsupported sign-in request")
    try:
        request_id = await service.create_desktop_request(
            redirect_uri, code_challenge, state, device if device in DEVICES else "Computer"
        )
    except McpOAuthError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message) from None
    consent = f"{get_config().app_base_url.rstrip('/')}/oauth/consent"
    return RedirectResponse(f"{consent}?{urlencode({'request': request_id})}", status_code=302)


@router.post("/token")
async def token(
    request: Request,
    grant_type: str = Form(),
    client_id: str = Form(),
    code: str = Form(default="", max_length=200),
    redirect_uri: str = Form(default="", max_length=2000),
    code_verifier: str = Form(default="", max_length=128),
    refresh_token: str = Form(default="", max_length=200),
    service: McpOAuthService = Depends(get_service),
):
    await _limit("desktop_refresh" if grant_type == "refresh_token" else "desktop", request, service)
    if client_id != DESKTOP_CLIENT_ID:
        return _refused("invalid_client", "Unknown client.")
    try:
        if grant_type == "refresh_token":
            tokens = await DesktopSessionService(service.db).refresh(refresh_token)
        elif grant_type == "authorization_code":
            tokens = await service.exchange_desktop_code(code, redirect_uri, code_verifier)
        else:
            return _refused("unsupported_grant_type", "Use authorization_code or refresh_token.")
    except DesktopSessionError as exc:
        if exc.suspended:
            return _refused("access_denied", ACCOUNT_SUSPENDED_MESSAGE, 403)
        return _refused("invalid_grant", str(exc))
    except McpOAuthError as exc:
        return _refused(exc.code, exc.message, exc.status)
    return JSONResponse(tokens, headers=NO_STORE)


@router.post("/revoke")
async def revoke(token: str = Form(max_length=200), db: AsyncSession = Depends(get_db)):
    """RFC 7009: the answer is the same for a token nobody knows."""
    await DesktopSessionService(db).end_by_token(token)
    return JSONResponse({}, headers=NO_STORE)


# The web app's signed session headers only, so that a copied token can neither look around nor sign others out.
@router.get("/sessions")
async def list_sessions(request: Request, db: AsyncSession = Depends(get_db)):
    return {"sessions": await DesktopSessionService(db).list(get_authenticated_user_id(request, get_config()))}


@router.delete("/sessions/{session_id}")
async def end_session(session_id: str, request: Request, db: AsyncSession = Depends(get_db)):
    if not await DesktopSessionService(db).end(get_authenticated_user_id(request, get_config()), session_id):
        raise HTTPException(status_code=404, detail="This computer is already signed out")
    return {"message": "Signed out"}

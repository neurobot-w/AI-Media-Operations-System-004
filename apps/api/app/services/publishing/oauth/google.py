"""Google OAuth 2.0 + YouTube channel identity (official endpoints).

Docs verified 2026-12-10:
- https://developers.google.com/youtube/v3/docs/channels/list
- https://developers.google.com/identity/protocols/oauth2/web-server
"""

from __future__ import annotations

from typing import Any

import httpx

from app.core.config import Settings
from app.services.publishing.errors import OAuthError

AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
CHANNELS_URL = "https://www.googleapis.com/youtube/v3/channels"
UPLOAD_SCOPE = "https://www.googleapis.com/auth/youtube.upload"


def required_scopes() -> list[str]:
    # Narrowest scope that authorises videos.insert (YouTube Data API v3).
    return [UPLOAD_SCOPE]


def authorize_url(settings: Settings, *, state: str, redirect_uri: str) -> str:
    if not settings.youtube_oauth_enabled or not settings.youtube_client_id:
        raise OAuthError(
            "YouTube OAuth is not configured (youtube_client_id / youtube_oauth_enabled).",
            code="oauth_not_configured",
            status_code=503,
        )
    params = {
        "client_id": settings.youtube_client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(required_scopes()),
        "state": state,
        "access_type": "offline",
        "prompt": "consent",
    }
    from urllib.parse import urlencode

    return f"{AUTHORIZE_URL}?{urlencode(params)}"


async def exchange_code(
    settings: Settings, *, code: str, redirect_uri: str, http: httpx.AsyncClient
) -> dict[str, Any]:
    response = await http.post(
        TOKEN_URL,
        data={
            "code": code,
            "client_id": settings.youtube_client_id,
            "client_secret": settings.youtube_client_secret.get_secret_value(),
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
        },
        timeout=30.0,
    )
    if response.status_code >= 400:
        raise OAuthError(
            "YouTube authorization code exchange failed.",
            code="oauth_exchange_failed",
            status_code=502,
        )
    payload = response.json()
    if "access_token" not in payload:
        raise OAuthError(
            "YouTube token response missing access_token.",
            code="oauth_exchange_failed",
            status_code=502,
        )
    return _normalise(payload)


async def refresh(
    settings: Settings, *, refresh_token: str, http: httpx.AsyncClient
) -> dict[str, Any]:
    response = await http.post(
        TOKEN_URL,
        data={
            "refresh_token": refresh_token,
            "client_id": settings.youtube_client_id,
            "client_secret": settings.youtube_client_secret.get_secret_value(),
            "grant_type": "refresh_token",
        },
        timeout=30.0,
    )
    if response.status_code >= 400:
        raise OAuthError(
            "YouTube token refresh failed.",
            code="token_refresh_failed",
            status_code=502,
        )
    payload = _normalise(response.json())
    payload.setdefault("refresh_token", refresh_token)  # Google may omit it
    return payload


async def fetch_channel(
    settings: Settings, *, access_token: str, http: httpx.AsyncClient
) -> dict[str, Any]:
    response = await http.get(
        CHANNELS_URL,
        params={"part": "snippet", "mine": "true"},
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=30.0,
    )
    if response.status_code >= 400:
        raise OAuthError(
            "Unable to identify the authorised YouTube channel.",
            code="channel_lookup_failed",
            status_code=502,
        )
    items = response.json().get("items") or []
    if not items:
        raise OAuthError(
            "The YouTube account has no channel attached.",
            code="channel_missing",
            status_code=409,
        )
    snippet = items[0].get("snippet") or {}
    return {
        "platform_account_id": str(items[0].get("id") or ""),
        "display_name": str(snippet.get("title") or ""),
        "account_type": "youtube_channel",
        "thumbnail": str((snippet.get("thumbnails") or {}).get("default", {}).get("url") or ""),
    }


def _normalise(payload: dict[str, Any]) -> dict[str, Any]:
    expires_in = int(payload.get("expires_in") or 0)
    return {
        "access_token": str(payload.get("access_token") or ""),
        "refresh_token": str(payload.get("refresh_token") or ""),
        "expires_in": expires_in,
        "scope": str(payload.get("scope") or ""),
        "token_type": str(payload.get("token_type") or "Bearer"),
    }

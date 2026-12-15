"""TikTok Login Kit OAuth 2.0 — official endpoints.

Docs verified 2026-12-10:
- https://developers.tiktok.com/docs/en/login-kit-overview
- https://developers.tiktok.com/docs/en/content-posting-api-reference-direct-post
video.upload (inbox) and video.publish (direct post) are distinct scopes.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

import httpx

from app.core.config import Settings
from app.services.publishing.errors import OAuthError

AUTHORIZE_URL = "https://www.tiktok.com/v2/auth/authorize/"
TOKEN_URL = "https://open.tiktokapis.com/v2/oauth/token/"
USER_INFO_URL = "https://open.tiktokapis.com/v2/user/info/"


def required_scopes() -> list[str]:
    # Minimum for this product: identity + direct post + inbox upload workflows.
    return ["user.info.basic", "video.publish", "video.upload"]


def authorize_url(settings: Settings, *, state: str, redirect_uri: str) -> str:
    client_key = settings.tiktok_client_key.get_secret_value()
    if not settings.tiktok_oauth_enabled or not client_key:
        raise OAuthError(
            "TikTok OAuth is not configured (tiktok_client_key / tiktok_oauth_enabled).",
            code="oauth_not_configured",
            status_code=503,
        )
    params = {
        "client_key": client_key,
        "response_type": "code",
        "scope": ",".join(required_scopes()),
        "redirect_uri": redirect_uri,
        "state": state,
    }
    return f"{AUTHORIZE_URL}?{urlencode(params)}"


async def exchange_code(
    settings: Settings, *, code: str, redirect_uri: str, http: httpx.AsyncClient
) -> dict[str, Any]:
    client_key = settings.tiktok_client_key.get_secret_value()
    response = await http.post(
        TOKEN_URL,
        data={
            "client_key": client_key,
            "client_secret": settings.tiktok_client_secret.get_secret_value(),
            "code": code,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
        },
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        timeout=30.0,
    )
    if response.status_code >= 400:
        raise OAuthError(
            "TikTok authorization code exchange failed.",
            code="oauth_exchange_failed",
            status_code=502,
        )
    payload = response.json()
    data = payload.get("data") or payload
    if "access_token" not in data:
        raise OAuthError(
            str(payload.get("error", {}).get("description") or "TikTok token exchange failed."),
            code="oauth_exchange_failed",
            status_code=502,
        )
    return _normalise(data)


async def refresh(
    settings: Settings, *, refresh_token: str, http: httpx.AsyncClient
) -> dict[str, Any]:
    client_key = settings.tiktok_client_key.get_secret_value()
    response = await http.post(
        TOKEN_URL,
        data={
            "client_key": client_key,
            "client_secret": settings.tiktok_client_secret.get_secret_value(),
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        },
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        timeout=30.0,
    )
    if response.status_code >= 400:
        raise OAuthError(
            "TikTok token refresh failed.",
            code="token_refresh_failed",
            status_code=502,
        )
    payload = response.json()
    data = payload.get("data") or payload
    if "access_token" not in data:
        raise OAuthError(
            "TikTok refresh response missing access_token.",
            code="token_refresh_failed",
            status_code=502,
        )
    normalised = _normalise(data)
    normalised.setdefault("refresh_token", refresh_token)
    return normalised


async def fetch_profile(
    settings: Settings, *, access_token: str, http: httpx.AsyncClient
) -> dict[str, Any]:
    response = await http.post(
        USER_INFO_URL,
        json={"fields": ["open_id", "display_name", "avatar_url"]},
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=30.0,
    )
    if response.status_code >= 400:
        raise OAuthError(
            "Unable to identify the authorised TikTok account.",
            code="account_lookup_failed",
            status_code=502,
        )
    payload = response.json()
    data = payload.get("data") or {}
    user = data.get("user") or {}
    open_id = str(user.get("open_id") or data.get("open_id") or "")
    if not open_id:
        raise OAuthError(
            "TikTok user info response missing open_id.",
            code="account_lookup_failed",
            status_code=502,
        )
    return {
        "platform_account_id": open_id,
        "display_name": str(user.get("display_name") or ""),
        "account_type": "tiktok_creator",
        "thumbnail": str(user.get("avatar_url") or ""),
    }


def _normalise(data: dict[str, Any]) -> dict[str, Any]:
    return {
        "access_token": str(data.get("access_token") or ""),
        "refresh_token": str(data.get("refresh_token") or ""),
        "expires_in": int(data.get("expires_in") or 86_400),
        "refresh_expires_in": int(data.get("refresh_expires_in") or 31_536_000),
        "scope": str(data.get("scope") or ""),
        "token_type": str(data.get("token_type") or "Bearer"),
        "open_id": str(data.get("open_id") or ""),
    }

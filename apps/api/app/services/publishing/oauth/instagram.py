"""Business Login for Instagram (Instagram Login flow) — official endpoints.

Docs verified 2026-12-10:
- https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-instagram-login/business-login
Host graph.instagram.com / api.instagram.com with Instagram User tokens —
never mixed with the Facebook Login flow (graph.facebook.com, Page tokens).
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

import httpx

from app.core.config import Settings
from app.services.publishing.errors import OAuthError

AUTHORIZE_URL = "https://www.instagram.com/oauth/authorize"
TOKEN_URL = "https://api.instagram.com/oauth/access_token"
LONG_LIVED_URL = "https://graph.instagram.com/access_token"
REFRESH_URL = "https://graph.instagram.com/refresh_access_token"
ME_URL = "https://graph.instagram.com/me"


def required_scopes() -> list[str]:
    return ["instagram_business_basic", "instagram_business_content_publish"]


def authorize_url(settings: Settings, *, state: str, redirect_uri: str) -> str:
    if not settings.instagram_oauth_enabled or not settings.instagram_client_id:
        raise OAuthError(
            "Instagram OAuth is not configured (instagram_client_id / instagram_oauth_enabled).",
            code="oauth_not_configured",
            status_code=503,
        )
    params = {
        "client_id": settings.instagram_client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": ",".join(required_scopes()),
        "state": state,
    }
    return f"{AUTHORIZE_URL}?{urlencode(params)}"


async def exchange_code(
    settings: Settings, *, code: str, redirect_uri: str, http: httpx.AsyncClient
) -> dict[str, Any]:
    """Code → short-lived token, immediately exchanged for a long-lived one."""
    response = await http.post(
        TOKEN_URL,
        data={
            "client_id": settings.instagram_client_id,
            "client_secret": settings.instagram_client_secret.get_secret_value(),
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
            "code": code,
        },
        timeout=30.0,
    )
    if response.status_code >= 400:
        raise OAuthError(
            "Instagram authorization code exchange failed.",
            code="oauth_exchange_failed",
            status_code=502,
        )
    payload = response.json()
    if "access_token" not in payload:
        raise OAuthError(
            str(payload.get("error_message") or "Instagram token exchange failed."),
            code="oauth_exchange_failed",
            status_code=502,
        )
    short_token = str(payload["access_token"])
    user_id = str(payload.get("user_id") or "")
    long_token = await _to_long_lived(settings, short_token=short_token, http=http)
    token = long_token or {
        "access_token": short_token,
        "expires_in": int(payload.get("expires_in") or 3600),
    }
    token["platform_user_id"] = user_id
    return token


async def _to_long_lived(
    settings: Settings, *, short_token: str, http: httpx.AsyncClient
) -> dict[str, Any] | None:
    try:
        response = await http.get(
            LONG_LIVED_URL,
            params={
                "grant_type": "ig_exchange_token",
                "client_secret": settings.instagram_client_secret.get_secret_value(),
                "access_token": short_token,
            },
            timeout=30.0,
        )
        if response.status_code >= 400:
            return None
        data = response.json()
        if "access_token" not in data:
            return None
        return {
            "access_token": str(data["access_token"]),
            "expires_in": int(data.get("expires_in") or 5_184_000),
        }
    except httpx.HTTPError:
        return None


async def refresh(
    settings: Settings, *, access_token: str, http: httpx.AsyncClient
) -> dict[str, Any]:
    """Refresh a long-lived token for another 60 days (token must be >=24h old)."""
    response = await http.get(
        REFRESH_URL,
        params={"grant_type": "ig_refresh_token", "access_token": access_token},
        timeout=30.0,
    )
    if response.status_code >= 400:
        raise OAuthError(
            "Instagram token refresh failed.",
            code="token_refresh_failed",
            status_code=502,
        )
    data = response.json()
    if "access_token" not in data:
        raise OAuthError(
            "Instagram refresh response missing access_token.",
            code="token_refresh_failed",
            status_code=502,
        )
    return {
        "access_token": str(data["access_token"]),
        "expires_in": int(data.get("expires_in") or 5_184_000),
    }


async def fetch_profile(
    settings: Settings, *, access_token: str, http: httpx.AsyncClient
) -> dict[str, Any]:
    """Identify the professional account (personal accounts cannot publish)."""
    response = await http.get(
        ME_URL,
        params={"fields": "id,username,account_type", "access_token": access_token},
        timeout=30.0,
    )
    if response.status_code >= 400:
        raise OAuthError(
            "Unable to identify the authorised Instagram account.",
            code="account_lookup_failed",
            status_code=502,
        )
    data = response.json()
    account_type = str(data.get("account_type") or "").upper()
    if account_type not in {"BUSINESS", "CREATOR"}:
        raise OAuthError(
            "Publishing requires an Instagram professional account (Business or Creator); "
            f"the connected account reports type {account_type or 'unknown'}.",
            code="unsupported_account",
            status_code=409,
        )
    return {
        "platform_account_id": str(data.get("id") or ""),
        "display_name": str(data.get("username") or ""),
        "account_type": f"instagram_{account_type.lower()}",
        "thumbnail": "",
    }

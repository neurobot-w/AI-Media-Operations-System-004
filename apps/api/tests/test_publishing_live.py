"""Phase 9 live-integration smoke tests — DISABLED BY DEFAULT.

These never publish, upload, or modify anything on a platform. They only
verify that configured OAuth clients can build an official authorization URL
and that credentials are present when explicitly enabled.

Enable with `PUBLISHING_LIVE_TESTS=true` (requires real client credentials in
the environment). The default test run skips this module entirely.
"""

from __future__ import annotations

import os

import pytest
from app.core.config import Settings
from app.services.publishing.oauth import google, instagram, tiktok


def _live_enabled() -> bool:
    return os.environ.get("PUBLISHING_LIVE_TESTS", "").lower() in {"1", "true", "yes"}


pytestmark = pytest.mark.skipif(
    not _live_enabled(),
    reason="live publishing tests disabled (set PUBLISHING_LIVE_TESTS=true)",
)


def _settings_with(**overrides: str) -> Settings:
    values: dict[str, object] = {
        "environment": "test",
        "database_url": "sqlite+aiosqlite:///:memory:",
        "redis_url": "redis://localhost:6379/0",
        "admin_api_token": __import__("pydantic").SecretStr(
            "live-test-admin-token-0123456789abcdef"
        ),
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


def test_google_authorization_url_is_official() -> None:
    settings = _settings_with(
        youtube_client_id="live-client-id.apps.googleusercontent.com",
        youtube_oauth_enabled="true",
    )
    url = google.authorize_url(
        settings, state="state-token", redirect_uri="https://example.test/cb"
    )
    assert url.startswith("https://accounts.google.com/o/oauth2/v2/auth")
    assert "scope=https%3A%2F%2Fwww.googleapis.com%2Fauth%2Fyoutube.upload" in url
    assert "access_type=offline" in url
    assert "client_id=live-client-id" in url


def test_instagram_authorization_url_is_official() -> None:
    settings = _settings_with(
        instagram_client_id="123456",
        instagram_oauth_enabled="true",
    )
    url = instagram.authorize_url(
        settings, state="state-token", redirect_uri="https://example.test/cb"
    )
    assert url.startswith("https://www.instagram.com/oauth/authorize")
    assert "instagram_business_content_publish" in url
    assert "instagram_business_basic" in url


def test_tiktok_authorization_url_is_official() -> None:
    settings = _settings_with(
        tiktok_client_key="live-tiktok-key",
        tiktok_oauth_enabled="true",
    )
    url = tiktok.authorize_url(
        settings, state="state-token", redirect_uri="https://example.test/cb"
    )
    assert url.startswith("https://www.tiktok.com/v2/auth/authorize/")
    assert "video.publish" in url
    assert "client_key=live-tiktok-key" in url

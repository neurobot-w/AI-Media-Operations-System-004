"""Temporary signed media URLs for provider pull-based uploads (Instagram/TikTok).

The HMAC URL exposes exactly one storage key, expires, and never reveals the
private bucket or filesystem layout. Signature material is logged without the
signature itself.
"""

from __future__ import annotations

import hashlib
import hmac
import time
from pathlib import Path
from urllib.parse import urlencode

from app.core.config import Settings


def _signing_key(settings: Settings) -> bytes:
    raw = settings.publishing_token_encryption_key.get_secret_value().strip()
    salt = raw or settings.admin_api_token.get_secret_value()
    return hashlib.sha256(f"media-url:{salt}".encode()).digest()


def build_signed_media_url(
    settings: Settings, storage_key: str, *, ttl_seconds: int | None = None
) -> str:
    ttl = ttl_seconds or settings.publishing_media_url_ttl_seconds
    expires = int(time.time()) + ttl
    digest = hmac.new(
        _signing_key(settings), f"{storage_key}:{expires}".encode(), hashlib.sha256
    ).hexdigest()
    base = settings.publishing_public_base_url.rstrip("/")
    if not base:
        # Local development fallback; providers in tests never fetch this.
        base = "http://localhost:8000"
    query = urlencode({"key": storage_key, "exp": expires, "sig": digest})
    return f"{base}/api/v1/publishing/media?{query}"


def verify_signed_media_url(settings: Settings, *, key: str, exp: str, sig: str) -> bool:
    try:
        expires = int(exp)
    except ValueError:
        return False
    if expires < int(time.time()):
        return False
    expected = hmac.new(
        _signing_key(settings), f"{key}:{expires}".encode(), hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, sig)


def local_media_path(settings: Settings, storage_key: str) -> Path:
    """Resolve a storage key to a file inside the configured storage roots."""
    roots = [
        Path(settings.video_storage_root),
        Path(settings.shorts_storage_root),
    ]
    for root in roots:
        candidate = (root / storage_key).resolve()
        try:
            candidate.relative_to(root.resolve())
        except ValueError:
            continue
        if candidate.is_file():
            return candidate
    # Storage keys may already be absolute-style keys from S3 backends.
    direct = Path(storage_key)
    if direct.is_file():
        return direct
    raise FileNotFoundError(f"No media file for storage key {storage_key!r}")

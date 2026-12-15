"""Webhook signature verification (HMAC-SHA256 over the raw body).

Signed webhooks are exempt from the admin-header guard in `main.py`; the
signature is the credential. Verification failures never raise — the route
answers 401 so platforms can retry.
"""

from __future__ import annotations

import hashlib
import hmac

from app.core.config import Settings


def _webhook_secret(settings: Settings) -> bytes:
    raw = settings.publishing_token_encryption_key.get_secret_value().strip()
    salt = raw or settings.admin_api_token.get_secret_value()
    return hashlib.sha256(f"publishing-webhooks:{salt}".encode()).digest()


def compute_signature(settings: Settings, platform: str, body: bytes) -> str:
    return hmac.new(
        _webhook_secret(settings), f"{platform}:".encode() + body, hashlib.sha256
    ).hexdigest()


def verify_webhook_signature(
    settings: Settings, platform: str, body: bytes, signature: str
) -> bool:
    """Constant-time check; accepts 'sha256=<hex>' or bare hex signatures.

    The platform name is mixed into the expected digest so a signature issued
    for one platform's endpoint cannot replay against another.
    """
    if not signature:
        return False
    provided = signature.removeprefix("sha256=").strip().lower()
    if len(provided) != 64:
        return False
    expected = hmac.new(
        _webhook_secret(settings), f"{platform}:".encode() + body, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, provided)

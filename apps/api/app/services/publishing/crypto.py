"""Encryption-at-rest for platform tokens.

Tokens are sealed with Fernet (AES-128-CBC + HMAC). The key comes from
`publishing_token_encryption_key`; when unset (local development only) a key is
derived deterministically from the application secret so the dev environment
still never stores plaintext. Production refuses to start without an explicit
key via Settings validation elsewhere — this module never logs key material.
"""

from __future__ import annotations

import base64
import hashlib
import logging

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import Settings

logger = logging.getLogger(__name__)


class TokenCipher:
    """Seals and opens token payloads for publishing accounts."""

    def __init__(self, settings: Settings) -> None:
        raw = settings.publishing_token_encryption_key.get_secret_value().strip()
        if raw:
            key = raw.encode("utf-8")
            # Accept a raw Fernet key or any passphrase (derive a Fernet key).
            try:
                Fernet(key)
            except (ValueError, TypeError):
                digest = hashlib.sha256(key).digest()
                key = base64.urlsafe_b64encode(digest)
        else:
            if settings.is_production:
                raise ValueError("publishing_token_encryption_key must be set in production")
            salt = settings.admin_api_token.get_secret_value()
            digest = hashlib.sha256(f"publishing:{salt}".encode()).digest()
            key = base64.urlsafe_b64encode(digest)
            logger.warning("publishing_token_encryption_key not set; using derived development key")
        self._fernet = Fernet(key)

    def seal(self, payload: dict[str, object]) -> str:
        """Encrypt a JSON-serialisable token payload to a URL-safe string."""
        import json

        return self._fernet.encrypt(json.dumps(payload, sort_keys=True).encode("utf-8")).decode(
            "utf-8"
        )

    def open(self, blob: str | None) -> dict[str, object]:
        """Decrypt a sealed payload; returns {} for missing/corrupt blobs."""
        import json

        if not blob:
            return {}
        try:
            opened: dict[str, object] = json.loads(
                self._fernet.decrypt(blob.encode("utf-8")).decode("utf-8")
            )
            return opened
        except (InvalidToken, ValueError):
            logger.error("publishing token blob failed decryption (wrong key or corrupt data)")
            return {}

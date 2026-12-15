from __future__ import annotations

import hashlib
import re
import time


class IdempotencyKeyError(ValueError):
    pass


class IdempotencyGuard:
    """Bounded per-process duplicate guard; stores only hashed keys, never operation payloads."""

    _allowed = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")

    def __init__(self, *, ttl_seconds: float = 300, max_entries: int = 4096) -> None:
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive.")
        if max_entries < 1:
            raise ValueError("max_entries must be at least one.")
        self.ttl_seconds = ttl_seconds
        self.max_entries = max_entries
        self._reservations: dict[tuple[str, str], float] = {}

    def reserve(self, operation: str, key: str) -> bool:
        normalized = key.strip()
        if not self._allowed.fullmatch(normalized):
            raise IdempotencyKeyError("Idempotency-Key must be 1–128 safe characters.")

        now = time.monotonic()
        expired = [item for item, expires_at in self._reservations.items() if expires_at <= now]
        for item in expired:
            del self._reservations[item]

        digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
        reservation = (operation, digest)
        if reservation in self._reservations:
            return False
        if len(self._reservations) >= self.max_entries:
            oldest = min(self._reservations, key=self._reservations.__getitem__)
            del self._reservations[oldest]
        self._reservations[reservation] = now + self.ttl_seconds
        return True

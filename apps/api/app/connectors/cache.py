from __future__ import annotations

import hashlib
import json
import logging
from typing import Any, Protocol

logger = logging.getLogger(__name__)


class RedisCacheClient(Protocol):
    async def get(self, name: str) -> str | bytes | None: ...

    async def set(self, name: str, value: str, ex: int) -> object: ...


class ConnectorCache:
    """Small JSON cache adapter; secrets are hashed into keys and never stored in cache values."""

    def __init__(
        self, client: RedisCacheClient | None, *, namespace: str = "ndai:research"
    ) -> None:
        self.client = client
        self.namespace = namespace
        self.reads = 0
        self.hits = 0
        self.writes = 0
        self.errors = 0

    @property
    def available(self) -> bool:
        return self.client is not None

    def _key(self, provider: str, identity: object) -> str:
        encoded = json.dumps(identity, sort_keys=True, separators=(",", ":"), default=str)
        digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
        return f"{self.namespace}:{provider}:{digest}"

    async def get(self, provider: str, identity: object) -> Any | None:
        if self.client is None:
            return None
        self.reads += 1
        try:
            value = await self.client.get(self._key(provider, identity))
            if value is None:
                return None
            if isinstance(value, bytes):
                value = value.decode("utf-8")
            result = json.loads(value)
            self.hits += 1
            return result
        except Exception as exc:
            self.errors += 1
            logger.warning(
                "connector_cache_read_failed",
                extra={"provider": provider, "exception_type": type(exc).__name__},
            )
            return None

    async def set(self, provider: str, identity: object, value: Any, *, ttl_seconds: int) -> None:
        if self.client is None or ttl_seconds <= 0:
            return
        try:
            encoded = json.dumps(value, ensure_ascii=True, separators=(",", ":"), default=str)
            await self.client.set(self._key(provider, identity), encoded, ex=ttl_seconds)
            self.writes += 1
        except Exception as exc:
            self.errors += 1
            logger.warning(
                "connector_cache_write_failed",
                extra={"provider": provider, "exception_type": type(exc).__name__},
            )

    def snapshot(self) -> dict[str, object]:
        return {
            "available": self.available,
            "reads": self.reads,
            "hits": self.hits,
            "writes": self.writes,
            "errors": self.errors,
        }

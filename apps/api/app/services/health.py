from __future__ import annotations

import asyncio
import logging
from typing import Protocol

from app.database.engine import Database

logger = logging.getLogger(__name__)


class RedisHealthClient(Protocol):
    async def ping(self) -> object: ...


async def database_is_ready(database: Database, timeout_seconds: float) -> bool:
    try:
        await asyncio.wait_for(database.ping(), timeout=timeout_seconds)
        return True
    except Exception as exc:
        logger.warning(
            "readiness_check_failed",
            extra={"component": "database", "exception_type": type(exc).__name__},
        )
        return False


async def redis_is_ready(redis_client: RedisHealthClient, timeout_seconds: float) -> bool:
    try:
        result = await asyncio.wait_for(redis_client.ping(), timeout=timeout_seconds)
        return result is True or result == b"PONG" or result == "PONG"
    except Exception as exc:
        logger.warning(
            "readiness_check_failed",
            extra={"component": "redis", "exception_type": type(exc).__name__},
        )
        return False

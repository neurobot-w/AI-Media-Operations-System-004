from __future__ import annotations

import os
from collections.abc import AsyncIterator
from typing import Any

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)


class Database:
    """Owns an async SQLAlchemy engine. Schema changes are always managed by Alembic."""

    def __init__(
        self,
        database_url: str,
        *,
        pool_size: int = 5,
        max_overflow: int = 0,
        pool_timeout: float = 30,
    ) -> None:
        engine_options: dict[str, Any] = {
            "pool_pre_ping": True,
            "pool_recycle": 1800,
        }
        if not database_url.startswith("sqlite"):
            engine_options.update(
                pool_size=pool_size,
                max_overflow=max_overflow,
                pool_timeout=pool_timeout,
            )
        self.engine: AsyncEngine = create_async_engine(database_url, **engine_options)
        if database_url.startswith("sqlite") and os.environ.get("SQLITE_FOREIGN_KEYS") == "1":
            # Postgres always enforces foreign keys; SQLite only when asked. Tests turn
            # this on so an insert that would fail in production fails here too.
            @event.listens_for(self.engine.sync_engine, "connect")
            def _enforce_foreign_keys(dbapi_connection: Any, _record: Any) -> None:
                cursor = dbapi_connection.cursor()
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.close()

        self.session_factory = async_sessionmaker(
            self.engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )

    async def ping(self) -> None:
        async with self.engine.connect() as connection:
            await connection.execute(text("SELECT 1"))

    async def sessions(self) -> AsyncIterator[AsyncSession]:
        async with self.session_factory() as session:
            yield session

    async def dispose(self) -> None:
        await self.engine.dispose()

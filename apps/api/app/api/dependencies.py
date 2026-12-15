from __future__ import annotations

from collections.abc import AsyncIterator

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession


async def get_database_session(request: Request) -> AsyncIterator[AsyncSession]:
    database = request.app.state.database
    async with database.session_factory() as session:
        yield session

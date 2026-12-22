from __future__ import annotations

import os
from collections.abc import AsyncIterator
from typing import Any

# Postgres enforces foreign keys in production; make the SQLite test databases do the
# same so an insert in the wrong order fails here instead of after a deploy.
os.environ.setdefault("SQLITE_FOREIGN_KEYS", "1")
# The picture check downloads a CLIP model; tests use the archive-record fallback.
os.environ.setdefault("VISUAL_CLIP_CHECK", "false")
os.environ.setdefault("BLENDER_TEXTURES", "false")  # no downloads in tests
os.environ.setdefault("BROWSER_FILM_LOOK", "false")  # browser-drawn shots are tested on their own

import httpx
import pytest
import pytest_asyncio
from app.core.config import Settings
from app.database.engine import Database
from app.main import create_app
from app.models import Base
from app.services.llm.registry import ProviderRegistry
from apps.api.tests.fakes import FakeProvider
from pydantic import SecretStr


class FakeRedis:
    async def ping(self) -> bool:
        return True

    async def aclose(self) -> None:
        return None


@pytest_asyncio.fixture
async def database() -> AsyncIterator[Database]:
    db = Database("sqlite+aiosqlite:///:memory:")
    async with db.engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    yield db
    await db.dispose()


@pytest_asyncio.fixture
async def app(database: Database) -> AsyncIterator[Any]:
    openai_provider = FakeProvider("openai", "mock-openai-model")
    ollama_provider = FakeProvider("ollama", "mock-ollama-model")
    registry = ProviderRegistry(
        providers={"openai": openai_provider, "ollama": ollama_provider},
        primary_provider="openai",
        fallback_provider="ollama",
        fallback_enabled=True,
    )
    settings = Settings(
        environment="test",
        database_url="sqlite+aiosqlite:///:memory:",
        redis_url="redis://localhost:6379/0",
        admin_api_token=SecretStr("unit-test-admin-token-0123456789"),
        llm_max_retries=0,
        llm_retry_backoff_seconds=0,
        # Most tests walk the older two-checkpoint flow; the default is covered by
        # test_single_script_approval.py.
        script_story_approval_required=True,
    )
    application = create_app(
        settings,
        database=database,
        redis_client=FakeRedis(),
        provider_registry=registry,
    )
    application.state.test_providers = {"openai": openai_provider, "ollama": ollama_provider}
    yield application


@pytest_asyncio.fixture
async def client(app: Any) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as async_client:
        yield async_client


@pytest.fixture
def admin_headers() -> dict[str, str]:
    return {"X-Admin-Token": "unit-test-admin-token-0123456789"}

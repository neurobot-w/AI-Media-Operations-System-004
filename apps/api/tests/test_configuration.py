from __future__ import annotations

import pytest
from app.core.config import Settings
from app.services.llm.base import LLMMessage, LLMRequest
from app.services.llm.errors import ErrorCategory, ProviderError
from app.services.llm.openai_provider import OpenAIProvider
from pydantic import SecretStr, ValidationError


def test_configuration_loads_provider_values_from_environment(monkeypatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "env-secret-value")
    monkeypatch.setenv("OPENAI_MODEL", "model-from-env")
    monkeypatch.setenv("DATABASE_URL", "postgres://user:pass@db.example/app")
    settings = Settings(_env_file=None)

    assert settings.openai_api_key.get_secret_value() == "env-secret-value"
    assert settings.openai_model == "model-from-env"
    assert settings.database_url == "postgresql+asyncpg://user:pass@db.example/app"
    assert "env-secret-value" not in repr(settings.openai_api_key)


def test_supabase_connection_uri_maps_libpq_sslmode_for_asyncpg() -> None:
    settings = Settings(
        database_url=(
            "postgresql://postgres.project:p%40ss@region.pooler.supabase.com:5432/postgres"
            "?sslmode=require"
        ),
        _env_file=None,
    )

    assert settings.database_url == (
        "postgresql+asyncpg://postgres.project:p%40ss@region.pooler.supabase.com:5432/postgres"
        "?ssl=require"
    )


def test_missing_openai_credentials_are_a_safe_configuration_failure() -> None:
    provider = OpenAIProvider(
        api_key=SecretStr(""),
        model="",
        timeout_seconds=1,
    )
    with pytest.raises(ProviderError) as error:
        import asyncio

        asyncio.run(
            provider.generate(LLMRequest(messages=(LLMMessage(role="user", content="test"),)))
        )
    assert error.value.category == ErrorCategory.NOT_CONFIGURED
    assert "secret" not in error.value.safe_message.lower()


def test_production_requires_a_strong_admin_token() -> None:
    with pytest.raises(ValidationError, match="ADMIN_API_TOKEN"):
        Settings(environment="production", admin_api_token=SecretStr("short"), _env_file=None)


def test_wildcard_cors_is_rejected() -> None:
    with pytest.raises(ValidationError, match="wildcard"):
        Settings(cors_origins="*", _env_file=None)


def test_retry_and_timeout_settings_have_bounded_ranges() -> None:
    with pytest.raises(ValidationError):
        Settings(llm_max_retries=6, _env_file=None)
    with pytest.raises(ValidationError):
        Settings(llm_request_timeout=0, _env_file=None)
    with pytest.raises(ValidationError):
        Settings(database_pool_size=0, _env_file=None)


def test_three_slot_llm_chain_loads_from_environment(monkeypatch) -> None:
    monkeypatch.setenv("LLM_PRIMARY_PROVIDER", "openai")
    monkeypatch.setenv("LLM_SECONDARY_PROVIDER", "gemini")
    monkeypatch.setenv("LLM_FALLBACK_PROVIDER", "ollama")
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-secret")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-model")
    settings = Settings(_env_file=None)

    assert settings.secondary_provider == "gemini"
    assert settings.fallback_provider == "ollama"
    assert settings.gemini_api_key.get_secret_value() == "gemini-secret"
    assert settings.gemini_model == "gemini-model"
    assert "gemini-secret" not in repr(settings.gemini_api_key)


def test_llm_chain_slots_must_be_distinct() -> None:
    with pytest.raises(ValidationError, match="distinct"):
        Settings(
            llm_primary_provider="openai",
            llm_secondary_provider="openai",
            llm_fallback_provider="ollama",
            _env_file=None,
        )
    with pytest.raises(ValidationError, match="distinct"):
        Settings(
            llm_primary_provider="openai",
            llm_secondary_provider="gemini",
            llm_fallback_provider="gemini",
            _env_file=None,
        )

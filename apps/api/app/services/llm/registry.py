from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from app.core.config import ProviderName, Settings
from app.services.llm.anthropic_provider import AnthropicProvider
from app.services.llm.base import LLMProvider
from app.services.llm.errors import ErrorCategory, ProviderError
from app.services.llm.gemini_provider import GeminiProvider
from app.services.llm.ollama_provider import OllamaProvider
from app.services.llm.openai_provider import OpenAIProvider


@dataclass(slots=True)
class ProviderHealth:
    availability_status: str
    last_checked_at: datetime | None = None
    last_successful_check_at: datetime | None = None
    last_error_category: str | None = None
    last_error: str | None = None


class ProviderRegistry:
    def __init__(
        self,
        *,
        providers: dict[ProviderName, LLMProvider],
        primary_provider: ProviderName,
        fallback_provider: ProviderName | None,
        fallback_enabled: bool,
        secondary_provider: ProviderName | None = None,
    ) -> None:
        self.providers = providers
        self.primary_provider = primary_provider
        self.secondary_provider = secondary_provider
        self.fallback_provider = fallback_provider
        self.fallback_enabled = fallback_enabled
        self.health: dict[ProviderName, ProviderHealth] = {
            name: ProviderHealth(
                availability_status="not_tested" if provider.configured else "not_configured"
            )
            for name, provider in providers.items()
        }
        self.last_test_provider: ProviderName | None = None
        self.last_test_request_at: datetime | None = None

    def get(self, name: str) -> LLMProvider | None:
        return self.providers.get(name) if name in self.providers else None

    def record_success(self, provider: ProviderName, *, manual_test: bool = False) -> None:
        now = datetime.now(UTC)
        health = self.health[provider]
        health.availability_status = "available"
        health.last_checked_at = now
        health.last_successful_check_at = now
        health.last_error_category = None
        health.last_error = None
        if manual_test:
            self.last_test_provider = provider
            self.last_test_request_at = now

    def record_failure(
        self,
        provider: ProviderName,
        error: ProviderError,
        *,
        manual_test: bool = False,
    ) -> None:
        now = datetime.now(UTC)
        health = self.health[provider]
        if error.category in {
            ErrorCategory.NOT_CONFIGURED,
            ErrorCategory.AUTHENTICATION,
            ErrorCategory.INVALID_REQUEST,
            ErrorCategory.UNSUPPORTED_CAPABILITY,
        }:
            health.availability_status = "configuration_error"
            if error.category == ErrorCategory.NOT_CONFIGURED:
                health.availability_status = "not_configured"
        else:
            health.availability_status = "unavailable"
        health.last_checked_at = now
        health.last_error_category = error.category.value
        health.last_error = error.safe_message
        if manual_test:
            self.last_test_provider = provider
            self.last_test_request_at = now

    async def close(self) -> None:
        for provider in self.providers.values():
            await provider.close()


def build_provider_registry(settings: Settings) -> ProviderRegistry:
    providers: dict[ProviderName, LLMProvider] = {
        "openai": OpenAIProvider(
            api_key=settings.openai_api_key,
            model=settings.openai_model,
            timeout_seconds=settings.llm_request_timeout,
            base_url=settings.openai_base_url,
        ),
        "ollama": OllamaProvider(
            base_url=settings.ollama_base_url,
            model=settings.ollama_model,
            api_key=settings.ollama_api_key,
            timeout_seconds=settings.llm_request_timeout,
        ),
        "gemini": GeminiProvider(
            api_key=settings.gemini_api_key,
            model=settings.gemini_model,
            timeout_seconds=settings.llm_request_timeout,
            base_url=settings.gemini_base_url,
        ),
        "anthropic": AnthropicProvider(
            api_key=settings.anthropic_api_key,
            model=settings.anthropic_model,
            timeout_seconds=settings.llm_request_timeout,
            base_url=settings.anthropic_base_url,
        ),
    }
    return ProviderRegistry(
        providers=providers,
        primary_provider=settings.llm_primary_provider,
        secondary_provider=settings.secondary_provider,
        fallback_provider=settings.fallback_provider,
        fallback_enabled=settings.llm_fallback_enabled,
    )

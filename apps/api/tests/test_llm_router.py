from __future__ import annotations

import pytest
from app.services.llm.base import LLMMessage, LLMRequest, LLMResponse
from app.services.llm.errors import ErrorCategory, LLMRouterError, ProviderError
from app.services.llm.registry import ProviderRegistry
from app.services.llm.retry import LLMRouter
from apps.api.tests.fakes import FakeProvider
from pydantic import BaseModel


class Outline(BaseModel):
    heading: str


def response(name: str, request: LLMRequest, content: str = "ok") -> LLMResponse:
    return LLMResponse(
        content=content,
        provider=name,  # type: ignore[arg-type]
        model=f"{name}-model",
        duration_ms=1.0,
        fallback_used=False,
        request_id=request.request_id,
    )


def registry(
    primary_behavior=None, fallback_behavior=None
) -> tuple[ProviderRegistry, FakeProvider, FakeProvider]:
    primary = FakeProvider("openai", "openai-model", behavior=primary_behavior)
    fallback = FakeProvider("ollama", "ollama-model", behavior=fallback_behavior)
    providers = {"openai": primary, "ollama": fallback}
    return (
        ProviderRegistry(
            providers=providers,
            primary_provider="openai",
            fallback_provider="ollama",
            fallback_enabled=True,
        ),
        primary,
        fallback,
    )


def request(schema=None) -> LLMRequest:
    return LLMRequest(
        messages=(LLMMessage(role="user", content="test"),),
        response_schema=schema,
    )


@pytest.mark.asyncio
async def test_primary_provider_success_does_not_use_fallback() -> None:
    registry_value, primary, fallback = registry()
    router = LLMRouter(registry=registry_value, max_retries=1, retry_backoff_seconds=0)
    task = request()

    result = await router.generate(task)

    assert result.provider == "openai"
    assert result.fallback_used is False
    assert len(primary.calls) == 1
    assert fallback.calls == []


@pytest.mark.asyncio
async def test_transient_primary_failure_uses_fallback() -> None:
    def fail(_: LLMRequest) -> ProviderError:
        return ProviderError("openai", ErrorCategory.TIMEOUT)

    registry_value, primary, fallback = registry(fail)
    router = LLMRouter(registry=registry_value, max_retries=0, retry_backoff_seconds=0)

    result = await router.generate(request())

    assert result.provider == "ollama"
    assert result.fallback_used is True
    assert len(primary.calls) == 1
    assert len(fallback.calls) == 1


@pytest.mark.asyncio
async def test_unconfigured_primary_can_route_to_configured_fallback() -> None:
    primary = FakeProvider("openai", "", configured=False)
    fallback = FakeProvider("ollama", "local-model")
    registry_value = ProviderRegistry(
        providers={"openai": primary, "ollama": fallback},
        primary_provider="openai",
        fallback_provider="ollama",
        fallback_enabled=True,
    )
    router = LLMRouter(registry=registry_value, max_retries=2, retry_backoff_seconds=0)

    result = await router.generate(request())

    assert result.provider == "ollama"
    assert result.fallback_used is True
    assert len(primary.calls) == 1


@pytest.mark.asyncio
async def test_both_provider_failures_are_reported_honestly() -> None:
    def fail_primary(_: LLMRequest) -> ProviderError:
        return ProviderError("openai", ErrorCategory.SERVICE_UNAVAILABLE)

    def fail_backup(_: LLMRequest) -> ProviderError:
        return ProviderError("ollama", ErrorCategory.NETWORK)

    registry_value, _, _ = registry(fail_primary, fail_backup)
    router = LLMRouter(registry=registry_value, max_retries=0, retry_backoff_seconds=0)

    with pytest.raises(LLMRouterError) as error:
        await router.generate(request())
    assert error.value.fallback_attempted is True
    assert error.value.primary_error.category == ErrorCategory.SERVICE_UNAVAILABLE
    assert error.value.fallback_error is not None
    assert error.value.fallback_error.category == ErrorCategory.NETWORK
    assert "both failed" in error.value.safe_message.lower()


@pytest.mark.asyncio
async def test_authentication_and_invalid_request_failures_do_not_fallback() -> None:
    for category in (ErrorCategory.AUTHENTICATION, ErrorCategory.INVALID_REQUEST):

        def fail(_: LLMRequest, current=category) -> ProviderError:
            return ProviderError("openai", current)

        registry_value, _, fallback = registry(fail)
        router = LLMRouter(registry=registry_value, max_retries=3, retry_backoff_seconds=0)
        with pytest.raises(LLMRouterError) as error:
            await router.generate(request())
        assert error.value.primary_error.category == category
        assert error.value.fallback_attempted is False
        assert fallback.calls == []


@pytest.mark.asyncio
async def test_retry_count_is_bounded_before_fallback() -> None:
    def fail(_: LLMRequest) -> ProviderError:
        return ProviderError("openai", ErrorCategory.TIMEOUT)

    registry_value, primary, fallback = registry(fail)
    router = LLMRouter(registry=registry_value, max_retries=2, retry_backoff_seconds=0)

    result = await router.generate(request())

    assert result.fallback_used is True
    assert len(primary.calls) == 3  # one initial call plus two configured retries
    assert len(fallback.calls) == 1


@pytest.mark.asyncio
async def test_valid_structured_output_is_parsed_and_returned() -> None:
    def structured(task: LLMRequest) -> LLMResponse:
        return response("openai", task, '{"heading":"A history"}')

    registry_value, _, _ = registry(structured)
    router = LLMRouter(registry=registry_value, max_retries=0, retry_backoff_seconds=0)

    result = await router.generate(request(Outline))

    assert isinstance(result.structured_output, Outline)
    assert result.structured_output.heading == "A history"


@pytest.mark.asyncio
async def test_invalid_backup_structured_output_is_never_accepted() -> None:
    def transient(_: LLMRequest) -> ProviderError:
        return ProviderError("openai", ErrorCategory.TIMEOUT)

    def malformed(task: LLMRequest) -> LLMResponse:
        return response("ollama", task, '{"unexpected":"field"}')

    registry_value, _, _ = registry(transient, malformed)
    router = LLMRouter(registry=registry_value, max_retries=0, retry_backoff_seconds=0)

    with pytest.raises(LLMRouterError) as error:
        await router.generate(request(Outline))
    assert error.value.fallback_error is not None
    assert error.value.fallback_error.category == ErrorCategory.STRUCTURED_OUTPUT_INVALID
    assert error.value.fallback_attempted is True


@pytest.mark.asyncio
async def test_structured_output_rejects_extra_fields_even_when_model_ignores_them() -> None:
    def extra_field(task: LLMRequest) -> LLMResponse:
        return response("openai", task, '{"heading":"A history","extra":"not allowed"}')

    registry_value, _, _ = registry(extra_field)
    router = LLMRouter(registry=registry_value, max_retries=0, retry_backoff_seconds=0)

    with pytest.raises(LLMRouterError) as error:
        await router.generate(request(Outline))
    assert error.value.primary_error.category == ErrorCategory.STRUCTURED_OUTPUT_INVALID


@pytest.mark.asyncio
async def test_invalid_primary_structured_output_does_not_trigger_fallback() -> None:
    def malformed(task: LLMRequest) -> LLMResponse:
        return response("openai", task, "not JSON")

    registry_value, _, fallback = registry(malformed)
    router = LLMRouter(registry=registry_value, max_retries=0, retry_backoff_seconds=0)

    with pytest.raises(LLMRouterError) as error:
        await router.generate(request(Outline))
    assert error.value.primary_error.category == ErrorCategory.STRUCTURED_OUTPUT_INVALID
    assert fallback.calls == []


def chain_registry(
    primary_behavior=None, secondary_behavior=None, fallback_behavior=None
) -> tuple[ProviderRegistry, FakeProvider, FakeProvider, FakeProvider]:
    primary = FakeProvider("openai", "openai-model", behavior=primary_behavior)
    secondary = FakeProvider("gemini", "gemini-model", behavior=secondary_behavior)
    fallback = FakeProvider("ollama", "ollama-model", behavior=fallback_behavior)
    registry_value = ProviderRegistry(
        providers={"openai": primary, "gemini": secondary, "ollama": fallback},
        primary_provider="openai",
        fallback_provider="ollama",
        fallback_enabled=True,
        secondary_provider="gemini",
    )
    return registry_value, primary, secondary, fallback


@pytest.mark.asyncio
async def test_primary_failure_routes_to_secondary_before_fallback() -> None:
    def fail(_: LLMRequest) -> ProviderError:
        return ProviderError("openai", ErrorCategory.TIMEOUT)

    registry_value, primary, secondary, fallback = chain_registry(fail)
    router = LLMRouter(registry=registry_value, max_retries=0, retry_backoff_seconds=0)

    result = await router.generate(request())

    assert result.provider == "gemini"
    assert result.fallback_used is True
    assert len(primary.calls) == 1
    assert len(secondary.calls) == 1
    assert fallback.calls == []


@pytest.mark.asyncio
async def test_primary_and_secondary_failures_reach_fallback() -> None:
    def fail(_: LLMRequest) -> ProviderError:
        return ProviderError("openai", ErrorCategory.SERVICE_UNAVAILABLE)

    def fail_gemini(_: LLMRequest) -> ProviderError:
        return ProviderError("gemini", ErrorCategory.TIMEOUT)

    registry_value, primary, secondary, fallback = chain_registry(fail, fail_gemini)
    router = LLMRouter(registry=registry_value, max_retries=0, retry_backoff_seconds=0)

    result = await router.generate(request())

    assert result.provider == "ollama"
    assert result.fallback_used is True
    assert len(primary.calls) == 1
    assert len(secondary.calls) == 1
    assert len(fallback.calls) == 1


@pytest.mark.asyncio
async def test_all_three_failures_report_honestly() -> None:
    def fail(_: LLMRequest) -> ProviderError:
        return ProviderError("openai", ErrorCategory.SERVICE_UNAVAILABLE)

    def fail_gemini(_: LLMRequest) -> ProviderError:
        return ProviderError("gemini", ErrorCategory.NETWORK)

    def fail_ollama(_: LLMRequest) -> ProviderError:
        return ProviderError("ollama", ErrorCategory.NETWORK)

    registry_value, _, _, _ = chain_registry(fail, fail_gemini, fail_ollama)
    router = LLMRouter(registry=registry_value, max_retries=0, retry_backoff_seconds=0)

    with pytest.raises(LLMRouterError) as error:
        await router.generate(request())
    assert error.value.fallback_attempted is True
    assert error.value.primary_error.category == ErrorCategory.SERVICE_UNAVAILABLE
    assert error.value.fallback_error is not None
    assert error.value.fallback_error.category == ErrorCategory.NETWORK


@pytest.mark.asyncio
async def test_non_eligible_secondary_error_stops_the_chain() -> None:
    def fail(_: LLMRequest) -> ProviderError:
        return ProviderError("openai", ErrorCategory.TIMEOUT)

    def fail_auth(_: LLMRequest) -> ProviderError:
        return ProviderError("gemini", ErrorCategory.AUTHENTICATION)

    registry_value, primary, secondary, fallback = chain_registry(fail, fail_auth)
    router = LLMRouter(registry=registry_value, max_retries=0, retry_backoff_seconds=0)

    with pytest.raises(LLMRouterError) as error:
        await router.generate(request())
    assert error.value.fallback_attempted is True
    assert error.value.fallback_error is not None
    assert error.value.fallback_error.category == ErrorCategory.AUTHENTICATION
    assert fallback.calls == []
    assert len(secondary.calls) == 1


@pytest.mark.asyncio
async def test_unconfigured_primary_routes_to_secondary() -> None:
    primary = FakeProvider("openai", "", configured=False)
    secondary = FakeProvider("gemini", "gemini-model")
    fallback = FakeProvider("ollama", "ollama-model")
    registry_value = ProviderRegistry(
        providers={"openai": primary, "gemini": secondary, "ollama": fallback},
        primary_provider="openai",
        fallback_provider="ollama",
        fallback_enabled=True,
        secondary_provider="gemini",
    )
    router = LLMRouter(registry=registry_value, max_retries=0, retry_backoff_seconds=0)

    result = await router.generate(request())

    assert result.provider == "gemini"
    assert result.fallback_used is True
    assert fallback.calls == []

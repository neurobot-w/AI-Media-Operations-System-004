from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime

from app.core.config import ProviderName
from app.schemas.providers import (
    ProviderHealthSchema,
    ProvidersResponse,
    ProviderTestResponse,
)
from app.services.activity import ActivityService
from app.services.llm.base import LLMMessage, LLMRequest
from app.services.llm.errors import ErrorCategory, ProviderError
from app.services.llm.registry import ProviderRegistry


class ProviderMonitoringService:
    def __init__(self, registry: ProviderRegistry, activity: ActivityService) -> None:
        self.registry = registry
        self.activity = activity

    def snapshot(self) -> ProvidersResponse:
        rows: list[ProviderHealthSchema] = []
        for name, provider in self.registry.providers.items():
            if name == self.registry.primary_provider and name == self.registry.fallback_provider:
                role = "primary_and_fallback"
            elif name == self.registry.primary_provider:
                role = "primary"
            elif (
                self.registry.secondary_provider is not None
                and name == self.registry.secondary_provider
            ):
                role = "secondary"
            elif name == self.registry.fallback_provider:
                role = "fallback"
            else:
                role = "standby"
            health = self.registry.health[name]
            rows.append(
                ProviderHealthSchema(
                    provider=name,
                    role=role,
                    configuration_status="configured" if provider.configured else "not_configured",
                    availability_status=health.availability_status,
                    model=provider.model_name or None,
                    last_checked_at=health.last_checked_at,
                    last_successful_check_at=health.last_successful_check_at,
                    last_error_category=health.last_error_category,
                    last_error=health.last_error,
                )
            )
        return ProvidersResponse(
            primary_provider=self.registry.primary_provider,
            secondary_provider=self.registry.secondary_provider,
            fallback_provider=self.registry.fallback_provider,
            fallback_enabled=self.registry.fallback_enabled,
            last_test_provider=self.registry.last_test_provider,
            last_test_request_at=self.registry.last_test_request_at,
            providers=rows,
        )

    async def test_provider(self, provider_name: ProviderName) -> ProviderTestResponse:
        provider = self.registry.providers[provider_name]
        request_id = uuid.uuid4()
        started = time.perf_counter()
        created_at = datetime.now(UTC)
        request = LLMRequest(
            messages=(LLMMessage(role="user", content="Reply with the single word READY."),),
            purpose="provider_test",
            max_output_tokens=16,
            request_id=request_id,
        )
        try:
            response = await provider.generate(request)
            duration_ms = max(response.duration_ms, (time.perf_counter() - started) * 1000)
            self.registry.record_success(provider_name, manual_test=True)
            success = True
            error_category = None
            message = "Provider test completed successfully."
            preview = response.content.strip()[:120]
            status = "success"
        except ProviderError as provider_error:
            duration_ms = (time.perf_counter() - started) * 1000
            self.registry.record_failure(provider_name, provider_error, manual_test=True)
            success = False
            error_category = provider_error.category.value
            message = provider_error.safe_message
            preview = None
            status = "failed"
        except Exception:
            duration_ms = (time.perf_counter() - started) * 1000
            unknown_error = ProviderError(provider_name, ErrorCategory.UNKNOWN, retryable=False)
            self.registry.record_failure(provider_name, unknown_error, manual_test=True)
            success = False
            error_category = unknown_error.category.value
            message = unknown_error.safe_message
            preview = None
            status = "failed"

        completed_at = datetime.now(UTC)
        await self.activity.record_ai_attempt(
            request_id=request_id,
            operation="provider_test",
            provider=provider_name,
            model=provider.model_name or None,
            status=status,
            fallback_used=False,
            duration_ms=duration_ms,
            error_category=error_category,
            created_at=created_at,
            completed_at=completed_at,
            input_tokens=response.input_tokens if success else None,
            output_tokens=response.output_tokens if success else None,
        )
        await self.activity.record_audit_event(
            event_type="provider.test",
            outcome=status,
            details={
                "provider": provider_name,
                "model": provider.model_name or None,
                "error_category": error_category,
            },
        )
        return ProviderTestResponse(
            provider=provider_name,
            model=provider.model_name or None,
            status="success" if success else "failed",
            duration_ms=duration_ms,
            fallback_used=False,
            response_preview=preview,
            error_category=error_category,
            message=message,
            tested_at=completed_at,
        )

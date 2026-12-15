from __future__ import annotations

from collections.abc import Callable
from typing import Any

from app.core.config import ProviderName
from app.services.llm.base import LLMRequest, LLMResponse
from app.services.llm.errors import ErrorCategory, ProviderError


class FakeProvider:
    def __init__(
        self,
        name: ProviderName,
        model_name: str,
        *,
        configured: bool = True,
        behavior: Callable[[LLMRequest], Any] | None = None,
    ) -> None:
        self.name = name
        self.model_name = model_name
        self._configured = configured
        self.behavior = behavior
        self.calls: list[LLMRequest] = []

    @property
    def configured(self) -> bool:
        return self._configured

    async def generate(self, request: LLMRequest) -> LLMResponse:
        self.calls.append(request)
        if not self._configured:
            raise ProviderError(self.name, ErrorCategory.NOT_CONFIGURED)
        if self.behavior is not None:
            result = self.behavior(request)
            if hasattr(result, "__await__"):
                result = await result
            if isinstance(result, Exception):
                raise result
            if isinstance(result, LLMResponse):
                return result
        return LLMResponse(
            content=f"{self.name} test response",
            provider=self.name,
            model=self.model_name,
            duration_ms=2.5,
            fallback_used=False,
            request_id=request.request_id,
        )

    async def check_connection(self) -> None:
        if not self._configured:
            raise ProviderError(self.name, ErrorCategory.NOT_CONFIGURED)

    async def close(self) -> None:
        return None

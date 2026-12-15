from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx
from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AsyncOpenAI,
    AuthenticationError,
    BadRequestError,
    PermissionDeniedError,
    RateLimitError,
)
from pydantic import SecretStr

from app.core.config import ProviderName
from app.services.llm.base import LLMRequest, LLMResponse
from app.services.llm.errors import ErrorCategory, ProviderError
from app.services.llm.schema import strict_json_schema


class OpenAIProvider:
    name: ProviderName = "openai"

    def __init__(
        self,
        *,
        api_key: SecretStr,
        model: str,
        timeout_seconds: float,
        base_url: str = "",
        client: Any | None = None,
    ) -> None:
        self._api_key = api_key
        self.model_name = model.strip()
        self._timeout_seconds = timeout_seconds
        self._base_url = base_url.strip() or None
        self._client: Any | None = client

    @property
    def configured(self) -> bool:
        return bool(self._api_key.get_secret_value().strip() and self.model_name)

    def _get_client(self) -> Any:
        if not self.configured:
            raise ProviderError(self.name, ErrorCategory.NOT_CONFIGURED)
        if self._client is None:
            self._client = AsyncOpenAI(
                api_key=self._api_key.get_secret_value(),
                base_url=self._base_url,
                timeout=self._timeout_seconds,
                max_retries=0,
            )
        return self._client

    async def generate(self, request: LLMRequest) -> LLMResponse:
        client = self._get_client()
        started = time.perf_counter()
        parameters: dict[str, Any] = {
            "model": self.model_name,
            "input": [
                {"role": message.role, "content": message.content} for message in request.messages
            ],
            "max_output_tokens": request.max_output_tokens,
        }
        if request.response_schema is not None:
            parameters["text"] = {
                "format": {
                    "type": "json_schema",
                    "name": request.response_schema.__name__.lower(),
                    "strict": True,
                    "schema": strict_json_schema(request.response_schema, self.name),
                }
            }
        try:
            response = await client.responses.create(**parameters)
        except Exception as exc:
            raise self._translate_error(exc) from None

        content = getattr(response, "output_text", None)
        if not isinstance(content, str) or not content.strip():
            raise ProviderError(self.name, ErrorCategory.MALFORMED_RESPONSE)
        usage = getattr(response, "usage", None)
        return LLMResponse(
            content=content,
            provider=self.name,
            model=self.model_name,
            duration_ms=(time.perf_counter() - started) * 1000,
            fallback_used=False,
            request_id=request.request_id,
            input_tokens=_optional_token_count(getattr(usage, "input_tokens", None)),
            output_tokens=_optional_token_count(getattr(usage, "output_tokens", None)),
        )

    async def check_connection(self) -> None:
        client = self._get_client()
        try:
            await client.models.list()
        except Exception as exc:
            raise self._translate_error(exc) from None

    async def close(self) -> None:
        if self._client is not None and hasattr(self._client, "close"):
            result = self._client.close()
            if asyncio.iscoroutine(result):
                await result

    def _translate_error(self, error: Exception) -> ProviderError:
        if isinstance(error, (AuthenticationError, PermissionDeniedError)):
            return ProviderError(self.name, ErrorCategory.AUTHENTICATION)
        if isinstance(error, RateLimitError):
            return ProviderError(self.name, ErrorCategory.RATE_LIMIT)
        if isinstance(error, APITimeoutError | asyncio.TimeoutError | TimeoutError):
            return ProviderError(self.name, ErrorCategory.TIMEOUT)
        if isinstance(error, APIConnectionError | httpx.NetworkError):
            return ProviderError(self.name, ErrorCategory.NETWORK)
        if isinstance(error, BadRequestError):
            return ProviderError(self.name, ErrorCategory.INVALID_REQUEST)
        if isinstance(error, APIStatusError):
            if error.status_code == 429:
                return ProviderError(self.name, ErrorCategory.RATE_LIMIT)
            if error.status_code in {408, 504}:
                return ProviderError(self.name, ErrorCategory.TIMEOUT)
            if error.status_code in {500, 502, 503, 504}:
                return ProviderError(self.name, ErrorCategory.SERVICE_UNAVAILABLE)
            if error.status_code in {401, 403}:
                return ProviderError(self.name, ErrorCategory.AUTHENTICATION)
            return ProviderError(self.name, ErrorCategory.INVALID_REQUEST)
        if isinstance(error, httpx.TimeoutException):
            return ProviderError(self.name, ErrorCategory.TIMEOUT)
        return ProviderError(self.name, ErrorCategory.UNKNOWN, retryable=False)


def _optional_token_count(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int) and value >= 0:
        return value
    return None

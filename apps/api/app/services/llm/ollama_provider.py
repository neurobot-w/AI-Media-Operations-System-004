from __future__ import annotations

import time
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import SecretStr

from app.core.config import ProviderName
from app.services.llm.base import LLMRequest, LLMResponse
from app.services.llm.errors import ErrorCategory, ProviderError
from app.services.llm.schema import strict_json_schema


class OllamaProvider:
    """Uses Ollama's stateless OpenAI-compatible Chat Completions endpoint."""

    name: ProviderName = "ollama"

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: SecretStr,
        timeout_seconds: float,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._base_url = base_url.strip().rstrip("/")
        self.model_name = model.strip()
        self._api_key = api_key
        self._timeout_seconds = timeout_seconds
        self._client = client
        self._owns_client = client is None

    @property
    def configured(self) -> bool:
        parsed = urlsplit(self._base_url)
        return bool(self.model_name and parsed.scheme in {"http", "https"} and parsed.netloc)

    @property
    def _v1_base_url(self) -> str:
        if self._base_url.endswith("/v1"):
            return self._base_url
        return f"{self._base_url}/v1"

    def _get_client(self) -> httpx.AsyncClient:
        if not self.configured:
            raise ProviderError(self.name, ErrorCategory.NOT_CONFIGURED)
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=self._timeout_seconds)
        return self._client

    def _headers(self) -> dict[str, str]:
        token = self._api_key.get_secret_value().strip()
        if not token:
            return {}
        return {"Authorization": f"Bearer {token}"}

    async def generate(self, request: LLMRequest) -> LLMResponse:
        client = self._get_client()
        body: dict[str, Any] = {
            "model": self.model_name,
            "messages": [
                {"role": message.role, "content": message.content} for message in request.messages
            ],
            "stream": False,
            "max_tokens": request.max_output_tokens,
        }
        if request.response_schema is not None:
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": request.response_schema.__name__.lower(),
                    "strict": True,
                    "schema": strict_json_schema(request.response_schema, self.name),
                },
            }

        started = time.perf_counter()
        try:
            response = await client.post(
                f"{self._v1_base_url}/chat/completions",
                headers=self._headers(),
                json=body,
            )
            self._raise_for_status(response)
            payload = response.json()
        except ProviderError:
            raise
        except httpx.TimeoutException:
            raise ProviderError(self.name, ErrorCategory.TIMEOUT) from None
        except httpx.NetworkError:
            raise ProviderError(self.name, ErrorCategory.NETWORK) from None
        except httpx.InvalidURL:
            raise ProviderError(self.name, ErrorCategory.INVALID_REQUEST) from None
        except (ValueError, TypeError):
            raise ProviderError(self.name, ErrorCategory.MALFORMED_RESPONSE) from None
        except httpx.HTTPError:
            raise ProviderError(self.name, ErrorCategory.UNKNOWN, retryable=False) from None

        try:
            choices = payload.get("choices")
            message = choices[0]["message"] if isinstance(choices, list) and choices else None
            content = message.get("content") if isinstance(message, dict) else None
            if isinstance(content, list):
                content = "".join(
                    part.get("text", "") for part in content if isinstance(part, dict)
                )
        except (IndexError, KeyError, TypeError):
            content = None
        if not isinstance(content, str) or not content.strip():
            raise ProviderError(self.name, ErrorCategory.MALFORMED_RESPONSE)
        usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
        input_tokens = _optional_token_count(
            usage.get("prompt_tokens", payload.get("prompt_eval_count"))
        )
        output_tokens = _optional_token_count(
            usage.get("completion_tokens", payload.get("eval_count"))
        )
        return LLMResponse(
            content=content,
            provider=self.name,
            model=self.model_name,
            duration_ms=(time.perf_counter() - started) * 1000,
            fallback_used=False,
            request_id=request.request_id,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )

    async def check_connection(self) -> None:
        client = self._get_client()
        try:
            response = await client.get(f"{self._v1_base_url}/models", headers=self._headers())
            self._raise_for_status(response)
        except ProviderError:
            raise
        except httpx.TimeoutException:
            raise ProviderError(self.name, ErrorCategory.TIMEOUT) from None
        except httpx.NetworkError:
            raise ProviderError(self.name, ErrorCategory.NETWORK) from None
        except httpx.InvalidURL:
            raise ProviderError(self.name, ErrorCategory.INVALID_REQUEST) from None
        except httpx.HTTPError:
            raise ProviderError(self.name, ErrorCategory.UNKNOWN, retryable=False) from None

    async def close(self) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()

    def _raise_for_status(self, response: httpx.Response) -> None:
        status = response.status_code
        if 200 <= status < 300:
            return
        if status in {401, 403}:
            category = ErrorCategory.AUTHENTICATION
        elif status == 429:
            category = ErrorCategory.RATE_LIMIT
        elif status in {408, 504}:
            category = ErrorCategory.TIMEOUT
        elif status >= 500:
            category = ErrorCategory.SERVICE_UNAVAILABLE
        elif status in {404, 422}:
            category = ErrorCategory.UNSUPPORTED_CAPABILITY
        else:
            category = ErrorCategory.INVALID_REQUEST
        raise ProviderError(self.name, category)


def _optional_token_count(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int) and value >= 0:
        return value
    return None

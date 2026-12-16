from __future__ import annotations

import json
import logging
import time
from typing import Any

import httpx
from pydantic import SecretStr

from app.core.config import ProviderName
from app.services.llm.base import LLMRequest, LLMResponse
from app.services.llm.errors import ErrorCategory, ProviderError
from app.services.llm.schema import strict_json_schema

DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
FALLBACK_MODEL = "gemini-flash-latest"

logger = logging.getLogger(__name__)


class GeminiProvider:
    """Google Gemini generateContent REST adapter (no SDK dependency)."""

    name: ProviderName = "gemini"

    def __init__(
        self,
        *,
        api_key: SecretStr,
        model: str,
        timeout_seconds: float,
        base_url: str = "",
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_key = api_key
        # Google retires model names for new keys (gemini-2.5-flash now 404s),
        # so an empty or retired name falls back to the rolling alias.
        self.model_name = model.strip() or FALLBACK_MODEL
        self._timeout_seconds = timeout_seconds
        self._base_url = base_url.strip().rstrip("/") or DEFAULT_BASE_URL
        self._client = client
        self._owns_client = client is None

    @property
    def configured(self) -> bool:
        return bool(self._api_key.get_secret_value().strip() and self.model_name)

    @property
    def _model_url(self) -> str:
        return f"{self._base_url}/models/{self.model_name}"

    @property
    def _endpoint(self) -> str:
        return f"{self._base_url}/models/{self.model_name}:generateContent"

    def _headers(self) -> dict[str, str]:
        return {
            "x-goog-api-key": self._api_key.get_secret_value().strip(),
            "content-type": "application/json",
        }

    def _get_client(self) -> httpx.AsyncClient:
        if not self.configured:
            raise ProviderError(self.name, ErrorCategory.NOT_CONFIGURED)
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=self._timeout_seconds)
        return self._client

    def _body(self, request: LLMRequest) -> dict[str, Any]:
        contents: list[dict[str, Any]] = []
        system_parts: list[str] = []
        for message in request.messages:
            if message.role == "system":
                system_parts.append(message.content)
                continue
            role = "model" if message.role == "assistant" else "user"
            contents.append({"role": role, "parts": [{"text": message.content}]})
        if not contents:
            contents = [{"role": "user", "parts": [{"text": "Continue."}]}]
        generation_config: dict[str, Any] = {"maxOutputTokens": request.max_output_tokens}
        if request.response_schema is not None:
            generation_config["responseMimeType"] = "application/json"
            schema = strict_json_schema(request.response_schema, self.name)
            system_parts.append(
                "Respond ONLY with a JSON object that validates against this JSON Schema: "
                + json.dumps(schema)
            )
        body: dict[str, Any] = {
            "contents": contents,
            "generationConfig": generation_config,
        }
        if system_parts:
            body["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_parts)}]}
        return body

    async def generate(self, request: LLMRequest) -> LLMResponse:
        client = self._get_client()
        started = time.perf_counter()
        try:
            response = await client.post(
                self._endpoint,
                headers=self._headers(),
                json=self._body(request),
            )
            if response.status_code == 404 and self.model_name != FALLBACK_MODEL:
                logger.warning(
                    "gemini_model_unavailable_using_fallback",
                    extra={"model": self.model_name, "fallback_model": FALLBACK_MODEL},
                )
                self.model_name = FALLBACK_MODEL
                response = await client.post(
                    self._endpoint,
                    headers=self._headers(),
                    json=self._body(request),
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
            candidates = payload.get("candidates")
            candidate = candidates[0] if isinstance(candidates, list) and candidates else None
            parts = (
                candidate.get("content", {}).get("parts") if isinstance(candidate, dict) else None
            )
            content = (
                "".join(part.get("text", "") for part in parts if isinstance(part, dict))
                if isinstance(parts, list)
                else None
            )
        except (IndexError, KeyError, TypeError):
            content = None
        if not isinstance(content, str) or not content.strip():
            raise ProviderError(self.name, ErrorCategory.MALFORMED_RESPONSE)
        usage = payload.get("usageMetadata")
        usage = usage if isinstance(usage, dict) else {}
        return LLMResponse(
            content=content,
            provider=self.name,
            model=self.model_name,
            duration_ms=(time.perf_counter() - started) * 1000,
            fallback_used=False,
            request_id=request.request_id,
            input_tokens=_optional_token_count(usage.get("promptTokenCount")),
            output_tokens=_optional_token_count(usage.get("candidatesTokenCount")),
        )

    async def check_connection(self) -> None:
        client = self._get_client()
        try:
            # Probe the configured model itself: listing models succeeds even
            # when the configured one is retired and every generation 404s.
            response = await client.get(self._model_url, headers=self._headers())
            if response.status_code == 404 and self.model_name != FALLBACK_MODEL:
                self.model_name = FALLBACK_MODEL
                response = await client.get(self._model_url, headers=self._headers())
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

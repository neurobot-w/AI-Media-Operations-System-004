"""Anthropic Claude Messages API adapter (no SDK dependency).

Configured by ``ANTHROPIC_API_KEY`` alone: the model defaults to the current Sonnet, and
when Anthropic retires a model name (404) the adapter asks the models list for the newest
Sonnet and carries on, so a key added later keeps working without a code change.
"""

from __future__ import annotations

import base64
import json
import logging
import re
import time
from typing import Any

import httpx
from pydantic import SecretStr

from app.core.config import ProviderName
from app.services.llm.base import LLMRequest, LLMResponse
from app.services.llm.errors import ErrorCategory, ProviderError
from app.services.llm.schema import strict_json_schema

DEFAULT_BASE_URL = "https://api.anthropic.com/v1"
DEFAULT_MODEL = "claude-sonnet-4-5"
API_VERSION = "2023-06-01"
_FENCE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", re.I)

logger = logging.getLogger(__name__)


class AnthropicProvider:
    name: ProviderName = "anthropic"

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
        self.model_name = model.strip() or DEFAULT_MODEL
        self._timeout_seconds = timeout_seconds
        self._base_url = base_url.strip().rstrip("/") or DEFAULT_BASE_URL
        self._client = client
        self._owns_client = client is None

    @property
    def configured(self) -> bool:
        return bool(self._api_key.get_secret_value().strip() and self.model_name)

    def _headers(self) -> dict[str, str]:
        return {
            "x-api-key": self._api_key.get_secret_value().strip(),
            "anthropic-version": API_VERSION,
            "content-type": "application/json",
        }

    def _get_client(self) -> httpx.AsyncClient:
        if not self.configured:
            raise ProviderError(self.name, ErrorCategory.NOT_CONFIGURED)
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=self._timeout_seconds)
        return self._client

    def _body(self, request: LLMRequest) -> dict[str, Any]:
        system: list[str] = []
        messages: list[dict[str, Any]] = []
        for message in request.messages:
            if message.role == "system":
                system.append(message.content)
            else:
                messages.append({"role": message.role, "content": message.content})
        if not messages or messages[0]["role"] != "user":
            messages.insert(0, {"role": "user", "content": "Continue."})
        if request.images:
            last = next(m for m in reversed(messages) if m["role"] == "user")
            last["content"] = [
                *(
                    {"type": "image", "source": {
                        "type": "base64", "media_type": "image/jpeg",
                        "data": base64.b64encode(image).decode(),
                    }}
                    for image in request.images
                ),
                {"type": "text", "text": str(last["content"])},
            ]  # fmt: skip
        if request.response_schema is not None:
            schema = strict_json_schema(request.response_schema, self.name)
            system.append(
                "Respond ONLY with one JSON object, no prose and no code fence, that "
                "validates against this JSON Schema: " + json.dumps(schema)
            )
        body: dict[str, Any] = {
            "model": self.model_name,
            "max_tokens": request.max_output_tokens,
            "messages": messages,
        }
        if system:
            body["system"] = "\n\n".join(system)
        return body

    async def _newest_sonnet(self, client: httpx.AsyncClient) -> str | None:
        try:
            response = await client.get(f"{self._base_url}/models", headers=self._headers())
            models = [str(m.get("id")) for m in response.json().get("data", [])]
        except (httpx.HTTPError, ValueError, AttributeError):
            return None
        return next((m for m in models if "sonnet" in m), models[0] if models else None)

    async def generate(self, request: LLMRequest) -> LLMResponse:
        client = self._get_client()
        started = time.perf_counter()
        try:
            response = await client.post(
                f"{self._base_url}/messages", headers=self._headers(), json=self._body(request)
            )
            if response.status_code == 404:
                newer = await self._newest_sonnet(client)
                if newer and newer != self.model_name:
                    logger.warning(
                        "anthropic_model_unavailable",
                        extra={"model": self.model_name, "using": newer},
                    )
                    self.model_name = newer
                    response = await client.post(
                        f"{self._base_url}/messages",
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
        except (ValueError, TypeError):
            raise ProviderError(self.name, ErrorCategory.MALFORMED_RESPONSE) from None
        except httpx.HTTPError:
            raise ProviderError(self.name, ErrorCategory.UNKNOWN, retryable=False) from None
        blocks = payload.get("content") if isinstance(payload, dict) else None
        content = (
            "".join(
                str(b.get("text", ""))
                for b in blocks
                if isinstance(b, dict) and b.get("type") == "text"
            )
            if isinstance(blocks, list)
            else ""
        )
        if request.response_schema is not None:
            content = _FENCE.sub("", content).strip()
        if not content.strip():
            raise ProviderError(self.name, ErrorCategory.MALFORMED_RESPONSE)
        usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
        return LLMResponse(
            content=content,
            provider=self.name,
            model=self.model_name,
            duration_ms=(time.perf_counter() - started) * 1000,
            fallback_used=False,
            request_id=request.request_id,
            input_tokens=_tokens(usage.get("input_tokens")),
            output_tokens=_tokens(usage.get("output_tokens")),
        )

    def _raise_for_status(self, response: httpx.Response) -> None:
        status = response.status_code
        if status < 400:
            return
        if status in {401, 403}:
            raise ProviderError(self.name, ErrorCategory.AUTHENTICATION)
        if status == 429:
            raise ProviderError(self.name, ErrorCategory.RATE_LIMIT)
        if status in {408, 504}:
            raise ProviderError(self.name, ErrorCategory.TIMEOUT)
        if status in {500, 502, 503, 529}:
            raise ProviderError(self.name, ErrorCategory.SERVICE_UNAVAILABLE)
        raise ProviderError(self.name, ErrorCategory.INVALID_REQUEST)

    async def check_connection(self) -> None:
        client = self._get_client()
        try:
            response = await client.get(f"{self._base_url}/models", headers=self._headers())
        except httpx.TimeoutException:
            raise ProviderError(self.name, ErrorCategory.TIMEOUT) from None
        except httpx.HTTPError:
            raise ProviderError(self.name, ErrorCategory.NETWORK) from None
        self._raise_for_status(response)

    async def close(self) -> None:
        if self._client is not None and self._owns_client:
            await self._client.aclose()
            self._client = None


def _tokens(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None

from __future__ import annotations

import asyncio
import logging
from typing import Any

from openai import (
    APIConnectionError,
    APITimeoutError,
    AsyncOpenAI,
    AuthenticationError,
    RateLimitError,
)
from pydantic import SecretStr

from app.connectors.base import ConnectorError, UsageRecorder

logger = logging.getLogger(__name__)


class OpenAIEmbeddingProvider:
    """Optional embedding capability behind an application-level protocol."""

    name = "openai_embeddings"

    def __init__(
        self,
        *,
        api_key: SecretStr,
        model: str,
        base_url: str = "",
        timeout_seconds: float = 30,
        usage_recorder: UsageRecorder | None = None,
        client: Any | None = None,
    ) -> None:
        self._api_key = api_key
        self.model_name = model.strip()
        self.base_url = base_url.strip() or None
        self.timeout_seconds = timeout_seconds
        self.usage_recorder = usage_recorder
        self._client = client
        self._owns_client = client is None

    @property
    def configured(self) -> bool:
        return bool(self._api_key.get_secret_value().strip() and self.model_name)

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not self.configured:
            raise ConnectorError(
                self.name,
                "not_configured",
                safe_message=(
                    "Semantic duplicate embeddings are not configured; "
                    "lexical matching remains enabled."
                ),
            )
        cleaned = [text[:8000] for text in texts if text.strip()]
        if not cleaned:
            return []
        if len(cleaned) > 128:
            raise ConnectorError(
                self.name,
                "batch_limit",
                safe_message="An embedding batch exceeded the configured safety limit.",
            )
        client = self._get_client()
        try:
            response = await client.embeddings.create(
                model=self.model_name,
                input=cleaned,
                encoding_format="float",
            )
        except (AuthenticationError, RateLimitError, APITimeoutError, APIConnectionError):
            await self._record_usage("provider_error", None)
            raise ConnectorError(self.name, "provider_error", retryable=True) from None
        except Exception as exc:
            await self._record_usage("unknown_error", None)
            logger.warning("embedding_request_failed", extra={"exception_type": type(exc).__name__})
            raise ConnectorError(
                self.name, "unknown", safe_message="The embedding provider request failed."
            ) from None
        data = getattr(response, "data", None)
        if not isinstance(data, list) or len(data) != len(cleaned):
            await self._record_usage("malformed_response", None)
            raise ConnectorError(self.name, "malformed_response")
        vectors: list[list[float]] = []
        try:
            for item in sorted(data, key=lambda value: int(getattr(value, "index", 0))):
                embedding = getattr(item, "embedding", None)
                if (
                    not isinstance(embedding, list)
                    or not embedding
                    or any(not isinstance(v, (int, float)) for v in embedding)
                ):
                    raise ValueError("invalid vector")
                vectors.append([float(value) for value in embedding])
        except (TypeError, ValueError):
            await self._record_usage("malformed_response", None)
            raise ConnectorError(self.name, "malformed_response") from None
        usage = getattr(response, "usage", None)
        input_tokens = getattr(usage, "prompt_tokens", None) or getattr(usage, "total_tokens", None)
        await self._record_usage("success", input_tokens if isinstance(input_tokens, int) else None)
        return vectors

    def _get_client(self) -> Any:
        if self._client is None:
            self._client = AsyncOpenAI(
                api_key=self._api_key.get_secret_value(),
                base_url=self.base_url,
                timeout=self.timeout_seconds,
                max_retries=0,
            )
        return self._client

    async def _record_usage(self, outcome: str, input_tokens: int | None) -> None:
        if self.usage_recorder is None:
            return
        try:
            await self.usage_recorder(
                provider=self.name,
                operation="embeddings.create",
                outcome=outcome,
                input_tokens=input_tokens,
                usage_metadata={"model": self.model_name},
            )
        except Exception as exc:
            logger.warning(
                "embedding_usage_record_failed", extra={"exception_type": type(exc).__name__}
            )

    async def close(self) -> None:
        if self._owns_client and self._client is not None:
            result = self._client.close()
            if asyncio.iscoroutine(result):
                await result

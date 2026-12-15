from __future__ import annotations

import base64
import binascii
from dataclasses import dataclass
from typing import Any, Protocol, cast

from openai import AsyncOpenAI
from pydantic import SecretStr


class ImageProviderError(RuntimeError):
    pass


class ImageProviderNotConfigured(ImageProviderError):
    pass


@dataclass(frozen=True, slots=True)
class GeneratedImage:
    content: bytes
    content_type: str
    provider: str
    model: str
    estimated_cost_usd: float | None = None
    actual_cost_usd: float | None = None
    cost_source: str = "not_returned"


class ImageGenerationProvider(Protocol):
    name: str
    model: str

    @property
    def configured(self) -> bool: ...

    async def generate(
        self,
        *,
        prompt: str,
        size: str,
        quality: str,
        output_format: str = "png",
    ) -> GeneratedImage: ...

    async def close(self) -> None: ...


class OpenAIImageGenerationProvider:
    """Optional OpenAI Images API adapter with a separate key and configurable model."""

    name = "openai_images"

    def __init__(
        self,
        *,
        api_key: SecretStr,
        model: str,
        enabled: bool,
        timeout_seconds: float = 120,
        max_response_bytes: int = 20_000_000,
    ) -> None:
        self.model = model.strip()
        self.enabled = enabled
        self.timeout_seconds = timeout_seconds
        self.max_response_bytes = max_response_bytes
        self._api_key = api_key
        key = api_key.get_secret_value().strip()
        self._client = (
            AsyncOpenAI(api_key=key, timeout=timeout_seconds) if key and enabled else None
        )

    @property
    def configured(self) -> bool:
        return bool(
            self.enabled
            and self._api_key.get_secret_value().strip()
            and self.model
            and self._client is not None
        )

    async def generate(
        self,
        *,
        prompt: str,
        size: str,
        quality: str,
        output_format: str = "png",
    ) -> GeneratedImage:
        if not self.configured or self._client is None:
            raise ImageProviderNotConfigured(
                "Image generation requires the visual provider to be enabled, a separate API key, "
                "and a configured image model ID."
            )
        if output_format not in {"png", "jpeg", "webp"}:
            raise ValueError("The requested image output format is unsupported.")
        if len(prompt) > 6000:
            raise ValueError("The compiled visual prompt exceeds the configured length limit.")
        try:
            generate_images = cast(Any, self._client.images.generate)
            response = await generate_images(
                model=self.model,
                prompt=prompt,
                size=size,
                quality=quality,
                n=1,
                output_format=output_format,
                response_format="b64_json",
                timeout=self.timeout_seconds,
            )
        except Exception as exc:
            raise ImageProviderError(
                f"The configured image provider failed ({type(exc).__name__})."
            ) from None
        data = getattr(response, "data", None)
        first = data[0] if isinstance(data, list) and data else None
        encoded = getattr(first, "b64_json", None) if first is not None else None
        if not isinstance(encoded, str) or not encoded:
            raise ImageProviderError("The provider did not return an inline image payload.")
        try:
            content = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError):
            raise ImageProviderError(
                "The provider returned an invalid base64 image payload."
            ) from None
        if not content or len(content) > self.max_response_bytes:
            raise ImageProviderError(
                "The provider image payload is empty or exceeds the size limit."
            )
        return GeneratedImage(
            content=content,
            content_type=f"image/{'jpeg' if output_format == 'jpeg' else output_format}",
            provider=self.name,
            model=self.model,
        )

    async def close(self) -> None:
        if self._client is not None:
            await self._client.close()

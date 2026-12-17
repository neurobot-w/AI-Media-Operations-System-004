from __future__ import annotations

import base64
import binascii
from dataclasses import dataclass
from typing import Any, Protocol, cast

import httpx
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


class GeminiImageGenerationProvider:
    """Google Gemini image generation, using the same key as the rest of the system."""

    name = "gemini_images"

    def __init__(
        self,
        *,
        api_key: SecretStr,
        model: str,
        base_url: str = "https://generativelanguage.googleapis.com/v1beta",
        timeout_seconds: float = 120,
        max_response_bytes: int = 20_000_000,
        transport: Any | None = None,
    ) -> None:
        self.model = model.strip()
        self.max_response_bytes = max_response_bytes
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(timeout_seconds), transport=transport
        )

    @property
    def configured(self) -> bool:
        return bool(self._api_key.get_secret_value().strip() and self.model)

    async def generate(
        self,
        *,
        prompt: str,
        size: str,
        quality: str,
        output_format: str = "png",
    ) -> GeneratedImage:
        if not self.configured:
            raise ImageProviderNotConfigured(
                "Gemini image generation needs GEMINI_API_KEY to be set."
            )
        if len(prompt) > 6000:
            raise ValueError("The compiled visual prompt exceeds the configured length limit.")
        width, _, height = size.partition("x")
        wide = width.isdigit() and height.isdigit() and int(width) > int(height)
        try:
            response = await self._client.post(
                f"{self._base_url}/models/{self.model}:generateContent",
                headers={"x-goog-api-key": self._api_key.get_secret_value().strip()},
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {
                        "responseModalities": ["IMAGE"],
                        "imageConfig": {"aspectRatio": "16:9" if wide else "1:1"},
                    },
                },
            )
        except httpx.HTTPError as exc:
            raise ImageProviderError(
                f"Gemini image generation could not be reached ({type(exc).__name__})."
            ) from None
        if response.status_code == 429:
            raise ImageProviderError(
                "Gemini refused the image: this key's plan has no image quota. Image models "
                "are not on Gemini's free tier, so billing has to be enabled in Google AI Studio."
            )
        if response.status_code >= 400:
            raise ImageProviderError(
                f"Gemini image generation failed with HTTP {response.status_code}."
            )
        try:
            parts = response.json()["candidates"][0]["content"]["parts"]
        except (ValueError, KeyError, IndexError, TypeError):
            raise ImageProviderError("Gemini returned no image for this prompt.") from None
        inline = next(
            (
                part.get("inlineData") or part.get("inline_data")
                for part in parts
                if isinstance(part, dict) and (part.get("inlineData") or part.get("inline_data"))
            ),
            None,
        )
        if not isinstance(inline, dict) or not inline.get("data"):
            raise ImageProviderError("Gemini returned no image for this prompt.")
        try:
            content = base64.b64decode(str(inline["data"]), validate=True)
        except (binascii.Error, ValueError):
            raise ImageProviderError("Gemini returned an unreadable image.") from None
        if not content or len(content) > self.max_response_bytes:
            raise ImageProviderError("The Gemini image is empty or exceeds the size limit.")
        mime = str(inline.get("mimeType") or inline.get("mime_type") or "image/png")
        return GeneratedImage(
            content=content, content_type=mime, provider=self.name, model=self.model
        )

    async def close(self) -> None:
        await self._client.aclose()

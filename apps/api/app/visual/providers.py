from __future__ import annotations

import asyncio
import base64
import binascii
import re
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


def _dimensions(size: str, default: tuple[int, int] = (1280, 720)) -> tuple[int, int]:
    try:
        width, height = (int(part) for part in size.lower().split("x", 1))
    except ValueError:
        return default
    return (width, height) if width > 0 and height > 0 else default


def _looks_like_image(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG"):
        return "image/png"
    if data.startswith(b"\xff\xd8"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


class PollinationsImageProvider:
    """Pollinations: free image generation over a plain URL, with no key or account."""

    name = "pollinations"
    model = "pollinations-default"

    def __init__(
        self,
        *,
        base_url: str = "https://image.pollinations.ai",
        timeout_seconds: int = 90,
        max_response_bytes: int = 12_000_000,
        transport: httpx.AsyncBaseTransport | None = None,
        max_wait_seconds: float = 100.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.max_response_bytes = max_response_bytes
        self.max_wait_seconds = max_wait_seconds
        self._client = httpx.AsyncClient(
            timeout=timeout_seconds, transport=transport, follow_redirects=True
        )
        # The free tier makes one picture every 45 seconds per network: take turns.
        self._turn = asyncio.Lock()

    @property
    def configured(self) -> bool:
        return True

    async def generate(
        self, *, prompt: str, size: str, quality: str, output_format: str = "png"
    ) -> GeneratedImage:
        from urllib.parse import quote

        width, height = _dimensions(size)
        url = f"{self.base_url}/prompt/{quote(prompt[:1500], safe='')}"
        waited = 0.0
        async with self._turn:
            while True:
                try:
                    response = await self._client.get(
                        url, params={"width": width, "height": height, "nologo": "true"}
                    )
                except httpx.HTTPError as exc:
                    raise ImageProviderError(f"Pollinations could not be reached ({exc}).") from exc
                # 402 FREE_LIMIT / 429: the free tier asks to come back in a few seconds.
                if response.status_code not in {402, 429}:
                    break
                found = re.search(r"[Rr]etry after (\d+)\s*s", response.text[:600])
                pause = float(found.group(1)) + 1.0 if found else 46.0
                if waited + pause > self.max_wait_seconds:
                    break
                waited += pause
                await asyncio.sleep(pause)
        content_type = _looks_like_image(response.content)
        if response.status_code != 200 or content_type is None:
            raise ImageProviderError(
                f"Pollinations did not return a picture (HTTP {response.status_code})."
            )
        if len(response.content) > self.max_response_bytes:
            raise ImageProviderError("Pollinations returned a picture that is too large.")
        return GeneratedImage(
            content=response.content,
            content_type=content_type,
            provider=self.name,
            model=self.model,
            estimated_cost_usd=0.0,
            cost_source="free_service",
        )

    async def close(self) -> None:
        await self._client.aclose()


class AIHordeImageProvider:
    """AI Horde: volunteer-run Stable Diffusion, usable anonymously (slow, but free)."""

    name = "ai_horde"
    model = "ai-horde-community"

    def __init__(
        self,
        *,
        base_url: str = "https://aihorde.net/api/v2",
        api_key: str = "0000000000",
        timeout_seconds: int = 240,
        poll_seconds: float = 5.0,
        max_response_bytes: int = 12_000_000,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.poll_seconds = poll_seconds
        self.max_response_bytes = max_response_bytes
        self._client = httpx.AsyncClient(
            timeout=30,
            transport=transport,
            follow_redirects=True,
            headers={"apikey": api_key, "Client-Agent": "ai-media-operations:1:railway"},
        )

    @property
    def configured(self) -> bool:
        return True

    async def generate(
        self, *, prompt: str, size: str, quality: str, output_format: str = "png"
    ) -> GeneratedImage:
        import asyncio

        width, height = _dimensions(size)
        # Anonymous requests are limited to small pictures; keep the shape, cap the area.
        scale = min(1.0, (576 * 576 / (width * height)) ** 0.5)
        width = max(int(width * scale) // 64 * 64, 256)
        height = max(int(height * scale) // 64 * 64, 256)
        body = {
            "prompt": prompt[:1000],
            "params": {"width": width, "height": height, "steps": 20, "n": 1},
            "r2": True,
            "nsfw": False,
        }
        try:
            queued = await self._client.post(f"{self.base_url}/generate/async", json=body)
            job_id = queued.json().get("id") if queued.status_code < 300 else None
            if not job_id:
                raise ImageProviderError(
                    f"AI Horde did not accept the request (HTTP {queued.status_code})."
                )
            waited = 0.0
            while waited < self.timeout_seconds:
                await asyncio.sleep(self.poll_seconds)
                waited += max(self.poll_seconds, 0.01)
                check = (await self._client.get(f"{self.base_url}/generate/check/{job_id}")).json()
                if check.get("faulted") or check.get("is_possible") is False:
                    raise ImageProviderError("AI Horde could not make this picture.")
                if check.get("done"):
                    break
            else:
                raise ImageProviderError("AI Horde took too long; its free queue is busy.")
            status = (await self._client.get(f"{self.base_url}/generate/status/{job_id}")).json()
            generations = status.get("generations") or []
            image = str(generations[0].get("img") or "") if generations else ""
            if image.startswith("http"):
                content = (await self._client.get(image)).content
            else:
                content = base64.b64decode(image) if image else b""
        except (httpx.HTTPError, ValueError, binascii.Error) as exc:
            raise ImageProviderError(f"AI Horde failed ({type(exc).__name__}).") from exc
        content_type = _looks_like_image(content)
        if content_type is None or len(content) > self.max_response_bytes:
            raise ImageProviderError("AI Horde did not return a usable picture.")
        return GeneratedImage(
            content=content,
            content_type=content_type,
            provider=self.name,
            model=self.model,
            estimated_cost_usd=0.0,
            cost_source="free_service",
        )

    async def close(self) -> None:
        await self._client.aclose()


class FallbackImageProvider:
    """Tries each image generator in turn, so one being down never stops production.

    The paid or keyed generator (Gemini, OpenAI) goes first when it is set up; the free,
    keyless ones follow. ``name`` and ``model`` report whichever one made the last
    picture, so every stored picture is credited to the service that really produced it.
    """

    def __init__(self, providers: list[ImageGenerationProvider]) -> None:
        self.providers = [provider for provider in providers if provider is not None]
        usable = [provider for provider in self.providers if provider.configured]
        first = (usable or self.providers)[0]
        self.name = first.name
        self.model = first.model
        self.attempts: list[str] = []

    @property
    def configured(self) -> bool:
        return any(provider.configured for provider in self.providers)

    async def generate(
        self, *, prompt: str, size: str, quality: str, output_format: str = "png"
    ) -> GeneratedImage:
        failures: list[str] = []
        for provider in self.providers:
            if not provider.configured:
                continue
            try:
                image = await provider.generate(
                    prompt=prompt, size=size, quality=quality, output_format=output_format
                )
            except ImageProviderError as exc:
                failures.append(f"{provider.name}: {exc}")
                continue
            self.name, self.model = image.provider, image.model
            self.attempts = failures
            return image
        self.attempts = failures
        if not failures:
            raise ImageProviderNotConfigured("No image generator is set up.")
        raise ImageProviderError("Every image generator failed. " + " | ".join(failures)[:600])

    async def close(self) -> None:
        for provider in self.providers:
            await provider.close()

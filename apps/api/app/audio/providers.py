from __future__ import annotations

import array
import asyncio
import base64
import binascii
import contextlib
import importlib.util
import io
import json
import math
import os
import re
import struct
import sys
import tempfile
import threading
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol
from urllib.parse import quote, urlsplit

import httpx
from openai import AsyncOpenAI

from app.core.config import Settings

OPENAI_TTS_VOICES = (
    "alloy",
    "ash",
    "ballad",
    "coral",
    "echo",
    "fable",
    "marin",
    "onyx",
    "nova",
    "sage",
    "shimmer",
    "verse",
    "cedar",
)


class AudioProviderError(RuntimeError):
    def __init__(self, message: str, *, category: str = "provider_error", retryable: bool = False):
        super().__init__(message)
        self.category = category
        self.retryable = retryable


class AudioProviderNotConfigured(AudioProviderError):
    def __init__(self, message: str):
        super().__init__(message, category="provider_not_configured")


@dataclass(frozen=True, slots=True)
class GeneratedAudio:
    content: bytes
    content_type: str
    provider: str
    model_id: str
    usage: dict[str, Any] = field(default_factory=dict)
    alignment: list[dict[str, Any]] = field(default_factory=list)
    actual_cost_usd: float | None = None
    cost_source: str = "not_reported"
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def extension(self) -> str:
        return {
            "audio/wav": "wav",
            "audio/x-wav": "wav",
            "audio/mpeg": "mp3",
            "audio/mp3": "mp3",
            "audio/ogg": "ogg",
            "audio/flac": "flac",
            "audio/aac": "aac",
            "audio/opus": "opus",
            "audio/pcm": "pcm",
        }.get(self.content_type.split(";", 1)[0].casefold(), "bin")


class TTSProvider(Protocol):
    name: str
    model_id: str
    configured: bool
    is_live_provider: bool
    capabilities: dict[str, bool]

    async def synthesize(
        self,
        *,
        text: str,
        voice_id: str,
        model_id: str,
        language: str,
        parameters: dict[str, Any],
        instructions: str = "",
        include_timestamps: bool = False,
    ) -> GeneratedAudio: ...

    async def list_voices(self, *, language: str = "en") -> list[dict[str, Any]]: ...

    async def close(self) -> None: ...


def _safe_provider_base_url(value: str) -> bool:
    parsed = urlsplit(value.rstrip("/"))
    hostname = parsed.hostname or ""
    local_http = parsed.scheme == "http" and hostname in {"localhost", "127.0.0.1"}
    # Plain HTTP is also acceptable across isolated container/private networks
    # (Compose single-label service names, *.internal hosts such as
    # host.docker.internal or Railway's <service>.railway.internal) where
    # Bearer credentials never leave the host. Public plain-HTTP hosts stay
    # rejected so keys cannot leak over the open internet.
    internal_http = (
        parsed.scheme == "http"
        and bool(hostname)
        and ("." not in hostname or hostname.endswith(".internal"))
    )
    safe_https = parsed.scheme == "https" and bool(hostname)
    return bool(
        (safe_https or local_http or internal_http)
        and not parsed.username
        and not parsed.password
        and not parsed.query
        and not parsed.fragment
    )


def _http_error(provider: str, status_code: int, operation: str) -> AudioProviderError:
    retryable = status_code == 429 or status_code >= 500
    category = (
        "rate_limited"
        if status_code == 429
        else ("provider_unavailable" if retryable else "provider_request_failed")
    )
    return AudioProviderError(
        f"{provider} {operation} failed with HTTP {status_code}.",
        category=category,
        retryable=retryable,
    )


async def _read_limited_response(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    max_bytes: int,
    **kwargs: Any,
) -> tuple[httpx.Response, bytes]:
    async with client.stream(method, url, **kwargs) as response:
        if response.status_code != 200:
            await response.aread()
            return response, b""
        declared = response.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > max_bytes:
            raise AudioProviderError(
                "Provider response exceeded the configured size limit.", category="output_too_large"
            )
        chunks: list[bytes] = []
        size = 0
        async for chunk in response.aiter_bytes():
            size += len(chunk)
            if size > max_bytes:
                raise AudioProviderError(
                    "Provider response exceeded the configured size limit.",
                    category="output_too_large",
                )
            chunks.append(chunk)
        return response, b"".join(chunks)


class OpenAITTSProvider:
    """OpenAI speech adapter using its separately configured TTS credential."""

    name = "openai"
    is_live_provider = True
    capabilities = {
        "tts": True,
        "long_form_speech": False,
        "voice_selection": True,
        "voice_cloning": False,
        "pronunciation_dictionary": False,
        "streaming": True,
        "timestamps": False,
        "music": False,
        "music_stems": False,
        "sound_effects": False,
        "wav_output": True,
        "mp3_output": True,
        "voice_consistency_controls": True,
    }

    def __init__(self, settings: Settings) -> None:
        self.model_id = settings.audio_openai_tts_model.strip()
        self.timeout_seconds = settings.audio_openai_tts_timeout_seconds
        self.max_response_bytes = settings.audio_openai_tts_max_response_bytes
        key = settings.audio_openai_tts_api_key.get_secret_value().strip()
        self._client = (
            AsyncOpenAI(api_key=key, timeout=self.timeout_seconds)
            if settings.audio_openai_tts_enabled and key and self.model_id
            else None
        )
        self.configured = self._client is not None

    async def list_voices(self, *, language: str = "en") -> list[dict[str, Any]]:
        return [
            {
                "provider": self.name,
                "voice_id": voice,
                "name": voice.replace("_", " ").title(),
                "language": language,
                "accent": "provider-defined; audition required",
                "metadata_source": "OpenAI Python SDK speech voice enum",
                "preview_available": self.configured,
            }
            for voice in OPENAI_TTS_VOICES
        ]

    async def synthesize(
        self,
        *,
        text: str,
        voice_id: str,
        model_id: str,
        language: str,
        parameters: dict[str, Any],
        instructions: str = "",
        include_timestamps: bool = False,
    ) -> GeneratedAudio:
        del language, include_timestamps
        if not self.configured or self._client is None:
            raise AudioProviderNotConfigured(
                "OpenAI TTS requires AUDIO_OPENAI_TTS_ENABLED, "
                "AUDIO_OPENAI_TTS_API_KEY, and AUDIO_OPENAI_TTS_MODEL."
            )
        if voice_id not in OPENAI_TTS_VOICES:
            raise AudioProviderError(
                "The selected voice is not in the configured OpenAI speech voice set."
            )
        speed = float(parameters.get("speed", 1.0))
        if not math.isfinite(speed) or not 0.25 <= speed <= 4.0:
            raise ValueError("OpenAI speech speed must be between 0.25 and 4.0.")
        response_format = str(parameters.get("response_format", "wav")).casefold()
        if response_format not in {"wav", "mp3", "opus", "aac", "flac", "pcm"}:
            raise ValueError(
                "OpenAI speech response format must be wav, mp3, opus, aac, flac, or pcm."
            )
        active_model = model_id.strip() or self.model_id
        request: dict[str, Any] = {
            "input": text,
            "model": active_model,
            "voice": voice_id,
            "response_format": response_format,
            "speed": speed,
        }
        if instructions and active_model.startswith("gpt-4o-mini-tts"):
            request["instructions"] = instructions[:1000]
        try:
            response = await self._client.audio.speech.create(**request)
            content = response.content
        except Exception as exc:
            status_code = getattr(exc, "status_code", None)
            retryable = status_code == 429 or (isinstance(status_code, int) and status_code >= 500)
            category = (
                "rate_limited"
                if status_code == 429
                else ("provider_unavailable" if retryable else "provider_request_failed")
            )
            raise AudioProviderError(
                f"OpenAI speech generation failed ({type(exc).__name__}).",
                category=category,
                retryable=retryable,
            ) from None
        if not isinstance(content, bytes) or not content:
            raise AudioProviderError(
                "OpenAI returned an empty audio response.", category="invalid_audio"
            )
        if len(content) > self.max_response_bytes:
            raise AudioProviderError(
                "OpenAI audio exceeded the configured response size limit.",
                category="output_too_large",
            )
        content_type = {
            "wav": "audio/wav",
            "mp3": "audio/mpeg",
            "opus": "audio/opus",
            "aac": "audio/aac",
            "flac": "audio/flac",
            "pcm": "audio/pcm",
        }[response_format]
        return GeneratedAudio(
            content=content,
            content_type=content_type,
            provider=self.name,
            model_id=active_model,
            usage={"characters": len(text), "reported_usage": "not_returned_by_speech_response"},
            metadata={
                "voice_id": voice_id,
                "speed": speed,
                "instructions_applied": bool(request.get("instructions")),
            },
        )

    async def close(self) -> None:
        if self._client is not None:
            await self._client.close()


class ElevenLabsTTSProvider:
    """ElevenLabs speech adapter aligned to the inspected v2 SDK endpoint shapes."""

    name = "elevenlabs"
    is_live_provider = True
    capabilities = {
        "tts": True,
        "long_form_speech": True,
        "voice_selection": True,
        "voice_cloning": False,
        "pronunciation_dictionary": True,
        "streaming": True,
        "timestamps": True,
        "forced_alignment": True,
        "music": True,
        "music_stems": False,
        "sound_effects": True,
        "wav_output": False,
        "mp3_output": True,
        "voice_consistency_controls": True,
    }

    def __init__(self, settings: Settings) -> None:
        self.model_id = settings.audio_elevenlabs_tts_model.strip()
        self.music_model_id = settings.audio_elevenlabs_music_model.strip()
        self.sfx_model_id = settings.audio_elevenlabs_sfx_model.strip()
        self.base_url = settings.audio_elevenlabs_base_url.rstrip("/")
        self.timeout_seconds = settings.audio_request_timeout_seconds
        self.max_response_bytes = settings.audio_max_generated_bytes
        self.api_key = settings.audio_elevenlabs_api_key.get_secret_value().strip()
        parsed = urlsplit(self.base_url)
        local_http = parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1"}
        safe_https = parsed.scheme == "https" and bool(parsed.hostname)
        # An API key is an explicit opt-in: AUDIO_ELEVENLABS_ENABLED is not also required.
        self.configured = bool(
            self.api_key
            and (safe_https or local_http)
            and not parsed.username
            and not parsed.password
            and not parsed.query
            and not parsed.fragment
            and self.model_id
        )

    def _headers(self) -> dict[str, str]:
        return {"xi-api-key": self.api_key, "Accept": "application/json"}

    async def add_voice(
        self,
        *,
        name: str,
        sample: bytes,
        filename: str,
        content_type: str,
        description: str = "",
    ) -> str:
        """Create an Instant Voice Clone from the owner's consented sample."""
        if not self.configured:
            raise AudioProviderNotConfigured("ElevenLabs voice cloning is not configured.")
        if not sample:
            raise ValueError("A voice sample is required for cloning.")
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout_seconds, follow_redirects=False
            ) as client:
                response = await client.post(
                    f"{self.base_url}/v1/voices/add",
                    headers=self._headers(),
                    data={
                        "name": name[:100],
                        "description": description[:500],
                        "remove_background_noise": "true",
                    },
                    files={"files": (filename, sample, content_type or "audio/webm")},
                )
        except httpx.HTTPError as exc:
            raise AudioProviderError(
                f"ElevenLabs voice cloning failed ({type(exc).__name__}).",
                category="provider_unavailable",
                retryable=True,
            ) from None
        if response.status_code != 200:
            raise _http_error(self.name, response.status_code, "voice cloning")
        try:
            voice_id = str(response.json().get("voice_id") or "")
        except ValueError:
            voice_id = ""
        if not voice_id:
            raise AudioProviderError(
                "ElevenLabs did not return a voice ID.", category="provider_request_failed"
            )
        return voice_id

    async def list_voices(self, *, language: str = "en") -> list[dict[str, Any]]:
        del language
        if not self.configured:
            raise AudioProviderNotConfigured("ElevenLabs voice browsing is not configured.")
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout_seconds, follow_redirects=False
            ) as client:
                response = await client.get(
                    f"{self.base_url}/v2/voices",
                    params={"page_size": 100},
                    headers=self._headers(),
                )
        except httpx.HTTPError as exc:
            raise AudioProviderError(
                f"ElevenLabs voice listing failed ({type(exc).__name__}).",
                category="provider_unavailable",
                retryable=True,
            ) from None
        if response.status_code != 200:
            raise _http_error(self.name, response.status_code, "voice listing")
        if len(response.content) > 2_000_000:
            raise AudioProviderError(
                "ElevenLabs voice response exceeded the metadata size limit.",
                category="output_too_large",
            )
        payload = response.json()
        voices = payload.get("voices", []) if isinstance(payload, dict) else []
        output = []
        for voice in voices:
            if not isinstance(voice, dict):
                continue
            labels: dict[str, Any] = (
                voice["labels"] if isinstance(voice.get("labels"), dict) else {}
            )
            output.append(
                {
                    "provider": self.name,
                    "voice_id": str(voice.get("voice_id", "")),
                    "name": str(voice.get("name", "Unnamed provider voice")),
                    "language": str(labels.get("language", "provider metadata unavailable")),
                    "accent": str(labels.get("accent", "provider metadata unavailable")),
                    "category": str(voice.get("category", "")),
                    "labels": labels,
                    "preview_url": voice.get("preview_url"),
                    "preview_available": bool(voice.get("preview_url")),
                    "metadata_source": "ElevenLabs v2 voices API",
                }
            )
        return output

    async def synthesize(
        self,
        *,
        text: str,
        voice_id: str,
        model_id: str,
        language: str,
        parameters: dict[str, Any],
        instructions: str = "",
        include_timestamps: bool = False,
    ) -> GeneratedAudio:
        del instructions
        if not self.configured:
            raise AudioProviderNotConfigured("ElevenLabs TTS is not configured.")
        if not 1 <= len(text) <= 30_000:
            raise ValueError("ElevenLabs narration input must contain 1 to 30,000 characters.")
        if not voice_id.strip():
            raise ValueError("An ElevenLabs voice ID is required.")
        model = model_id.strip() or self.model_id
        voice_settings: dict[str, Any] = {}
        for key, lower, upper in (
            ("stability", 0.0, 1.0),
            ("similarity_boost", 0.0, 1.0),
            ("style", 0.0, 1.0),
            ("speed", 0.7, 1.2),
        ):
            if key in parameters:
                value = float(parameters[key])
                if not math.isfinite(value) or not lower <= value <= upper:
                    raise ValueError(f"ElevenLabs {key} must be between {lower} and {upper}.")
                voice_settings[key] = value
        if "use_speaker_boost" in parameters:
            voice_settings["use_speaker_boost"] = bool(parameters["use_speaker_boost"])
        output_format = str(parameters.get("output_format", "mp3_44100_128"))
        endpoint = f"{self.base_url}/v1/text-to-speech/{quote(voice_id, safe='')}"
        if include_timestamps:
            endpoint += "/with-timestamps"
        body: dict[str, Any] = {
            "text": text,
            "model_id": model,
            "voice_settings": voice_settings,
            "apply_text_normalization": "auto",
        }
        if language:
            body["language_code"] = language
        for key in ("previous_text", "next_text"):
            context_text = parameters.get(key)
            if isinstance(context_text, str) and context_text.strip():
                body[key] = context_text[:1000]
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout_seconds, follow_redirects=False
            ) as client:
                response, response_body = await _read_limited_response(
                    client,
                    "POST",
                    endpoint,
                    max_bytes=self.max_response_bytes,
                    params={"output_format": output_format},
                    headers={**self._headers(), "Content-Type": "application/json"},
                    json=body,
                )
        except AudioProviderError:
            raise
        except httpx.HTTPError as exc:
            raise AudioProviderError(
                f"ElevenLabs speech generation failed ({type(exc).__name__}).",
                category="provider_unavailable",
                retryable=True,
            ) from None
        if response.status_code != 200:
            raise _http_error(self.name, response.status_code, "speech generation")
        content_type = response.headers.get("content-type", "audio/mpeg").split(";", 1)[0]
        alignment: list[dict[str, Any]] = []
        if include_timestamps:
            content_type = "audio/wav" if output_format.startswith("wav") else "audio/mpeg"
            try:
                payload = json.loads(response_body)
                encoded = payload.get("audio_base64")
                content = (
                    base64.b64decode(encoded, validate=True) if isinstance(encoded, str) else b""
                )
                alignment = self._alignment_words(
                    payload.get("normalized_alignment") or payload.get("alignment")
                )
            except (ValueError, TypeError, binascii.Error):
                raise AudioProviderError(
                    "ElevenLabs timestamp response did not contain valid encoded audio.",
                    category="invalid_audio",
                ) from None
        else:
            content = response_body
        if not content:
            raise AudioProviderError("ElevenLabs returned empty audio.", category="invalid_audio")
        if len(content) > self.max_response_bytes:
            raise AudioProviderError(
                "ElevenLabs audio exceeded the configured response size limit.",
                category="output_too_large",
            )
        return GeneratedAudio(
            content=content,
            content_type=content_type,
            provider=self.name,
            model_id=model,
            usage={"characters": len(text), "reported_usage": "not_returned_by_audio_response"},
            alignment=alignment,
            metadata={
                "voice_id": voice_id,
                "output_format": output_format,
                "timestamps_returned": bool(alignment),
            },
        )

    @staticmethod
    def _alignment_words(alignment: Any) -> list[dict[str, Any]]:
        if not isinstance(alignment, dict):
            return []
        chars = alignment.get("chars") or alignment.get("characters")
        milliseconds = isinstance(alignment.get("char_start_times_ms"), list)
        starts = (
            alignment.get("char_start_times_ms")
            if milliseconds
            else alignment.get("character_start_times_seconds")
        )
        durations = alignment.get("char_durations_ms")
        ends = alignment.get("character_end_times_seconds")
        if not isinstance(chars, list) or not isinstance(starts, list):
            return []
        output: list[dict[str, Any]] = []
        current: list[str] = []
        current_start: float | None = None
        current_end = 0.0
        for index, character in enumerate(chars):
            if index >= len(starts):
                break
            start = float(starts[index])
            if milliseconds:
                start /= 1000.0
            if isinstance(ends, list) and index < len(ends):
                end = float(ends[index])
            elif milliseconds:
                duration = (
                    float(durations[index])
                    if isinstance(durations, list) and index < len(durations)
                    else 0.0
                )
                end = start + duration / 1000.0
            else:
                end = start
            char = str(character)
            if char.isspace():
                if current and current_start is not None:
                    output.append(
                        {
                            "text": "".join(current),
                            "start_seconds": current_start,
                            "end_seconds": current_end,
                        }
                    )
                    current = []
                    current_start = None
                continue
            if current_start is None:
                current_start = start
            current.append(char)
            current_end = max(start, end)
        if current and current_start is not None:
            output.append(
                {
                    "text": "".join(current),
                    "start_seconds": current_start,
                    "end_seconds": current_end,
                }
            )
        return output

    async def align_transcript(
        self, *, content: bytes, filename: str, text: str, content_type: str = "audio/wav"
    ) -> dict[str, Any]:
        if not self.configured:
            raise AudioProviderNotConfigured("ElevenLabs forced alignment is not configured.")
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout_seconds, follow_redirects=False
            ) as client:
                response = await client.post(
                    f"{self.base_url}/v1/forced-alignment",
                    headers={"xi-api-key": self.api_key},
                    data={"text": text},
                    files={"file": (filename, content, content_type)},
                )
        except httpx.HTTPError as exc:
            raise AudioProviderError(
                f"ElevenLabs forced alignment failed ({type(exc).__name__}).",
                category="provider_unavailable",
                retryable=True,
            ) from None
        if response.status_code != 200:
            raise _http_error(self.name, response.status_code, "forced alignment")
        payload = response.json()
        words = payload.get("words", []) if isinstance(payload, dict) else []
        return {
            "engine": "elevenlabs_forced_alignment",
            "granularity": "word",
            "loss": payload.get("loss") if isinstance(payload, dict) else None,
            "word_alignments": [
                {
                    "text": str(item.get("text", "")),
                    "start_seconds": float(item.get("start", 0)),
                    "end_seconds": float(item.get("end", 0)),
                    "confidence_loss": float(item.get("loss", 0)),
                }
                for item in words
                if isinstance(item, dict)
            ],
        }

    async def close(self) -> None:
        return None


class ElevenLabsMusicProvider:
    """Optional music-only adapter using the inspected ElevenLabs music endpoint."""

    name = "elevenlabs_music"
    is_live_provider = True
    capabilities = {"music": True, "instrumental": True, "stems": False, "long_form": False}

    def __init__(self, settings: Settings) -> None:
        self.enabled = (
            settings.audio_elevenlabs_enabled and settings.audio_music_provider == "elevenlabs"
        )
        self.api_key = settings.audio_elevenlabs_api_key.get_secret_value().strip()
        self.base_url = settings.audio_elevenlabs_base_url.rstrip("/")
        self.model_id = settings.audio_elevenlabs_music_model.strip()
        self.timeout_seconds = settings.audio_request_timeout_seconds
        self.max_response_bytes = settings.audio_max_generated_bytes
        self.max_duration_seconds = settings.audio_max_music_duration_seconds
        self.configured = bool(
            self.enabled
            and self.api_key
            and self.model_id
            and _safe_provider_base_url(self.base_url)
        )

    async def generate(self, *, prompt: str, duration_seconds: float) -> GeneratedAudio:
        if not self.configured:
            raise AudioProviderNotConfigured("ElevenLabs music is not configured and selected.")
        if not 5 <= duration_seconds <= self.max_duration_seconds:
            raise ValueError("Music cue duration is outside configured generation limits.")
        _reject_imitation_prompt(prompt)
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout_seconds, follow_redirects=False
            ) as client:
                response, content = await _read_limited_response(
                    client,
                    "POST",
                    f"{self.base_url}/v1/music",
                    max_bytes=self.max_response_bytes,
                    params={"output_format": "mp3_44100_128"},
                    headers={"xi-api-key": self.api_key, "Content-Type": "application/json"},
                    json={
                        "prompt": prompt,
                        "music_length_ms": round(duration_seconds * 1000),
                        "model_id": self.model_id,
                        "force_instrumental": True,
                    },
                )
        except AudioProviderError:
            raise
        except httpx.HTTPError as exc:
            raise AudioProviderError(
                f"ElevenLabs music request failed ({type(exc).__name__}).",
                category="provider_unavailable",
                retryable=True,
            ) from None
        if response.status_code != 200:
            raise _http_error(self.name, response.status_code, "music generation")
        if not content:
            raise AudioProviderError(
                "ElevenLabs music response was empty.", category="invalid_audio"
            )
        return GeneratedAudio(
            content=content,
            content_type=response.headers.get("content-type", "audio/mpeg").split(";", 1)[0],
            provider=self.name,
            model_id=self.model_id,
            usage={
                "duration_seconds_requested": duration_seconds,
                "reported_usage": "not_returned",
            },
            metadata={"instrumental_requested": True, "output_format": "mp3_44100_128"},
        )

    async def close(self) -> None:
        return None


class ElevenLabsSoundEffectsProvider:
    """Optional sound-effects-only adapter using the inspected sound-generation route."""

    name = "elevenlabs_sfx"
    is_live_provider = True
    capabilities = {"sound_effects": True, "loop_control": True, "duration_control": True}

    def __init__(self, settings: Settings) -> None:
        self.enabled = (
            settings.audio_elevenlabs_enabled and settings.audio_sfx_provider == "elevenlabs"
        )
        self.api_key = settings.audio_elevenlabs_api_key.get_secret_value().strip()
        self.base_url = settings.audio_elevenlabs_base_url.rstrip("/")
        self.model_id = settings.audio_elevenlabs_sfx_model.strip()
        self.timeout_seconds = settings.audio_request_timeout_seconds
        self.max_response_bytes = settings.audio_max_generated_bytes
        self.max_duration_seconds = settings.audio_max_sfx_duration_seconds
        self.configured = bool(
            self.enabled
            and self.api_key
            and self.model_id
            and _safe_provider_base_url(self.base_url)
        )

    async def generate(
        self,
        *,
        prompt: str,
        duration_seconds: float,
        loop: bool = False,
        prompt_influence: float = 0.3,
    ) -> GeneratedAudio:
        if not self.configured:
            raise AudioProviderNotConfigured(
                "ElevenLabs sound effects are not configured and selected."
            )
        if not 0.5 <= duration_seconds <= self.max_duration_seconds:
            raise ValueError("Sound effect duration is outside configured generation limits.")
        if not 0.0 <= prompt_influence <= 1.0:
            raise ValueError("Sound effect prompt influence must be between zero and one.")
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout_seconds, follow_redirects=False
            ) as client:
                response, content = await _read_limited_response(
                    client,
                    "POST",
                    f"{self.base_url}/v1/sound-generation",
                    max_bytes=self.max_response_bytes,
                    params={"output_format": "mp3_44100_128"},
                    headers={"xi-api-key": self.api_key, "Content-Type": "application/json"},
                    json={
                        "text": prompt,
                        "loop": loop,
                        "duration_seconds": duration_seconds,
                        "prompt_influence": prompt_influence,
                        "model_id": self.model_id,
                    },
                )
        except AudioProviderError:
            raise
        except httpx.HTTPError as exc:
            raise AudioProviderError(
                f"ElevenLabs sound effect request failed ({type(exc).__name__}).",
                category="provider_unavailable",
                retryable=True,
            ) from None
        if response.status_code != 200:
            raise _http_error(self.name, response.status_code, "sound generation")
        if not content:
            raise AudioProviderError(
                "ElevenLabs sound effect response was empty.", category="invalid_audio"
            )
        return GeneratedAudio(
            content=content,
            content_type=response.headers.get("content-type", "audio/mpeg").split(";", 1)[0],
            provider=self.name,
            model_id=self.model_id,
            usage={
                "duration_seconds_requested": duration_seconds,
                "reported_usage": "not_returned",
            },
            metadata={"loop_requested": loop, "prompt_influence": prompt_influence},
        )

    async def close(self) -> None:
        return None


class KokoroLocalTTSProvider:
    """Local Kokoro ONNX adapter requiring operator-supplied, rights-reviewed model files."""

    name = "kokoro"
    is_live_provider = False
    capabilities = {
        "tts": True,
        "long_form_speech": False,
        "voice_selection": True,
        "voice_cloning": False,
        "pronunciation_dictionary": False,
        "streaming": False,
        "timestamps": False,
        "music": False,
        "sound_effects": False,
        "wav_output": True,
        "mp3_output": False,
        "voice_consistency_controls": True,
    }

    def __init__(self, settings: Settings) -> None:
        self.model_path = Path(settings.audio_kokoro_model_path).expanduser()
        self.voices_path = Path(settings.audio_kokoro_voices_path).expanduser()
        self.voice_ids = [
            item.strip() for item in settings.audio_kokoro_voice_ids.split(",") if item.strip()
        ]
        self.license_reviewed = settings.audio_kokoro_license_reviewed
        self.model_id = "user-provisioned-kokoro-onnx"
        self.configured = bool(
            settings.audio_local_tts_provider == "kokoro"
            and self.model_path.is_file()
            and self.voices_path.is_file()
            and self.voice_ids
            and self.license_reviewed
            and importlib.util.find_spec("kokoro_onnx") is not None
        )
        self._engine: Any | None = None
        self._lock = threading.Lock()

    async def list_voices(self, *, language: str = "en") -> list[dict[str, Any]]:
        return [
            {
                "provider": self.name,
                "voice_id": voice,
                "name": voice,
                "language": language,
                "accent": "model metadata must be reviewed by the operator",
                "metadata_source": "operator-supplied Kokoro voice ID list",
                "preview_available": self.configured,
            }
            for voice in self.voice_ids
        ]

    async def synthesize(
        self,
        *,
        text: str,
        voice_id: str,
        model_id: str,
        language: str,
        parameters: dict[str, Any],
        instructions: str = "",
        include_timestamps: bool = False,
    ) -> GeneratedAudio:
        del instructions, include_timestamps
        if not self.configured:
            raise AudioProviderNotConfigured(
                "Kokoro requires kokoro-onnx, operator-supplied model and voice files, "
                "a voice ID, and explicit rights review."
            )
        if voice_id not in self.voice_ids:
            raise ValueError("The selected Kokoro voice ID is not in the configured voice list.")
        lang = language.split("-", 1)[0].casefold()
        if lang not in {"en", "ja", "zh", "es", "fr", "hi", "it", "pt"}:
            raise ValueError("Kokoro language support must be confirmed for the installed model.")
        speed = float(parameters.get("speed", 1.0))
        if not math.isfinite(speed) or not 0.5 <= speed <= 2.0:
            raise ValueError("Kokoro speed must be between 0.5 and 2.0.")
        content, sample_rate = await asyncio.to_thread(
            self._render_wav, text, voice_id, speed, lang
        )
        return GeneratedAudio(
            content=content,
            content_type="audio/wav",
            provider=self.name,
            model_id=model_id.strip() or self.model_id,
            usage={"characters": len(text), "reported_usage": "local_inference"},
            metadata={
                "voice_id": voice_id,
                "sample_rate": sample_rate,
                "operator_supplied_weights": True,
            },
        )

    def _render_wav(
        self, text: str, voice_id: str, speed: float, language: str
    ) -> tuple[bytes, int]:
        with self._lock:
            if self._engine is None:
                try:
                    from kokoro_onnx import Kokoro
                except ImportError:
                    raise AudioProviderNotConfigured(
                        "Install the optional kokoro-onnx package."
                    ) from None
                self._engine = Kokoro(str(self.model_path), str(self.voices_path))
            samples, sample_rate = self._engine.create(
                text, voice=voice_id, speed=speed, lang=language
            )
        frames = bytearray()
        for sample in samples:
            value = max(-1.0, min(1.0, float(sample)))
            frames.extend(struct.pack("<h", round(value * 32767)))
        target = io.BytesIO()
        with wave.open(target, "wb") as output:
            output.setnchannels(1)
            output.setsampwidth(2)
            output.setframerate(int(sample_rate))
            output.writeframes(bytes(frames))
        return target.getvalue(), int(sample_rate)

    async def close(self) -> None:
        self._engine = None


class VoiceStudioTTSProvider:
    """OpenAI-compatible speech adapter for a self-hosted VoiceStudio server."""

    name = "voicestudio"
    is_live_provider = True
    capabilities = {
        "tts": True,
        "long_form_speech": True,
        "voice_selection": True,
        "voice_cloning": True,
        "pronunciation_dictionary": False,
        "streaming": False,
        "timestamps": False,
        "music": False,
        "music_stems": False,
        "sound_effects": False,
        "wav_output": True,
        "mp3_output": True,
        "voice_consistency_controls": True,
    }

    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = settings.audio_voicestudio_base_url.rstrip("/")
        self.api_key = settings.audio_voicestudio_api_key.get_secret_value().strip()
        self.model_id = settings.audio_voicestudio_model.strip()
        self.timeout_seconds = settings.audio_voicestudio_timeout_seconds
        self.max_response_bytes = settings.audio_voicestudio_max_response_bytes
        self._transport = transport
        self.configured = bool(
            settings.audio_voicestudio_enabled
            and self.model_id
            and _safe_provider_base_url(self.base_url)
        )

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=self.timeout_seconds,
            follow_redirects=False,
            transport=self._transport,
        )

    async def list_voices(self, *, language: str = "en") -> list[dict[str, Any]]:
        if not self.configured:
            raise AudioProviderNotConfigured(
                "VoiceStudio requires AUDIO_VOICESTUDIO_ENABLED, a reachable "
                "AUDIO_VOICESTUDIO_BASE_URL, and AUDIO_VOICESTUDIO_MODEL."
            )
        async with self._client() as client:
            response = await client.get(f"{self.base_url}/audio/voices", headers=self._headers())
        if response.status_code != 200:
            raise _http_error(self.name, response.status_code, "voice listing")
        try:
            payload = response.json()
        except ValueError:
            raise AudioProviderError(
                "VoiceStudio returned an invalid voice list.",
                category="provider_error",
            ) from None
        items = payload.get("voices") if isinstance(payload, dict) else payload
        if not isinstance(items, list):
            raise AudioProviderError(
                "VoiceStudio returned an invalid voice list.",
                category="provider_error",
            )
        voices: list[dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            voice_id = str(item.get("voice_id") or item.get("id") or "").strip()
            if not voice_id:
                continue
            labels = item.get("labels")
            voices.append(
                {
                    "provider": self.name,
                    "voice_id": voice_id,
                    "name": str(item.get("name") or voice_id)[:240],
                    "language": str(item.get("language") or language)[:48],
                    "accent": str(item.get("accent") or "provider-defined; audition required")[
                        :120
                    ],
                    "labels": labels if isinstance(labels, dict) else {},
                    "metadata_source": "VoiceStudio voice profiles",
                    "preview_available": True,
                }
            )
        return voices

    async def synthesize(
        self,
        *,
        text: str,
        voice_id: str,
        model_id: str,
        language: str,
        parameters: dict[str, Any],
        instructions: str = "",
        include_timestamps: bool = False,
    ) -> GeneratedAudio:
        del language, include_timestamps
        if not self.configured:
            raise AudioProviderNotConfigured(
                "VoiceStudio TTS requires AUDIO_VOICESTUDIO_ENABLED, "
                "AUDIO_VOICESTUDIO_BASE_URL, and AUDIO_VOICESTUDIO_MODEL."
            )
        speed = float(parameters.get("speed", 1.0))
        if not math.isfinite(speed) or not 0.25 <= speed <= 4.0:
            raise ValueError("VoiceStudio speech speed must be between 0.25 and 4.0.")
        response_format = str(parameters.get("response_format", "wav")).casefold()
        if response_format not in {"wav", "mp3", "opus", "aac", "flac", "pcm"}:
            raise ValueError(
                "VoiceStudio speech response format must be wav, mp3, opus, aac, flac, or pcm."
            )
        active_model = model_id.strip() or self.model_id
        request: dict[str, Any] = {
            "input": text,
            "model": active_model,
            "voice": voice_id,
            "response_format": response_format,
            "speed": speed,
        }
        if instructions:
            request["instructions"] = instructions[:1000]
        try:
            async with self._client() as client:
                response, content = await _read_limited_response(
                    client,
                    "POST",
                    f"{self.base_url}/audio/speech",
                    max_bytes=self.max_response_bytes,
                    headers=self._headers(),
                    json=request,
                )
        except AudioProviderError:
            raise
        except httpx.HTTPError as exc:
            raise AudioProviderError(
                f"VoiceStudio speech request failed ({type(exc).__name__}).",
                category="provider_unavailable",
                retryable=True,
            ) from None
        if response.status_code != 200:
            raise _http_error(self.name, response.status_code, "speech generation")
        if not content:
            raise AudioProviderError(
                "VoiceStudio returned an empty audio response.",
                category="invalid_audio",
            )
        content_type = {
            "wav": "audio/wav",
            "mp3": "audio/mpeg",
            "opus": "audio/opus",
            "aac": "audio/aac",
            "flac": "audio/flac",
            "pcm": "audio/pcm",
        }[response_format]
        declared = response.headers.get("content-type", "").split(";")[0].strip().casefold()
        if declared.startswith("audio/"):
            content_type = declared
        return GeneratedAudio(
            content=content,
            content_type=content_type,
            provider=self.name,
            model_id=active_model,
            usage={
                "characters": len(text),
                "reported_usage": "not_returned_by_speech_response",
            },
            metadata={
                "voice_id": voice_id,
                "speed": speed,
                "instructions_applied": bool(request.get("instructions")),
            },
        )

    async def close(self) -> None:
        return None


class OpenverseMediaProvider:
    """Search-and-fetch adapter for openly licensed music and sound effects."""

    is_live_provider = True

    def __init__(
        self,
        settings: Settings,
        *,
        role: Literal["music", "sound_effects"],
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.role = role
        self.name = "openverse_music" if role == "music" else "openverse_sfx"
        self.model_id = "openverse-search"
        self.base_url = settings.audio_openverse_base_url.rstrip("/")
        self.license_filter = settings.audio_openverse_license_filter.strip()
        self.page_size = settings.audio_openverse_page_size
        self.timeout_seconds = settings.audio_request_timeout_seconds
        self.max_response_bytes = settings.audio_max_generated_bytes
        self._transport = transport
        if role == "music":
            self.capabilities = {
                "music": True,
                "instrumental": False,
                "stems": False,
                "long_form": False,
            }
        else:
            self.capabilities = {
                "sound_effects": True,
                "loop_control": False,
                "duration_control": False,
            }
        self.configured = bool(
            settings.audio_openverse_enabled and _safe_provider_base_url(self.base_url)
        )

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=self.timeout_seconds,
            follow_redirects=True,
            transport=self._transport,
        )

    def _search_params(self, prompt: str, *, fallback: bool) -> dict[str, str]:
        params: dict[str, str] = {
            "q": " ".join(prompt.split())[:200],
            "page_size": str(self.page_size),
        }
        if self.license_filter:
            params["license"] = self.license_filter
        if not fallback:
            # category=sound_effect is effectively empty in the catalogue today,
            # so sound-effect searches start at the Freesound source instead.
            if self.role == "music":
                params["category"] = "music"
            else:
                params["source"] = "freesound"
        return params

    async def _search_candidates(
        self, client: httpx.AsyncClient, prompt: str
    ) -> list[dict[str, Any]]:
        for fallback in (False, True):
            response = await client.get(
                f"{self.base_url}/v1/audio/",
                params=self._search_params(prompt, fallback=fallback),
            )
            if response.status_code != 200:
                raise _http_error(self.name, response.status_code, "audio search")
            try:
                payload = response.json()
            except ValueError:
                raise AudioProviderError(
                    "Openverse returned an invalid search response.",
                    category="provider_error",
                ) from None
            results = payload.get("results") if isinstance(payload, dict) else None
            candidates = [
                item
                for item in (results or [])
                if isinstance(item, dict) and str(item.get("url") or "").strip()
            ]
            if candidates:
                return candidates
        return []

    @staticmethod
    def _content_type(url: str, declared: str) -> str:
        media_type = declared.split(";")[0].strip().casefold()
        if media_type.startswith("audio/"):
            return media_type
        suffix = urlsplit(url).path.casefold()
        if suffix.endswith(".wav"):
            return "audio/wav"
        if suffix.endswith(".ogg") or suffix.endswith(".oga"):
            return "audio/ogg"
        if suffix.endswith(".flac"):
            return "audio/flac"
        if suffix.endswith(".m4a") or suffix.endswith(".mp4"):
            return "audio/mp4"
        return "audio/mpeg"

    async def generate(
        self,
        *,
        prompt: str,
        duration_seconds: float,
        loop: bool = False,
        prompt_influence: float = 0.3,
    ) -> GeneratedAudio:
        del duration_seconds, loop, prompt_influence
        if not self.configured:
            raise AudioProviderNotConfigured(
                "Openverse search requires AUDIO_OPENVERSE_ENABLED and a valid "
                "AUDIO_OPENVERSE_BASE_URL."
            )
        clean_prompt = " ".join(prompt.split())
        # A trailing "#n" picks the n-th match instead of the first, so two cues with
        # the same search words do not come back as the same recording.
        pick = 0
        marker = re.search(r"\s#(\d{1,4})$", clean_prompt)
        if marker:
            pick = int(marker.group(1))
            clean_prompt = clean_prompt[: marker.start()].strip()
        if not clean_prompt:
            raise ValueError("An audio search prompt is required.")
        try:
            async with self._client() as client:
                candidates = await self._search_candidates(client, clean_prompt)
                if not candidates:
                    raise AudioProviderError(
                        "Openverse found no openly licensed matches for this cue.",
                        category="provider_request_failed",
                    )
                item = candidates[pick % len(candidates)]
                media_url = str(item["url"]).strip()
                response, content = await _read_limited_response(
                    client,
                    "GET",
                    media_url,
                    max_bytes=self.max_response_bytes,
                )
        except AudioProviderError:
            raise
        except httpx.HTTPError as exc:
            raise AudioProviderError(
                f"Openverse audio fetch failed ({type(exc).__name__}).",
                category="provider_unavailable",
                retryable=True,
            ) from None
        if response.status_code != 200:
            raise _http_error(self.name, response.status_code, "audio download")
        if not content:
            raise AudioProviderError(
                "Openverse returned an empty audio file.",
                category="invalid_audio",
            )
        return GeneratedAudio(
            content=content,
            content_type=self._content_type(media_url, response.headers.get("content-type", "")),
            provider=self.name,
            model_id=self.model_id,
            usage={
                "search_query": clean_prompt[:200],
                "results_considered": len(candidates),
                "reported_usage": "free_openverse_api",
            },
            metadata={
                "openverse_id": str(item.get("id") or ""),
                "title": str(item.get("title") or "")[:500],
                "creator": str(item.get("creator") or "")[:300],
                "license": str(item.get("license") or ""),
                "license_version": str(item.get("license_version") or ""),
                "license_url": str(item.get("license_url") or ""),
                "attribution": str(item.get("attribution") or "")[:1000],
                "foreign_landing_url": str(item.get("foreign_landing_url") or ""),
                "source": str(item.get("provider") or item.get("source") or ""),
                "duration_ms": item.get("duration"),
                "role": self.role,
                "rights_review_required": True,
            },
        )

    async def close(self) -> None:
        return None


def _earshot_importable() -> bool:
    """True only for Leonxlnx/earshot (its ``api`` module), not the PyPI VAD package."""
    try:
        return importlib.util.find_spec("earshot.api") is not None
    except (ImportError, ModuleNotFoundError, ValueError, AttributeError):
        return False


async def _run_earshot_command(command: list[str], *, max_seconds: float) -> tuple[int, str]:
    process = await asyncio.create_subprocess_exec(
        *command,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    try:
        output_bytes, _ = await asyncio.wait_for(process.communicate(), timeout=max_seconds)
    except TimeoutError:
        process.kill()
        await process.communicate()
        raise AudioProviderError(
            "earshot rendering timed out.",
            category="provider_unavailable",
            retryable=True,
        ) from None
    returncode = process.returncode
    if returncode is None:  # unreachable after communicate(); keeps types honest
        returncode = -1
    return returncode, output_bytes.decode("utf-8", errors="replace")


class EarshotSoundEffectsProvider:
    """Local earshot renderer: code-made sound effects with no API key or network."""

    name = "earshot"
    is_live_provider = True
    model_id = "earshot-make"
    capabilities = {
        "sound_effects": True,
        "loop_control": True,
        "duration_control": True,
    }

    def __init__(
        self,
        settings: Settings,
        *,
        available: bool | None = None,
        runner: Any = None,
    ) -> None:
        self.enabled = settings.audio_earshot_enabled
        self.timeout_seconds = settings.audio_earshot_timeout_seconds
        self.max_response_bytes = settings.audio_max_generated_bytes
        self.max_duration_seconds = settings.audio_max_sfx_duration_seconds
        self._runner = runner
        self._available = _earshot_importable() if available is None else available
        self.configured = bool(self.enabled and self._available)

    async def generate(
        self,
        *,
        prompt: str,
        duration_seconds: float,
        loop: bool = False,
        prompt_influence: float = 0.3,
    ) -> GeneratedAudio:
        del prompt_influence
        if not self.configured:
            raise AudioProviderNotConfigured(
                "earshot requires AUDIO_EARSHOT_ENABLED=true and the Leonxlnx/earshot "
                "package installed (the PyPI 'earshot' name is an unrelated VAD "
                "project)."
            )
        if not 0.5 <= duration_seconds <= self.max_duration_seconds:
            raise ValueError("Sound effect duration is outside configured generation limits.")
        clean_prompt = " ".join(str(prompt).split())[:400]
        if not clean_prompt:
            raise ValueError("A sound-effect prompt is required.")
        descriptor, target_name = tempfile.mkstemp(prefix="earshot-", suffix=".wav")
        os.close(descriptor)
        target = Path(target_name)
        await asyncio.to_thread(target.unlink, missing_ok=True)
        command = [
            sys.executable,
            "-m",
            "earshot",
            "make",
            clean_prompt,
            "-o",
            str(target),
            "--dur",
            f"{duration_seconds:g}",
        ]
        if not loop:
            command.append("--no-loop")
        runner = self._runner if self._runner is not None else _run_earshot_command
        try:
            returncode, output = await runner(command, max_seconds=self.timeout_seconds)
            if returncode != 0:
                raise AudioProviderError(
                    f"earshot failed to render this sound effect (exit {returncode}).",
                    category="provider_request_failed",
                )
            content = await asyncio.to_thread(target.read_bytes)
        finally:
            await asyncio.to_thread(target.unlink, missing_ok=True)
        if not content:
            raise AudioProviderError(
                "earshot produced an empty audio file.",
                category="invalid_audio",
            )
        if len(content) > self.max_response_bytes:
            raise AudioProviderError(
                "earshot audio exceeded the configured response size limit.",
                category="output_too_large",
            )
        first_line = next((line.strip() for line in output.splitlines() if line.strip()), "")
        return GeneratedAudio(
            content=content,
            content_type="audio/wav",
            provider=self.name,
            model_id=self.model_id,
            usage={
                "duration_seconds_requested": duration_seconds,
                "reported_usage": "free_local_render",
            },
            metadata={
                "loop_requested": loop,
                "render_report": first_line[:300],
            },
        )

    async def close(self) -> None:
        return None


def _reject_imitation_prompt(prompt: str) -> None:
    patterns = (
        r"\bin the style of\b",
        r"\bsound(?:s)? like\b",
        r"\bcopy (?:the )?(?:music|score|sound|theme) of\b",
        r"\bimitat(?:e|ing|ion)\b.{0,60}\b(?:composer|artist|score|soundtrack)\b",
    )
    if any(re.search(pattern, prompt, re.IGNORECASE) for pattern in patterns):
        raise ValueError(
            "Music prompts may not request imitation of a named artist or existing score."
        )


POCKET_VOICES: tuple[tuple[str, str], ...] = tuple(
    (voice_id, voice_id.replace("_", " ").title())
    for voice_id in (
        "george", "michael", "bill_boerst", "peter_yearsley", "stuart_bell", "javert",
        "marius", "mary", "jane", "eve", "alba", "caro_davy",
    )
)  # fmt: skip


_POCKET_SHARED: dict[str, Any] = {"model": None, "states": {}, "lock": threading.Lock()}


class PocketTTSProvider:
    """Kyutai Pocket TTS running on CPU inside the API. Needs no API key.

    Built-in narrator voices work out of the box. A saved voice sample is cloned
    when the gated cloning weights can be downloaded, which needs ``HF_TOKEN``.
    """

    name = "pocket"
    is_live_provider = True
    capabilities = {
        "tts": True,
        "long_form_speech": True,
        "voice_selection": True,
        "voice_cloning": True,
        "pronunciation_dictionary": False,
        "streaming": False,
        "timestamps": False,
        "music": False,
        "sound_effects": False,
        "wav_output": True,
        "mp3_output": False,
        "voice_consistency_controls": True,
    }

    def __init__(self, settings: Settings) -> None:
        self.model_id = "kyutai-pocket-tts"
        self.root = Path(settings.audio_storage_root).expanduser()
        self.voice_dir = self.root / "pocket-voices"
        token = settings.hf_token.get_secret_value().strip()
        if token:
            os.environ.setdefault("HF_TOKEN", token)
        self.cloning_configured = bool(os.environ.get("HF_TOKEN", "").strip())
        enabled = settings.audio_pocket_tts_enabled
        if enabled is None:
            enabled = settings.environment != "test"
        self.configured = bool(enabled and importlib.util.find_spec("pocket_tts") is not None)
        # One model per process. A service (and its providers) is built for every audio
        # job, and loading the 438 MB weights per job grew the API to the memory limit.
        self._shared = _POCKET_SHARED
        self._lock = _POCKET_SHARED["lock"]

    @property
    def _model(self) -> Any | None:
        return self._shared["model"]

    @_model.setter
    def _model(self, value: Any | None) -> None:
        self._shared["model"] = value

    @property
    def _states(self) -> dict[str, Any]:
        return self._shared["states"]

    def sample_path(self, house_voice_id: str) -> Path:
        return self.voice_dir / f"{house_voice_id}.wav"

    async def list_voices(self, *, language: str = "en") -> list[dict[str, Any]]:
        return [
            {
                "provider": self.name,
                "voice_id": voice_id,
                "name": label,
                "language": language,
                "accent": "",
                "metadata_source": "Kyutai Pocket TTS voice catalogue",
                "preview_available": self.configured,
            }
            for voice_id, label in POCKET_VOICES
        ]

    async def synthesize(
        self,
        *,
        text: str,
        voice_id: str,
        model_id: str,
        language: str,
        parameters: dict[str, Any],
        instructions: str = "",
        include_timestamps: bool = False,
    ) -> GeneratedAudio:
        del instructions, include_timestamps, language, parameters
        if not self.configured:
            raise AudioProviderNotConfigured("The built-in narrator engine is not installed.")
        if not text.strip():
            raise ValueError("Narration text is empty.")
        content, sample_rate = await asyncio.to_thread(self._render_wav, text, voice_id)
        return GeneratedAudio(
            content=content,
            content_type="audio/wav",
            provider=self.name,
            model_id=model_id.strip() or self.model_id,
            usage={"characters": len(text), "reported_usage": "local_inference"},
            actual_cost_usd=0.0,
            cost_source="local_inference",
            metadata={"voice_id": voice_id, "sample_rate": sample_rate},
        )

    def _voice_state(self, voice_id: str) -> Any:
        key = voice_id
        if voice_id.startswith("house:"):
            sample = self.sample_path(voice_id.split(":", 1)[1])
            with contextlib.suppress(OSError):
                key = f"{voice_id}@{sample.stat().st_mtime_ns}"
        if key in self._states:
            return self._states[key]
        assert self._model is not None
        if voice_id.startswith("house:"):
            if not sample.is_file():
                raise AudioProviderError(
                    "The saved voice sample is missing; save the voice again.",
                    category="invalid_request",
                )
            try:
                state = self._model.get_state_for_audio_prompt(str(sample), truncate=True)
            except Exception as exc:  # gated weights, bad sample
                raise AudioProviderError(
                    "Your saved voice could not be cloned on this server. Cloning needs a "
                    f"Hugging Face token (HF_TOKEN) with access to the Kyutai voice-cloning "
                    f"weights ({type(exc).__name__}).",
                    category="provider_not_configured",
                ) from None
        else:
            known = {item[0] for item in POCKET_VOICES}
            state = self._model.get_state_for_audio_prompt(
                voice_id if voice_id in known else POCKET_VOICES[0][0]
            )
        self._states[key] = state
        return state

    def _render_wav(self, text: str, voice_id: str) -> tuple[bytes, int]:
        with self._lock:
            if self._model is None:
                os.environ.setdefault("HF_HOME", str(self.root / "hf-cache"))
                try:
                    from pocket_tts import TTSModel
                except ImportError:
                    raise AudioProviderNotConfigured(
                        "The built-in narrator engine is not installed."
                    ) from None
                self._model = TTSModel.load_model()
            state = self._voice_state(voice_id)
            # Sentence-sized pieces keep quality steady on long narration blocks.
            pieces = [part.strip() for part in re.split(r"(?<=[.!?])\s+", text) if part.strip()]
            chunks: list[str] = []
            for piece in pieces:
                if chunks and len(chunks[-1]) + len(piece) < 220:
                    chunks[-1] = f"{chunks[-1]} {piece}"
                else:
                    chunks.append(piece)
            sample_rate = int(self._model.sample_rate)
            frames = array.array("h")
            gap = array.array("h", [0] * int(sample_rate * 0.18))
            for index, chunk in enumerate(chunks):
                audio = self._model.generate_audio(state, chunk)
                if index:
                    frames.extend(gap)
                frames.extend(
                    array.array(
                        "h", (audio.clamp(-1.0, 1.0) * 32767.0).round().short().flatten().tolist()
                    )
                )
        target = io.BytesIO()
        with wave.open(target, "wb") as output:
            output.setnchannels(1)
            output.setsampwidth(2)
            output.setframerate(sample_rate)
            output.writeframes(frames.tobytes())
        return target.getvalue(), sample_rate

    async def close(self) -> None:
        return None


def build_audio_providers(settings: Settings) -> dict[str, Any]:
    """Build selected providers with separate credential gates per capability."""
    selected = {settings.audio_primary_tts_provider, settings.audio_secondary_tts_provider}
    providers: dict[str, Any] = {}
    if "openai" in selected and settings.audio_openai_tts_enabled:
        providers["openai"] = OpenAITTSProvider(settings)
    if (
        "elevenlabs" in selected and settings.audio_elevenlabs_enabled
    ) or settings.audio_elevenlabs_api_key.get_secret_value().strip():
        providers["elevenlabs"] = ElevenLabsTTSProvider(settings)
    if "kokoro" in selected and settings.audio_local_tts_provider == "kokoro":
        providers["kokoro"] = KokoroLocalTTSProvider(settings)
    pocket = PocketTTSProvider(settings)
    if pocket.configured:
        providers["pocket"] = pocket
    if "voicestudio" in selected and settings.audio_voicestudio_enabled:
        providers["voicestudio"] = VoiceStudioTTSProvider(settings)
    if settings.audio_music_provider == "elevenlabs":
        providers["elevenlabs_music"] = ElevenLabsMusicProvider(settings)
    if settings.audio_music_provider == "openverse":
        providers["openverse_music"] = OpenverseMediaProvider(settings, role="music")
    if settings.audio_sfx_provider == "elevenlabs":
        providers["elevenlabs_sfx"] = ElevenLabsSoundEffectsProvider(settings)
    if settings.audio_sfx_provider == "openverse":
        providers["openverse_sfx"] = OpenverseMediaProvider(settings, role="sound_effects")
    if settings.audio_sfx_provider == "earshot":
        providers["earshot"] = EarshotSoundEffectsProvider(settings)
    return providers

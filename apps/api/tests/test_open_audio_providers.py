from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest
from app.audio.providers import (
    AudioProviderError,
    AudioProviderNotConfigured,
    EarshotSoundEffectsProvider,
    OpenverseMediaProvider,
    VoiceStudioTTSProvider,
    _safe_provider_base_url,
    build_audio_providers,
)
from app.audio.workflow import _default_cue_provider
from app.core.config import Settings
from pydantic import SecretStr


def _voicestudio_settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "environment": "test",
        "audio_voicestudio_enabled": True,
        "audio_voicestudio_base_url": "https://voicestudio.internal.example/v1",
        "audio_voicestudio_api_key": SecretStr("vs-key-123"),
        "audio_voicestudio_model": "tts-1",
    }
    base.update(overrides)
    return Settings(**base)


def _openverse_settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "environment": "test",
        "audio_openverse_enabled": True,
        "audio_openverse_base_url": "https://api.openverse.org",
    }
    base.update(overrides)
    return Settings(**base)


def _earshot_settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "environment": "test",
        "audio_earshot_enabled": True,
    }
    base.update(overrides)
    return Settings(**base)


# --------------------------------------------------------------------------
# base URL rules
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value",
    [
        "https://api.example.com/v1",
        "http://localhost:3900/v1",
        "http://127.0.0.1:3900/v1",
        "http://voicestudio:3900/v1",
        "http://voicestudio.railway.internal:3900/v1",
        "http://host.docker.internal:3900/v1",
    ],
)
def test_safe_provider_base_url_allows_https_and_internal_http(value: str) -> None:
    assert _safe_provider_base_url(value) is True


@pytest.mark.parametrize(
    "value",
    [
        "http://evil.example.com/v1",
        "ftp://files.example.com/v1",
        "https://user:pass@example.com/v1",
        "https://example.com/v1?token=abc",
        "https://example.com/v1#frag",
    ],
)
def test_safe_provider_base_url_rejects_public_plaintext_and_credentials(
    value: str,
) -> None:
    assert _safe_provider_base_url(value) is False


# --------------------------------------------------------------------------
# VoiceStudio (OpenAI-compatible speech server)
# --------------------------------------------------------------------------


def test_voicestudio_not_configured_by_default() -> None:
    provider = VoiceStudioTTSProvider(Settings(environment="test"))
    assert provider.configured is False


@pytest.mark.asyncio
async def test_voicestudio_synthesize_requires_configuration() -> None:
    provider = VoiceStudioTTSProvider(Settings(environment="test"))
    with pytest.raises(AudioProviderNotConfigured):
        await provider.synthesize(
            text="hello",
            voice_id="clone-1",
            model_id="",
            language="en",
            parameters={},
        )


@pytest.mark.asyncio
async def test_voicestudio_list_voices_maps_profiles() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/audio/voices"
        assert request.headers.get("authorization") == "Bearer vs-key-123"
        return httpx.Response(
            200,
            json={
                "voices": [
                    {"voice_id": "prof-1", "name": "My Clone"},
                    {"id": "preset-alloy", "name": "alloy"},
                    {"name": "missing-id-skipped"},
                ]
            },
        )

    provider = VoiceStudioTTSProvider(
        _voicestudio_settings(), transport=httpx.MockTransport(handler)
    )
    voices = await provider.list_voices(language="en")
    assert [item["voice_id"] for item in voices] == ["prof-1", "preset-alloy"]
    assert voices[0]["provider"] == "voicestudio"
    assert voices[0]["metadata_source"] == "VoiceStudio voice profiles"


@pytest.mark.asyncio
async def test_voicestudio_synthesize_returns_wav() -> None:
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        import json as _json

        captured["json"] = _json.loads(request.content)
        return httpx.Response(200, content=b"RIFFfake-wav", headers={"content-type": "audio/wav"})

    provider = VoiceStudioTTSProvider(
        _voicestudio_settings(), transport=httpx.MockTransport(handler)
    )
    result = await provider.synthesize(
        text="Measured narration.",
        voice_id="prof-1",
        model_id="",
        language="en",
        parameters={"speed": 1.0},
        instructions="calm documentary pace",
    )
    assert captured["path"] == "/v1/audio/speech"
    assert captured["json"]["voice"] == "prof-1"
    assert captured["json"]["input"] == "Measured narration."
    assert captured["json"]["response_format"] == "wav"
    assert captured["json"]["instructions"] == "calm documentary pace"
    assert result.content == b"RIFFfake-wav"
    assert result.content_type == "audio/wav"
    assert result.provider == "voicestudio"
    assert result.usage["characters"] == len("Measured narration.")


@pytest.mark.asyncio
async def test_voicestudio_synthesize_maps_server_errors() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"detail": "engine restarting"})

    provider = VoiceStudioTTSProvider(
        _voicestudio_settings(), transport=httpx.MockTransport(handler)
    )
    with pytest.raises(AudioProviderError) as excinfo:
        await provider.synthesize(
            text="hello",
            voice_id="prof-1",
            model_id="",
            language="en",
            parameters={},
        )
    assert excinfo.value.category == "provider_unavailable"
    assert excinfo.value.retryable is True


# --------------------------------------------------------------------------
# Openverse (licensed music + sound-effect search)
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_openverse_music_search_and_download() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.path == "/v1/audio/":
            assert request.url.params.get("category") == "music"
            assert request.url.params.get("license") == "cc0,by"
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": "ov-1",
                            "url": "https://cdn.example.com/track.mp3",
                            "title": "Quiet Archive",
                            "creator": "Studio Field",
                            "license": "cc0",
                            "license_version": "1.0",
                            "license_url": "https://creativecommons.org/publicdomain/zero/1.0/",
                            "attribution": '"Quiet Archive" by Studio Field marked CC0 1.0.',
                            "foreign_landing_url": "https://openverse.example/ov-1",
                            "provider": "jamendo",
                            "duration": 45_000,
                        }
                    ]
                },
            )
        assert str(request.url) == "https://cdn.example.com/track.mp3"
        return httpx.Response(200, content=b"ID3fake-mp3", headers={"content-type": "audio/mpeg"})

    provider = OpenverseMediaProvider(
        _openverse_settings(), role="music", transport=httpx.MockTransport(handler)
    )
    assert provider.configured is True
    assert provider.name == "openverse_music"
    assert provider.capabilities.get("music") is True

    result = await provider.generate(prompt="quiet ambient bed", duration_seconds=30)
    assert result.content == b"ID3fake-mp3"
    assert result.content_type == "audio/mpeg"
    assert result.metadata["attribution"].startswith('"Quiet Archive"')
    assert result.metadata["license"] == "cc0"
    assert result.metadata["rights_review_required"] is True
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_openverse_sfx_uses_freesound_then_falls_back() -> None:
    seen: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        seen.append(params)
        if len(seen) == 1:
            assert params.get("source") == "freesound"
            return httpx.Response(200, json={"results": []})
        assert "source" not in params
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "id": "ov-2",
                        "url": "https://cdn.example.com/whoosh.wav",
                        "title": "Soft whoosh",
                        "creator": "Freesound user",
                        "license": "by",
                        "attribution": '"Soft whoosh" by Freesound user CC BY.',
                    }
                ]
            },
        )

    provider = OpenverseMediaProvider(
        _openverse_settings(),
        role="sound_effects",
        transport=httpx.MockTransport(
            lambda request: (
                handler(request)
                if request.url.path == "/v1/audio/"
                else httpx.Response(
                    200, content=b"RIFFwhoosh", headers={"content-type": "audio/wav"}
                )
            )
        ),
    )
    assert provider.name == "openverse_sfx"
    assert provider.capabilities.get("sound_effects") is True

    result = await provider.generate(prompt="a soft whoosh", duration_seconds=1)
    assert result.content_type == "audio/wav"
    assert result.metadata["role"] == "sound_effects"
    assert len(seen) == 2


@pytest.mark.asyncio
async def test_openverse_rate_limit_is_retryable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"detail": "slow down"})

    provider = OpenverseMediaProvider(
        _openverse_settings(), role="music", transport=httpx.MockTransport(handler)
    )
    with pytest.raises(AudioProviderError) as excinfo:
        await provider.generate(prompt="bed", duration_seconds=10)
    assert excinfo.value.category == "rate_limited"
    assert excinfo.value.retryable is True


@pytest.mark.asyncio
async def test_openverse_no_results_raises_clear_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"results": []})

    provider = OpenverseMediaProvider(
        _openverse_settings(), role="music", transport=httpx.MockTransport(handler)
    )
    with pytest.raises(AudioProviderError) as excinfo:
        await provider.generate(prompt="unfindable sound", duration_seconds=10)
    assert "no openly licensed matches" in str(excinfo.value)


def test_openverse_not_configured_by_default() -> None:
    provider = OpenverseMediaProvider(Settings(environment="test"), role="music")
    assert provider.configured is False


# --------------------------------------------------------------------------
# earshot (local code-made sound effects)
# --------------------------------------------------------------------------


def _fake_runner_factory(
    *, returncode: int = 0, output: str = "sound.wav: whoosh/sweep (1.00 s, clean)"
) -> tuple[Any, list[list[str]]]:
    commands: list[list[str]] = []

    async def runner(command: list[str], *, max_seconds: float) -> tuple[int, str]:
        commands.append(command)
        if returncode == 0:
            target = Path(command[command.index("-o") + 1])
            await asyncio.to_thread(target.write_bytes, b"RIFFearshot-wav")
        return returncode, output

    return runner, commands


@pytest.mark.asyncio
async def test_earshot_generate_renders_wav_with_flags() -> None:
    runner, commands = _fake_runner_factory()
    provider = EarshotSoundEffectsProvider(_earshot_settings(), available=True, runner=runner)
    assert provider.configured is True

    result = await provider.generate(prompt="a soft whoosh", duration_seconds=1.5)
    assert result.content == b"RIFFearshot-wav"
    assert result.content_type == "audio/wav"
    assert result.provider == "earshot"
    assert result.metadata["render_report"].startswith("sound.wav")

    command = commands[0]
    assert command[:3] == [sys.executable, "-m", "earshot"]
    assert command[3] == "make"
    assert "--dur" in command and "1.5" in command
    assert "--no-loop" in command


@pytest.mark.asyncio
async def test_earshot_loop_omits_no_loop_flag() -> None:
    runner, commands = _fake_runner_factory()
    provider = EarshotSoundEffectsProvider(_earshot_settings(), available=True, runner=runner)
    await provider.generate(prompt="rain on a tent", duration_seconds=4, loop=True)
    assert "--no-loop" not in commands[0]


@pytest.mark.asyncio
async def test_earshot_failure_and_bounds() -> None:
    runner, _ = _fake_runner_factory(returncode=1, output="boom")
    provider = EarshotSoundEffectsProvider(_earshot_settings(), available=True, runner=runner)
    with pytest.raises(AudioProviderError) as excinfo:
        await provider.generate(prompt="broken", duration_seconds=1)
    assert "exit 1" in str(excinfo.value)

    with pytest.raises(ValueError):
        await provider.generate(prompt="too long", duration_seconds=999)


@pytest.mark.asyncio
async def test_earshot_unavailable_is_not_configured() -> None:
    provider = EarshotSoundEffectsProvider(_earshot_settings(), available=False, runner=None)
    assert provider.configured is False
    with pytest.raises(AudioProviderNotConfigured):
        await provider.generate(prompt="whoosh", duration_seconds=1)


def test_earshot_disabled_by_default() -> None:
    provider = EarshotSoundEffectsProvider(Settings(environment="test"), available=True)
    assert provider.configured is False


# --------------------------------------------------------------------------
# registry wiring + cue-provider defaults
# --------------------------------------------------------------------------


def test_build_audio_providers_includes_open_stack() -> None:
    settings = Settings(
        environment="test",
        audio_voicestudio_enabled=True,
        audio_primary_tts_provider="voicestudio",
        audio_openverse_enabled=True,
        audio_music_provider="openverse",
        audio_sfx_provider="earshot",
        audio_earshot_enabled=True,
    )
    providers = build_audio_providers(settings)
    assert set(providers) == {"voicestudio", "openverse_music", "earshot"}


def test_build_audio_providers_stays_empty_when_disabled() -> None:
    assert build_audio_providers(Settings(environment="test")) == {}


@pytest.mark.parametrize(
    ("music_provider", "sfx_provider", "cue_type", "expected"),
    [
        ("none", "none", "music", "elevenlabs_music"),
        ("elevenlabs", "elevenlabs", "music", "elevenlabs_music"),
        ("openverse", "earshot", "music", "openverse_music"),
        ("none", "none", "sound_effect", "elevenlabs_sfx"),
        ("none", "elevenlabs", "ambience", "elevenlabs_sfx"),
        ("none", "openverse", "sound_effect", "openverse_sfx"),
        ("none", "earshot", "sfx", "earshot"),
        ("none", "earshot", "transition", "earshot"),
    ],
)
def test_default_cue_provider_mapping(
    music_provider: str,
    sfx_provider: str,
    cue_type: str,
    expected: str,
) -> None:
    settings = Settings(
        environment="test",
        audio_music_provider=music_provider,  # type: ignore[arg-type]
        audio_sfx_provider=sfx_provider,  # type: ignore[arg-type]
    )
    assert _default_cue_provider(settings, cue_type) == expected

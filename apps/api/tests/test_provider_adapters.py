from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from app.services.llm.base import LLMMessage, LLMRequest
from app.services.llm.errors import ErrorCategory, ProviderError
from app.services.llm.gemini_provider import GeminiProvider
from app.services.llm.ollama_provider import OllamaProvider
from app.services.llm.openai_provider import OpenAIProvider
from pydantic import BaseModel, SecretStr


class Summary(BaseModel):
    title: str


@pytest.mark.asyncio
async def test_openai_adapter_uses_responses_api_and_normalizes_output() -> None:
    response = SimpleNamespace(output_text="READY")
    create = AsyncMock(return_value=response)
    client = SimpleNamespace(responses=SimpleNamespace(create=create))
    provider = OpenAIProvider(
        api_key=SecretStr("test-secret"),
        model="configured-model",
        timeout_seconds=5,
        client=client,
    )
    request = LLMRequest(messages=(LLMMessage(role="user", content="ping"),), max_output_tokens=8)

    result = await provider.generate(request)

    assert result.content == "READY"
    assert result.provider == "openai"
    assert result.model == "configured-model"
    assert result.duration_ms >= 0
    parameters = create.await_args.kwargs
    assert parameters["model"] == "configured-model"
    assert parameters["input"] == [{"role": "user", "content": "ping"}]
    assert parameters["max_output_tokens"] == 8


@pytest.mark.asyncio
async def test_openai_structured_request_uses_json_schema_format() -> None:
    create = AsyncMock(return_value=SimpleNamespace(output_text='{"title":"A test"}'))
    provider = OpenAIProvider(
        api_key=SecretStr("test-secret"),
        model="configured-model",
        timeout_seconds=5,
        client=SimpleNamespace(responses=SimpleNamespace(create=create)),
    )
    request = LLMRequest(
        messages=(LLMMessage(role="user", content="Give me a title."),),
        response_schema=Summary,
    )

    await provider.generate(request)

    response_format = create.await_args.kwargs["text"]["format"]
    assert response_format["type"] == "json_schema"
    assert response_format["strict"] is True
    assert response_format["schema"]["properties"]["title"]
    assert response_format["schema"]["required"] == ["title"]
    assert response_format["schema"]["additionalProperties"] is False


@pytest.mark.asyncio
async def test_openai_missing_credentials_fails_as_not_configured() -> None:
    provider = OpenAIProvider(
        api_key=SecretStr(""),
        model="",
        timeout_seconds=1,
    )
    with pytest.raises(ProviderError) as error:
        await provider.generate(LLMRequest(messages=(LLMMessage(role="user", content="test"),)))
    assert error.value.category == ErrorCategory.NOT_CONFIGURED
    assert "secret" not in error.value.safe_message.lower()


@pytest.mark.asyncio
async def test_ollama_adapter_uses_stateless_chat_completions() -> None:
    observed: dict[str, object] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        observed["url"] = str(request.url)
        observed["body"] = request.read().decode()
        return httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", "content": "READY"}}]},
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = OllamaProvider(
        base_url="http://ollama.test:11434/v1",
        model="configured-ollama-model",
        api_key=SecretStr(""),
        timeout_seconds=3,
        client=client,
    )
    request = LLMRequest(messages=(LLMMessage(role="user", content="ping"),), max_output_tokens=9)
    result = await provider.generate(request)
    await client.aclose()

    assert result.content == "READY"
    assert result.provider == "ollama"
    assert observed["url"] == "http://ollama.test:11434/v1/chat/completions"
    import json

    body = json.loads(str(observed["body"]))
    assert body["stream"] is False
    assert body["max_tokens"] == 9


@pytest.mark.asyncio
async def test_ollama_api_key_and_json_schema_are_configurable() -> None:
    observed: dict[str, str] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        observed["authorization"] = request.headers.get("authorization", "")
        observed["body"] = request.read().decode()
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": '{"title":"A test"}'}}]},
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = OllamaProvider(
        base_url="https://ollama.example/v1",
        model="hosted-model",
        api_key=SecretStr("hosted-token"),
        timeout_seconds=3,
        client=client,
    )
    await provider.generate(
        LLMRequest(
            messages=(LLMMessage(role="user", content="title"),),
            response_schema=Summary,
        )
    )
    await client.aclose()

    import json

    body = json.loads(observed["body"])
    assert observed["authorization"] == "Bearer hosted-token"
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["strict"] is True
    assert body["response_format"]["json_schema"]["schema"]["additionalProperties"] is False


@pytest.mark.asyncio
async def test_ollama_auth_error_is_classified_and_sanitized() -> None:
    async def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "token must not be echoed"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = OllamaProvider(
        base_url="http://ollama.test/v1",
        model="model",
        api_key=SecretStr("secret"),
        timeout_seconds=3,
        client=client,
    )
    with pytest.raises(ProviderError) as error:
        await provider.generate(LLMRequest(messages=(LLMMessage(role="user", content="test"),)))
    await client.aclose()

    assert error.value.category == ErrorCategory.AUTHENTICATION
    assert "token must not be echoed" not in error.value.safe_message


@pytest.mark.asyncio
async def test_gemini_adapter_calls_generatecontent_and_normalizes_output() -> None:
    observed: dict[str, str] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        observed["url"] = str(request.url)
        observed["api_key"] = request.headers.get("x-goog-api-key", "")
        observed["body"] = request.read().decode()
        return httpx.Response(
            200,
            json={
                "candidates": [{"content": {"parts": [{"text": "READY"}]}}],
                "usageMetadata": {"promptTokenCount": 4, "candidatesTokenCount": 2},
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = GeminiProvider(
        api_key=SecretStr("gemini-secret"),
        model="gemini-test-model",
        timeout_seconds=3,
        client=client,
    )
    result = await provider.generate(
        LLMRequest(
            messages=(
                LLMMessage(role="system", content="Be brief."),
                LLMMessage(role="user", content="ping"),
            ),
            max_output_tokens=8,
        )
    )
    await client.aclose()

    assert result.content == "READY"
    assert result.provider == "gemini"
    assert result.model == "gemini-test-model"
    assert result.input_tokens == 4
    assert result.output_tokens == 2
    assert observed["url"] == (
        "https://generativelanguage.googleapis.com/v1beta/models/gemini-test-model:generateContent"
    )
    assert observed["api_key"] == "gemini-secret"
    import json

    body = json.loads(observed["body"])
    assert body["generationConfig"]["maxOutputTokens"] == 8
    assert body["contents"] == [{"role": "user", "parts": [{"text": "ping"}]}]
    assert body["systemInstruction"]["parts"][0]["text"].startswith("Be brief.")


@pytest.mark.asyncio
async def test_gemini_structured_request_forces_json_mime_type() -> None:
    observed: dict[str, str] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        observed["body"] = request.read().decode()
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": '{"title":"A test"}'}]}}]},
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = GeminiProvider(api_key=SecretStr("k"), model="m", timeout_seconds=3, client=client)
    await provider.generate(
        LLMRequest(
            messages=(LLMMessage(role="user", content="title"),),
            response_schema=Summary,
        )
    )
    await client.aclose()

    import json

    body = json.loads(observed["body"])
    assert body["generationConfig"]["responseMimeType"] == "application/json"
    system_text = body["systemInstruction"]["parts"][0]["text"]
    assert "JSON Schema" in system_text
    assert "title" in system_text


@pytest.mark.asyncio
async def test_gemini_auth_error_is_classified_and_sanitized() -> None:
    async def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": "API key not valid. bad-key"}})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = GeminiProvider(
        api_key=SecretStr("bad-key"), model="m", timeout_seconds=3, client=client
    )
    with pytest.raises(ProviderError) as error:
        await provider.generate(LLMRequest(messages=(LLMMessage(role="user", content="test"),)))
    await client.aclose()

    assert error.value.category == ErrorCategory.AUTHENTICATION
    assert "bad-key" not in error.value.safe_message


@pytest.mark.asyncio
async def test_gemini_missing_credentials_fails_as_not_configured() -> None:
    provider = GeminiProvider(api_key=SecretStr(""), model="", timeout_seconds=1)
    with pytest.raises(ProviderError) as error:
        await provider.generate(LLMRequest(messages=(LLMMessage(role="user", content="test"),)))
    assert error.value.category == ErrorCategory.NOT_CONFIGURED

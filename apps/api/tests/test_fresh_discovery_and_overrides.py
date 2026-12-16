from __future__ import annotations

from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from app.intelligence.agents import TrendDiscoveryAgent
from app.services.llm.base import LLMMessage, LLMRequest
from app.services.llm.gemini_provider import FALLBACK_MODEL, GeminiProvider


def test_query_plan_rotates_between_runs() -> None:
    categories = [{"name": f"Topic {index}"} for index in range(8)]
    first = TrendDiscoveryAgent.plan_queries(categories, [], max_queries=4, rotation=0)
    second = TrendDiscoveryAgent.plan_queries(categories, [], max_queries=4, rotation=1)
    assert first and second
    assert first != second


@pytest.mark.asyncio
async def test_refresh_reuses_active_run_and_niche_switch_starts_one(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    await client.get("/api/v1/intelligence/niche", headers=admin_headers)
    first = await client.post("/api/v1/intelligence/discovery/refresh", headers=admin_headers)
    assert first.status_code == 202, first.text
    again = await client.post("/api/v1/intelligence/discovery/refresh", headers=admin_headers)
    assert again.json()["id"] == first.json()["id"]

    switched = await client.post(
        "/api/v1/intelligence/niche/switch",
        headers=admin_headers,
        json={"preset_slug": "football"},
    )
    assert switched.status_code == 200, switched.text
    runs = await client.get("/api/v1/intelligence/discovery/runs", headers=admin_headers)
    items = runs.json()["items"]
    assert len(items) == 1
    assert items[0]["triggered_by"] == "niche_switch"
    assert items[0]["id"] != first.json()["id"]


@pytest.mark.asyncio
async def test_gemini_retired_model_falls_back_to_rolling_alias() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if "gemini-2.5-flash:" in request.url.path:
            return httpx.Response(404, json={"error": {"message": "no longer available"}})
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": "ok"}]}}]},
        )

    provider = GeminiProvider(
        api_key=SecretStr("test-key"),
        model="gemini-2.5-flash",
        timeout_seconds=5,
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    response = await provider.generate(_request())
    assert response.content == "ok"
    assert response.model == FALLBACK_MODEL
    assert len(calls) == 2


def test_gemini_without_model_uses_rolling_alias() -> None:
    provider = GeminiProvider(api_key=SecretStr("k"), model="", timeout_seconds=5)
    assert provider.configured
    assert provider.model_name == FALLBACK_MODEL


def _request() -> Any:
    return LLMRequest(
        purpose="test",
        messages=(LLMMessage(role="user", content="Say ok"),),
    )

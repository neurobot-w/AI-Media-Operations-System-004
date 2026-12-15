from __future__ import annotations

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_liveness_is_public_and_minimal(client: AsyncClient) -> None:
    response = await client.get("/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "alive"}
    assert response.headers.get("x-request-id")


@pytest.mark.asyncio
async def test_readiness_checks_database_and_redis(client: AsyncClient) -> None:
    response = await client.get("/health/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready"}


@pytest.mark.asyncio
async def test_operational_api_requires_admin_token(client: AsyncClient) -> None:
    response = await client.get("/api/v1/providers")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "admin_auth_required"
    assert "request_id" in response.json()["error"]


@pytest.mark.asyncio
async def test_system_overview_returns_live_component_states(
    client: AsyncClient,
    admin_headers: dict[str, str],
) -> None:
    response = await client.get("/api/v1/system/overview", headers=admin_headers)
    assert response.status_code == 200
    payload = response.json()
    assert payload["backend"]["status"] == "available"
    assert payload["database"]["status"] == "available"
    assert payload["redis"]["status"] == "available"
    assert payload["status"] == "ready"
    assert payload["latest_workflow"] is None


@pytest.mark.asyncio
async def test_provider_status_and_manual_test_are_actual_operations(
    client: AsyncClient,
    admin_headers: dict[str, str],
    app,
) -> None:
    initial = await client.get("/api/v1/providers", headers=admin_headers)
    assert initial.status_code == 200
    initial_payload = initial.json()
    assert initial_payload["primary_provider"] == "openai"
    assert initial_payload["last_test_provider"] is None
    assert (
        next(p for p in initial_payload["providers"] if p["provider"] == "openai")[
            "availability_status"
        ]
        == "not_tested"
    )

    result = await client.post("/api/v1/providers/test/openai", headers=admin_headers)
    assert result.status_code == 200
    assert result.json()["status"] == "success"
    assert result.json()["response_preview"] == "openai test response"

    updated = await client.get("/api/v1/providers", headers=admin_headers)
    assert updated.json()["last_test_provider"] == "openai"
    openai_status = next(p for p in updated.json()["providers"] if p["provider"] == "openai")
    assert openai_status["availability_status"] == "available"

    rows = app.state.database.session_factory
    async with rows() as session:
        from app.models import AIRequestLog, SystemAuditEvent
        from sqlalchemy import select

        ai_logs = list((await session.scalars(select(AIRequestLog))).all())
        audit_events = list((await session.scalars(select(SystemAuditEvent))).all())
    assert len(ai_logs) == 1
    assert ai_logs[0].operation == "provider_test"
    assert len(audit_events) == 1
    assert audit_events[0].event_type == "provider.test"


@pytest.mark.asyncio
async def test_idempotency_key_prevents_repeated_provider_test_calls(
    client: AsyncClient,
    admin_headers: dict[str, str],
    app,
) -> None:
    headers = {**admin_headers, "Idempotency-Key": "provider-test-one-shot"}
    first = await client.post("/api/v1/providers/test/openai", headers=headers)
    duplicate = await client.post("/api/v1/providers/test/openai", headers=headers)

    assert first.status_code == 200
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "duplicate_request"
    assert len(app.state.test_providers["openai"].calls) == 1


@pytest.mark.asyncio
async def test_unsupported_provider_and_invalid_workflow_request_are_safe(
    client: AsyncClient,
    admin_headers: dict[str, str],
) -> None:
    unsupported = await client.post("/api/v1/providers/test/not-a-provider", headers=admin_headers)
    assert unsupported.status_code == 404
    assert unsupported.json()["error"]["code"] == "provider_not_found"

    invalid = await client.post(
        "/api/v1/orchestration/test",
        headers=admin_headers,
        json={"task": ""},
    )
    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "validation_error"
    assert "input" not in str(invalid.json()).lower()


@pytest.mark.asyncio
async def test_activity_endpoint_returns_empty_real_state(
    client: AsyncClient,
    admin_headers: dict[str, str],
) -> None:
    response = await client.get("/api/v1/system/activity", headers=admin_headers)
    assert response.status_code == 200
    assert response.json() == {"items": [], "count": 0}


@pytest.mark.asyncio
async def test_health_endpoints_expose_no_connection_details(client: AsyncClient) -> None:
    response = await client.get("/health/ready")
    assert response.json() == {"status": "ready"}
    assert "database" not in response.json()
    assert "redis" not in response.json()


@pytest.mark.asyncio
async def test_system_dashboard_returns_pipeline_funnel(
    client: AsyncClient,
    admin_headers: dict[str, str],
) -> None:
    response = await client.get("/api/v1/system/dashboard", headers=admin_headers)
    assert response.status_code == 200
    payload = response.json()
    stage_keys = [stage["key"] for stage in payload["stages"]]
    assert stage_keys == [
        "proposals",
        "research",
        "scripts",
        "visuals",
        "audio",
        "video",
        "shorts",
        "publishing",
    ]
    for stage in payload["stages"]:
        assert stage["total"] == sum(stage["by_status"].values())
        assert isinstance(stage["label"], str) and stage["label"]
        assert stage["href"] is None or isinstance(stage["href"], str)
    assert "niche" in payload
    if payload["niche"] is not None:
        assert isinstance(payload["niche"]["target_audience"], str)
        assert isinstance(payload["niche"]["category_names"], list)

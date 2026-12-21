from __future__ import annotations

import json
import uuid
from typing import Any

import httpx
import pytest
from app.models import NarrationBlock, ScriptProject, ScriptRun
from app.services.llm import gemini_provider
from app.services.llm.base import LLMMessage, LLMRequest, LLMResponse
from app.services.llm.errors import ErrorCategory, ProviderError
from app.services.llm.gemini_provider import GeminiProvider
from pydantic import SecretStr
from sqlalchemy import delete, select

from tests.test_storytelling import _structured_response, seed_ready_research_input


async def _story_approved_project(client, admin_headers, app, behavior) -> tuple[str, Any]:
    proposal_id, dossier_id, claim_id = await seed_ready_research_input(app)

    def respond(request: LLMRequest) -> Any:
        override = behavior(request)
        if override is not None:
            return override
        return LLMResponse(
            content=json.dumps(_structured_response(request, str(claim_id))),
            provider="openai",
            model="mock",
            duration_ms=1.0,
            fallback_used=False,
            request_id=request.request_id,
        )

    for provider in app.state.test_providers.values():
        provider.behavior = respond
    create = await client.post(
        "/api/v1/scripts/projects",
        headers={**admin_headers, "Idempotency-Key": f"fb-create-{uuid.uuid4()}"},
        json={
            "proposal_id": str(proposal_id),
            "research_dossier_id": str(dossier_id),
            "config": {
                "target_runtime_minutes": 1,
                "preferred_chapter_count": 2,
                "allow_model_processing": True,
            },
        },
    )
    assert create.status_code == 201, create.text
    project_id = create.json()["id"]
    from app.intelligence.worker import IntelligenceWorker

    worker = IntelligenceWorker(app.state.intelligence_service, worker_id="fb-worker")
    await client.post(
        f"/api/v1/scripts/projects/{project_id}/start",
        headers={**admin_headers, "Idempotency-Key": f"fb-start-{project_id}"},
    )
    assert await worker.run_once() is True
    approve = await client.post(
        f"/api/v1/scripts/projects/{project_id}/narrative/approve",
        headers={**admin_headers, "Idempotency-Key": f"fb-story-{project_id}"},
        json={"note": "Structure approved."},
    )
    assert approve.status_code == 202, approve.text
    return project_id, worker


@pytest.mark.asyncio
async def test_scriptwriter_writes_structural_draft_when_model_is_rate_limited(
    client: httpx.AsyncClient, admin_headers: dict[str, str], app
) -> None:
    def behavior(request: LLMRequest) -> Any:
        if request.purpose == "phase4_documentary_scriptwriter":
            return ProviderError("openai", ErrorCategory.RATE_LIMIT, retryable=False)
        return None

    project_id, worker = await _story_approved_project(client, admin_headers, app, behavior)
    assert await worker.run_once() is True
    detail = (
        await client.get(f"/api/v1/scripts/projects/{project_id}", headers=admin_headers)
    ).json()
    assert detail["project"]["status"] != "failed"
    chapters = detail["active_version"]["chapters"]
    assert len(chapters) == 2
    assert all(chapter["narration_blocks"] for chapter in chapters)


@pytest.mark.asyncio
async def test_approve_anyway_after_failure_with_no_narration_writes_and_approves(
    client: httpx.AsyncClient, admin_headers: dict[str, str], app
) -> None:
    project_id, worker = await _story_approved_project(
        client, admin_headers, app, lambda request: None
    )
    assert await worker.run_once() is True
    # Simulate the production failure: the scriptwriter stage failed and nothing
    # was persisted for the version.
    async with app.state.database.session_factory() as session:
        project = await session.get(ScriptProject, uuid.UUID(project_id))
        run = await session.get(ScriptRun, project.active_run_id)
        version_id = project.active_version_id
        state = dict(run.state_json or {})
        state["chapters"] = []
        state["scene_plan"] = {}
        state["error_summary"] = {
            "documentary_scriptwriter": {
                "category": "script_agent_unavailable",
                "message": "rate_limit",
            }
        }
        run.state_json = state
        project.status = "failed"
        project.error_summary = {}
        from app.models import ScriptChapter, ScriptScene

        chapter_ids = select(ScriptChapter.id).where(ScriptChapter.version_id == version_id)
        await session.execute(
            delete(NarrationBlock).where(NarrationBlock.chapter_id.in_(chapter_ids))
        )

        await session.execute(delete(ScriptScene).where(ScriptScene.version_id == version_id))
        await session.execute(delete(ScriptChapter).where(ScriptChapter.version_id == version_id))
        await session.commit()

    approved = await client.post(
        f"/api/v1/scripts/projects/{project_id}/approve",
        headers={**admin_headers, "Idempotency-Key": f"fb-final-{project_id}"},
        json={
            "note": "Proceed anyway.",
            "override": True,
            "override_reason": "Proceed anyway with the fallback draft.",
        },
    )
    assert approved.status_code == 202, approved.text
    assert approved.json()["project"]["status"] == "approved"
    detail = (
        await client.get(f"/api/v1/scripts/projects/{project_id}", headers=admin_headers)
    ).json()
    assert detail["active_version"]["chapters"]
    assert detail["active_version"]["scenes"]
    listed = await client.get(
        "/api/v1/scripts/projects", params={"status": "approved"}, headers=admin_headers
    )
    assert project_id in {item["id"] for item in listed.json()["items"]}
    for path in ("/api/v1/visual/projects", "/api/v1/audio/projects"):
        studio = await client.post(
            path,
            headers={**admin_headers, "Idempotency-Key": f"fb-{path[8:13]}-{project_id}"},
            json={"script_project_id": project_id},
        )
        assert studio.status_code in (200, 201), (path, studio.text)
    async with app.state.database.session_factory() as session:
        count = len(list((await session.scalars(select(NarrationBlock))).all()))
    assert count > 0


@pytest.mark.asyncio
async def test_gemini_rotates_models_when_daily_quota_is_exhausted() -> None:
    gemini_provider._exhausted_until.clear()
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if "gemini-flash-latest:" in request.url.path:
            return httpx.Response(
                429,
                json={
                    "error": {
                        "status": "RESOURCE_EXHAUSTED",
                        "message": "Quota exceeded. Please retry in 11h1m19.9s.",
                    }
                },
            )
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "ok"}]}}]})

    provider = GeminiProvider(
        api_key=SecretStr("k"),
        model="gemini-flash-latest",
        timeout_seconds=5,
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    request = LLMRequest(purpose="t", messages=(LLMMessage(role="user", content="hi"),))
    first = await provider.generate(request)
    assert first.content == "ok" and first.model == "gemini-3-flash-preview"
    second_provider = GeminiProvider(
        api_key=SecretStr("k"),
        model="gemini-flash-latest",
        timeout_seconds=5,
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    await second_provider.generate(request)
    # The exhausted model is skipped without another request.
    assert sum("gemini-flash-latest:" in path for path in calls) == 1
    gemini_provider._exhausted_until.clear()


def test_title_craft_never_cuts_mid_word_and_ranks_specific_titles_first() -> None:
    from app.core.youtube_craft import clean_subject, fit_title, rank_titles
    from app.intelligence.agents import ContentStrategistAgent, _ProposalAgentInput

    topic = "UFO Sightings: Decoding The Latest News And Theories"
    assert clean_subject(topic) == "UFO Sightings"
    assert fit_title(f"What Nobody Tells You About {topic}").endswith("Decoding")
    ranked = rank_titles([f"What Nobody Tells You About {topic}"[:72], "Why UFO Sightings Spiked"])
    assert ranked[0].title == "Why UFO Sightings Spiked"

    payload = _ProposalAgentInput(
        niche_label="UFO & Unexplained",
        topic=topic,
        category="UFO",
        subcategory=None,
        story_angle="",
        rationale="",
        target_audience="General",
        score=None,
        confidence="low",
        trend_types=[],
        competitor_observations=[],
        content_gaps=[],
        sources=[],
    )
    content = ContentStrategistAgent._template_fallback(payload)
    assert len(content.working_title) <= 60
    assert "Decoding" not in content.working_title
    assert all(len(concept.title) <= 60 for concept in content.title_concepts)

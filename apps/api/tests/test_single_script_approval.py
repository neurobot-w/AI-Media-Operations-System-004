"""A script is approved once, when it is finished. The story plan no longer stops for a person."""

from __future__ import annotations

import json
import uuid

import httpx
import pytest
from app.services.llm.base import LLMRequest, LLMResponse

from tests.test_storytelling import _structured_response, seed_ready_research_input


@pytest.mark.asyncio
async def test_script_is_written_without_a_story_structure_approval(
    client: httpx.AsyncClient, admin_headers: dict[str, str], app
) -> None:
    settings = app.state.settings
    object.__setattr__(settings, "script_story_approval_required", False)
    proposal_id, dossier_id, claim_id = await seed_ready_research_input(app)

    def respond(request: LLMRequest) -> LLMResponse:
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
        headers={**admin_headers, "Idempotency-Key": f"one-create-{uuid.uuid4()}"},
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

    worker = IntelligenceWorker(app.state.intelligence_service, worker_id="one-worker")
    await client.post(
        f"/api/v1/scripts/projects/{project_id}/start",
        headers={**admin_headers, "Idempotency-Key": f"one-start-{project_id}"},
    )
    assert await worker.run_once() is True
    detail = (
        await client.get(f"/api/v1/scripts/projects/{project_id}", headers=admin_headers)
    ).json()
    # One pass of the worker goes from the plan to written narration: it never waits on
    # the structure, and what is left for a person is the finished script.
    assert detail["project"]["status"] != "awaiting_story_approval"
    chapters = detail["active_version"]["chapters"]
    assert chapters and all(chapter["narration_blocks"] for chapter in chapters)
    assert detail["project"]["status"] in {"awaiting_final_approval", "requires_correction"}

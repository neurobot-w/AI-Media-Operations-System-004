from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from app.models import (
    DiscoveryRun,
    DocumentaryProposal,
    IntelligenceJob,
    NarrationBlock,
    ResearchClaim,
    ResearchDossier,
    ResearchRun,
    ScriptApprovalEvent,
    ScriptProject,
    ScriptRun,
    ScriptScene,
    ScriptVersion,
    TopicCandidate,
    TopicCluster,
)
from app.services.llm.base import LLMRequest, LLMResponse
from httpx import AsyncClient
from sqlalchemy import func, select


def _chapter_payload(chapter_key: str, title: str, claim_id: str) -> dict[str, Any]:
    return {
        "chapter_key": chapter_key,
        "title": title,
        "purpose": f"Establish the documented context for {title.lower()}.",
        "main_question": "What does the research record support?",
        "event_summaries": ["The research claim is explicitly attributed."],
        "essential_claim_ids": [claim_id],
        "audience_understanding": "Separate the documented record from interpretation.",
        "emotional_or_intellectual_function": "Build context without implying unsupported motives.",
        "transition_to_next": "Carry the central question into the next chapter.",
        "estimated_duration_seconds": 30,
        "word_allocation": 68,
    }


def _structured_response(request: LLMRequest, claim_id: str) -> dict[str, Any]:
    chapter_keys = ["chapter-01", "chapter-02"]
    purpose = request.purpose
    if purpose == "phase4_research_to_narrative":
        return {
            "subject": "A bounded documentary test",
            "central_question": "What does the research record support?",
            "evidence_findings": [
                {
                    "claim_id": claim_id,
                    "source_ids": [],
                    "relevance": "essential_understanding",
                    "narrative_summary": (
                        "A human-reviewed claim is linked to the approved research dossier."
                    ),
                    "qualification": (
                        "The linked record is an editorial lead, not proof of historical truth."
                    ),
                }
            ],
            "limitations": ["The test dossier does not establish historical truth."],
            "analysis_method": "llm",
        }
    if purpose == "phase4_narrative_architecture":
        return {
            "selected_approach": "question_driven",
            "approach_rationale": "Use the dossier's central question and retain explicit limits.",
            "central_question": "What does the research record support?",
            "premise": "Examine how the linked record answers a bounded question.",
            "thesis": "The current dossier supports a limited, qualified account.",
            "viewer_takeaway": "Distinguish the source record from what remains uncertain.",
            "storytelling_perspective": "Measured, evidence-conscious narration.",
            "narrative_boundaries": ["Do not infer unsupported motives or causation."],
            "establishes": ["The question", "The source limitations"],
            "unresolved_uncertainties": ["Additional independent corroboration may be needed."],
            "alternatives": [
                {
                    "approach": "chronological",
                    "rationale": "A date-led structure could foreground sequence.",
                    "tradeoff": "It may obscure the central question.",
                },
                {
                    "approach": "investigative",
                    "rationale": "An inquiry-led structure could foreground source gaps.",
                    "tradeoff": "It may delay basic context.",
                },
            ],
            "opening_hook_direction": "Open with the central question and a directly linked claim.",
            "opening_sequence": "State the question and establish the source limits.",
            "ending_concept": "Return to what the evidence can and cannot establish.",
            "chapters": [
                _chapter_payload(chapter_keys[0], "The question", claim_id),
                _chapter_payload(chapter_keys[1], "The record", claim_id),
            ],
            "analysis_method": "llm",
        }
    if purpose == "phase4_audience_retention":
        approaches = [
            "turning_point",
            "unresolved_question",
            "documented_contrast",
            "consequential_decision",
            "unexpected_outcome",
        ]
        return {
            "hook_concepts": [
                {
                    "hook_id": f"hook-{index + 1}",
                    "approach": approach,
                    "concept": (
                        "Introduce the linked claim as a question, not a dramatic reconstruction."
                    ),
                    "viewer_learns": "The dossier contains one attributed, human-reviewed claim.",
                    "question_created": "What does the record support?",
                    "narrative_promise": "Review the record and its limits.",
                    "relevance": "Directly addresses the approved central question.",
                    "supporting_claim_ids": [claim_id],
                    "avoid": ["Invented dialogue", "Unsupported motives"],
                }
                for index, approach in enumerate(approaches)
            ],
            "selected_hook_id": "hook-1",
            "selection_rationale": "This option most directly connects to the bounded question.",
            "chapter_plans": [
                {
                    "chapter_key": chapter_key,
                    "viewer_question": "What does the research record support?",
                    "narrative_promise": "Explain the source and its limits.",
                    "key_information": ["The dossier contains one reviewed claim."],
                    "curiosity_or_tension": "The extent of the available evidence remains open.",
                    "possible_confusion": ["A source claim is not proof."],
                    "planned_resolution": "Separate the record from interpretation.",
                    "transition_mechanism": "Carry the question into the next section.",
                }
                for chapter_key in chapter_keys
            ],
            "analysis_method": "llm",
        }
    if purpose == "phase4_documentary_scriptwriter":
        payload = json.loads(request.messages[-1].content.split("\n", 1)[1])
        chapter_key = payload["chapter"]["chapter_key"]
        return {
            "chapter_key": chapter_key,
            "narration": [
                {
                    "block_key": "block-01",
                    "paragraph_order": 0,
                    # Each chapter says something new: the editorial gate blocks a
                    # chapter that only repeats an earlier one.
                    "text": (
                        "The research file contains a human-reviewed claim linked to this chapter. "
                        "That record gives us a starting point, but it does not establish "
                        "the whole "
                        "history. We will distinguish the source's statement from interpretation, "
                        "and keep uncertainty visible as we examine what the evidence can support."
                        if chapter_key.endswith("1")
                        else "A second witness changes the picture: the ledger from that winter "
                        "names a buyer nobody had traced. Whether he paid is the open question, "
                        "and the archive answers it only in part."
                    ),
                    "claim_ids": [claim_id],
                    "qualifications": [
                        "The cited claim does not independently establish historical truth."
                    ],
                    "delivery_notes": "Measured pace; emphasize the evidence boundary.",
                }
            ],
            "chapter_ending": "The next question is what else the record can show.",
            "continuity_note": "Keep the claim's scope explicit.",
        }
    if purpose == "phase4_scene_sequence_planner":
        return {
            "scenes": [
                {
                    "scene_key": f"scene-{index + 1:02d}",
                    "chapter_key": chapter_key,
                    "narration_block_keys": [f"{chapter_key}:block-01"],
                    "title": "Evidence boundary",
                    "purpose": "Explain the difference between a source claim and a conclusion.",
                    "visual_intention": (
                        "Use a restrained text card after verifying the source record."
                    ),
                    "visual_category": "on_screen_text",
                    "estimated_duration_seconds": 20,
                    "claim_ids": [claim_id],
                    "factual_constraints": [
                        "Do not imply that an archival visual has been verified."
                    ],
                    "animation_opportunities": [],
                    "transition": "Return to the documentary question.",
                }
                for index, chapter_key in enumerate(chapter_keys)
            ],
            "analysis_method": "llm",
            "limitations": [
                "Scene directions are concepts, not generated media or verified assets."
            ],
        }
    if purpose == "phase4_editorial_voice_review":
        return {
            "summary": "Narration reviewed for clarity, pace and qualifications.",
            "issues": [],
            "revised_blocks": [],
            "analysis_method": "llm",
        }
    if purpose == "phase4_script_integrity":
        return {
            "status": "PASS",
            "claim_coverage": {"blocks_with_claim_references": 2},
            "issues": [],
            "required_qualifications": [],
            "open_research_requests": [],
            "disclaimers": [],
            "analysis_method": "llm",
        }
    raise AssertionError(f"Unexpected structured generation purpose: {purpose}")


async def seed_ready_research_input(
    app, *, proposal_status: str = "approved"
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    run_id = uuid.uuid4()
    cluster_id = uuid.uuid4()
    candidate_id = uuid.uuid4()
    proposal_id = uuid.uuid4()
    dossier_id = uuid.uuid4()
    claim_id = uuid.uuid4()
    now = datetime.now(UTC)
    async with app.state.database.session_factory() as session:
        session.add(
            DiscoveryRun(
                id=run_id,
                status="completed",
                request_data={},
                config_snapshot={},
                stage_status={},
                state_json={},
                error_summary={},
                created_at=now,
                completed_at=now,
            )
        )
        session.add(
            TopicCluster(
                id=cluster_id,
                normalized_key=f"phase4-topic-{proposal_id}",
                label="A bounded documentary test",
                related_subjects=["documentary"],
            )
        )
        await session.flush()
        session.add(
            TopicCandidate(
                id=candidate_id,
                run_id=run_id,
                cluster_id=cluster_id,
                normalized_key=f"phase4-candidate-{proposal_id}",
                working_title="A bounded documentary test",
                related_subjects=["documentary"],
                trend_types=["evergreen"],
                trend_metrics={},
            )
        )
        await session.flush()
        session.add(
            DocumentaryProposal(
                id=proposal_id,
                candidate_id=candidate_id,
                run_id=run_id,
                working_title="A bounded documentary test",
                status=proposal_status,
                content={
                    "central_question": "What does the research record support?",
                    "recommended_angle": "Keep the claim's scope and evidence limits visible.",
                    "research_plan": {"questions_to_investigate": ["What does the record say?"]},
                },
                generation_method="evidence_rules",
                confidence="low",
            )
        )
        dossier = ResearchDossier(
            id=dossier_id,
            proposal_id=proposal_id,
            title="A bounded documentary test",
            status="reviewed",
            connector_selection=[],
            allow_model_processing=False,
            readiness={
                "can_approve": True,
                "limitations": ["Readiness does not certify historical truth."],
            },
            review_outcome="ready_for_future_development",
            reviewed_at=now,
            review_note="Ready for a bounded Phase 4 test.",
        )
        session.add(dossier)
        await session.flush()
        research_run = ResearchRun(
            dossier_id=dossier.id,
            status="completed",
            current_node="completed",
            progress=1.0,
            stage_status={},
            state_json={},
            attempt_count=1,
            error_summary={},
            external_request_count=0,
            model_call_count=0,
            input_tokens=0,
            output_tokens=0,
            started_at=now,
            completed_at=now,
        )
        session.add(research_run)
        session.add(
            ResearchClaim(
                id=claim_id,
                dossier_id=dossier.id,
                fingerprint=f"phase4-claim-{claim_id}",
                text="The reviewed test record contains a bounded source assertion.",
                claim_type="source_assertion",
                atomicity_status="atomic",
                review_status="resolved",
                is_material=True,
                scope_note="Use as an attributed source assertion, not a proven historical fact.",
                created_by="human_researcher",
            )
        )
        # A script needs at least six sourced claims; five more context assertions.
        for number in range(5):
            session.add(
                ResearchClaim(
                    dossier_id=dossier.id,
                    fingerprint=f"phase4-context-{claim_id}-{number}",
                    text=f"The reviewed test record holds supporting detail number {number + 2}.",
                    claim_type="source_assertion",
                    atomicity_status="candidate",
                    review_status="unreviewed",
                    is_material=True,
                    scope_note="Context only.",
                    created_by="agent",
                )
            )
        await session.flush()
        dossier.latest_run_id = research_run.id
        await session.commit()
    return proposal_id, dossier_id, claim_id


@pytest.mark.asyncio
async def test_phase4_requires_explicit_model_processing_consent(
    client: AsyncClient,
    admin_headers: dict[str, str],
    app,
) -> None:
    proposal_id, dossier_id, _ = await seed_ready_research_input(app)
    response = await client.post(
        "/api/v1/scripts/projects",
        headers=admin_headers,
        json={"proposal_id": str(proposal_id), "research_dossier_id": str(dossier_id)},
    )
    assert response.status_code == 409, response.text
    assert "explicitly enable model processing" in response.json()["error"]["message"].casefold()
    async with app.state.database.session_factory() as session:
        assert await session.scalar(select(func.count()).select_from(ScriptProject)) == 0


@pytest.mark.asyncio
async def test_script_studio_runs_from_human_story_approval_to_immutable_final_version(
    client: AsyncClient,
    admin_headers: dict[str, str],
    app,
) -> None:
    proposal_id, dossier_id, claim_id = await seed_ready_research_input(app)

    def respond(request: LLMRequest) -> LLMResponse:
        payload = _structured_response(request, str(claim_id))
        return LLMResponse(
            content=json.dumps(payload),
            provider="openai",
            model="mock-openai-model",
            duration_ms=2.0,
            fallback_used=False,
            request_id=request.request_id,
            input_tokens=80,
            output_tokens=120,
        )

    for provider in app.state.test_providers.values():
        provider.behavior = respond

    create = await client.post(
        "/api/v1/scripts/projects",
        headers={**admin_headers, "Idempotency-Key": "phase4-create-project"},
        json={
            "proposal_id": str(proposal_id),
            "research_dossier_id": str(dossier_id),
            "config": {
                "target_runtime_minutes": 1,
                "preferred_chapter_count": 2,
                "words_per_minute": 135,
                "allow_model_processing": True,
            },
        },
    )
    assert create.status_code == 201, create.text
    project_id = create.json()["id"]
    assert create.json()["research_readiness"] == "ready_for_script_development"

    start = await client.post(
        f"/api/v1/scripts/projects/{project_id}/start",
        headers={**admin_headers, "Idempotency-Key": "phase4-start-project"},
    )
    assert start.status_code == 202, start.text
    assert start.json()["project"]["status"] == "queued"

    from app.intelligence.worker import IntelligenceWorker

    worker = IntelligenceWorker(app.state.intelligence_service, worker_id="phase4-test-worker")
    assert await worker.run_once() is True

    detail_response = await client.get(
        f"/api/v1/scripts/projects/{project_id}", headers=admin_headers
    )
    assert detail_response.status_code == 200, detail_response.text
    detail = detail_response.json()
    assert detail["project"]["status"] == "awaiting_story_approval"
    assert detail["active_version"]["version_number"] == 1
    assert len(detail["active_version"]["architecture"]["alternatives"]) == 2
    assert len(detail["active_version"]["retention_blueprint"]["hook_concepts"]) == 5
    assert detail["latest_run"]["stage_status"]["story_approval_checkpoint"] == "completed"
    assert detail["latest_run"]["status"] == "awaiting_story_approval"

    narrative_revision = await client.post(
        f"/api/v1/scripts/projects/{project_id}/narrative/revise",
        headers={**admin_headers, "Idempotency-Key": "phase4-revise-narrative"},
        json={
            "central_question": "What can this reviewed record tell us?",
            "revision_note": "Narrow the question.",
        },
    )
    assert narrative_revision.status_code == 202, narrative_revision.text
    assert narrative_revision.json()["project"]["version_number"] == 2
    assert narrative_revision.json()["project"]["status"] == "queued"

    assert await worker.run_once() is True
    detail = (
        await client.get(f"/api/v1/scripts/projects/{project_id}", headers=admin_headers)
    ).json()
    assert detail["project"]["status"] == "awaiting_story_approval"
    assert detail["active_version"]["version_number"] == 2

    approve_story = await client.post(
        f"/api/v1/scripts/projects/{project_id}/narrative/approve",
        headers={**admin_headers, "Idempotency-Key": "phase4-approve-story"},
        json={"note": "The narrative structure is approved for bounded script generation."},
    )
    assert approve_story.status_code == 202, approve_story.text
    assert await worker.run_once() is True

    detail_response = await client.get(
        f"/api/v1/scripts/projects/{project_id}", headers=admin_headers
    )
    assert detail_response.status_code == 200, detail_response.text
    detail = detail_response.json()
    # The two-paragraph fixture script is far too thin to earn editorial approval.
    assert detail["project"]["status"] == "requires_correction"
    active_version = detail["active_version"]
    assert active_version["version_number"] == 2
    quality = (
        await client.get(f"/api/v1/scripts/projects/{project_id}/quality", headers=admin_headers)
    ).json()
    assert quality["assessed"] and not quality["approved"]
    assert quality["status"] == "NOT APPROVED — EDITORIAL REVIEW REQUIRED"
    assert len(quality["quality"]["categories"]) == 10
    assert quality["quality"]["revision_cycles"] <= 3
    assert quality["quality"]["checklist"]
    assert active_version["word_count"] >= 50
    assert len(active_version["chapters"]) == 2
    assert all(chapter["narration_blocks"] for chapter in active_version["chapters"])
    assert len(active_version["scenes"]) == 2
    assert active_version["integrity_report"]["status"] == "PASS_WITH_REQUIRED_QUALIFICATIONS"
    assert all(
        block["claim_ids"] == [str(claim_id)]
        for chapter in active_version["chapters"]
        for block in chapter["narration_blocks"]
    )
    assert detail["claim_coverage"]["blocks_with_claim_references"] == 2
    assert {agent["agent_name"] for agent in detail["agents"]} >= {
        "documentary_scriptwriter",
        "scene_sequence_planner",
        "editorial_voice_quality",
        "script_integrity",
    }

    export = await client.get(
        f"/api/v1/scripts/projects/{project_id}/export", headers=admin_headers
    )
    assert export.status_code == 200, export.text
    assert export.json()["content"]["version"]["content_hash"] == active_version["content_hash"]
    assert (
        "not certification of historical truth" in export.json()["content"]["integrity_disclaimer"]
    )

    # Production receives only approved scripts: an unapproved one is refused...
    refused = await client.post(
        f"/api/v1/scripts/projects/{project_id}/approve",
        headers={**admin_headers, "Idempotency-Key": "phase4-final-approval-refused"},
        json={"note": "Human editorial review complete."},
    )
    assert refused.status_code == 409, refused.text
    assert "NOT APPROVED" in refused.text
    no_reason = await client.post(
        f"/api/v1/scripts/projects/{project_id}/approve",
        headers={**admin_headers, "Idempotency-Key": "phase4-final-approval-no-reason"},
        json={"note": "Human editorial review complete.", "override": True},
    )
    assert no_reason.status_code == 409, no_reason.text
    # ...unless a person overrides it, in writing.
    final_approval = await client.post(
        f"/api/v1/scripts/projects/{project_id}/approve",
        headers={**admin_headers, "Idempotency-Key": "phase4-final-approval"},
        json={
            "note": "Human editorial review complete.",
            "override": True,
            "override_reason": "Fixture script approved for the pipeline test.",
        },
    )
    assert final_approval.status_code == 202, final_approval.text
    assert final_approval.json()["project"]["status"] == "approved"

    async with app.state.database.session_factory() as session:
        project = await session.get(ScriptProject, uuid.UUID(project_id))
        version = await session.get(ScriptVersion, uuid.UUID(active_version["id"]))
        script_run = await session.get(ScriptRun, project.active_run_id)
        job = await session.scalar(
            select(IntelligenceJob).where(IntelligenceJob.script_project_id == project.id)
        )
        blocks = list((await session.scalars(select(NarrationBlock))).all())
        scenes = list((await session.scalars(select(ScriptScene))).all())
        approval_count = await session.scalar(
            select(func.count())
            .select_from(ScriptApprovalEvent)
            .where(ScriptApprovalEvent.project_id == project.id)
        )
    assert project is not None and project.status == "approved"
    assert version is not None and version.status == "approved" and version.approved_at is not None
    assert script_run is not None and script_run.status == "completed"
    assert job is not None and job.job_type == "script_development" and job.status == "completed"
    assert len(blocks) == 2 and len(scenes) == 2
    assert approval_count == 4

    original_content_hash = active_version["content_hash"]
    block_id = active_version["chapters"][0]["narration_blocks"][0]["id"]
    revision_response = await client.post(
        f"/api/v1/scripts/projects/{project_id}/revise",
        headers={**admin_headers, "Idempotency-Key": "phase4-revise-approved-version"},
        json={
            "base_version_id": active_version["id"],
            "changes": [
                {
                    "block_id": block_id,
                    "text": (
                        "A human editor revised this narration while retaining the existing "
                        "dossier claim reference and its qualification."
                    ),
                }
            ],
            "revision_notes": (
                "Create a separate editorial revision; preserve the approved version."
            ),
        },
    )
    assert revision_response.status_code == 202, revision_response.text
    assert revision_response.json()["project"]["version_number"] == 3
    assert revision_response.json()["project"]["status"] == "queued"
    assert revision_response.json()["project"]["active_version_id"] != active_version["id"]

    async with app.state.database.session_factory() as session:
        immutable_version = await session.get(ScriptVersion, uuid.UUID(active_version["id"]))
    assert immutable_version is not None
    assert immutable_version.status == "approved"
    assert immutable_version.content_hash == original_content_hash


@pytest.mark.asyncio
async def test_phase4_rejects_unapproved_proposals_and_unready_dossiers(
    client: AsyncClient,
    admin_headers: dict[str, str],
    app,
) -> None:
    proposal_id, dossier_id, _ = await seed_ready_research_input(app, proposal_status="draft")
    response = await client.post(
        "/api/v1/scripts/projects",
        headers=admin_headers,
        json={
            "proposal_id": str(proposal_id),
            "research_dossier_id": str(dossier_id),
            "config": {"allow_model_processing": True},
        },
    )
    assert response.status_code == 409
    assert "human-approved" in response.json()["error"]["message"]

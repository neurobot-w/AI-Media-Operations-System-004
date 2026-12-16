from __future__ import annotations

import uuid

import pytest
from app.connectors.research import ResearchDocumentFetcher, canonical_public_url
from app.intelligence.worker import IntelligenceWorker
from app.models import (
    DiscoveryRun,
    DocumentaryProposal,
    IntelligenceJob,
    ResearchAgentRun,
    ResearchClaim,
    ResearchClaimEvidence,
    ResearchDossier,
    ResearchRun,
    ResearchSource,
    TopicCandidate,
    TopicCluster,
)
from httpx import AsyncClient
from sqlalchemy import select


async def seed_proposal(app, *, status: str = "approved") -> uuid.UUID:
    run_id = uuid.uuid4()
    cluster_id = uuid.uuid4()
    candidate_id = uuid.uuid4()
    proposal_id = uuid.uuid4()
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
            )
        )
        session.add(
            TopicCluster(
                id=cluster_id,
                normalized_key=f"phase3-topic-{proposal_id}",
                label="Canal history",
                related_subjects=["trade"],
            )
        )
        await session.flush()
        session.add(
            TopicCandidate(
                id=candidate_id,
                run_id=run_id,
                cluster_id=cluster_id,
                normalized_key=f"phase3-candidate-{proposal_id}",
                working_title="How a canal reshaped regional trade",
                related_subjects=["trade"],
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
                working_title="How a canal reshaped regional trade",
                status=status,
                content={
                    "central_question": "How did canal access change regional trade?",
                    "recommended_angle": "Compare shipping records and attributed interpretations.",
                    "research_plan": {
                        "questions_to_investigate": ["Which records describe canal access?"],
                        "disputed_points": ["How quickly did trade patterns change?"],
                        "caution_claims": ["Avoid assigning single-event causation."],
                    },
                },
                generation_method="template",
                confidence="low",
            )
        )
        await session.commit()
    return proposal_id


@pytest.mark.asyncio
async def test_phase3_requires_approved_phase2_proposal(
    client: AsyncClient,
    admin_headers: dict[str, str],
    app,
) -> None:
    proposal_id = await seed_proposal(app, status="draft")
    response = await client.post(
        "/api/v1/research/dossiers",
        headers={**admin_headers, "Idempotency-Key": "phase3-draft-rejected"},
        json={"proposal_id": str(proposal_id), "connectors": [], "allow_model_processing": False},
    )
    assert response.status_code == 409, response.text
    assert "human-approved Phase 2 proposal" in response.json()["error"]["message"]
    async with app.state.database.session_factory() as session:
        count = await session.scalar(select(ResearchDossier.id))
    assert count is None


@pytest.mark.asyncio
async def test_dossier_runs_durably_and_records_claim_provenance_and_review(
    client: AsyncClient,
    admin_headers: dict[str, str],
    app,
) -> None:
    proposal_id = await seed_proposal(app)
    created = await client.post(
        "/api/v1/research/dossiers",
        headers={**admin_headers, "Idempotency-Key": "phase3-create-approved"},
        json={"proposal_id": str(proposal_id), "connectors": [], "allow_model_processing": False},
    )
    assert created.status_code == 202, created.text
    dossier_id = uuid.UUID(created.json()["id"])
    assert created.json()["proposal_id"] == str(proposal_id)
    assert created.json()["status"] == "queued"
    assert created.json()["latest_run"]["status"] == "queued"

    duplicate = await client.post(
        "/api/v1/research/dossiers",
        headers={**admin_headers, "Idempotency-Key": "phase3-create-approved-repeat"},
        json={"proposal_id": str(proposal_id), "connectors": [], "allow_model_processing": False},
    )
    assert duplicate.status_code == 202
    assert duplicate.json()["id"] == str(dossier_id)

    async with app.state.database.session_factory() as session:
        job = await session.scalar(
            select(IntelligenceJob).where(IntelligenceJob.research_dossier_id == dossier_id)
        )
    assert job is not None and job.job_type == "research_dossier" and job.status == "queued"

    worker = IntelligenceWorker(app.state.intelligence_service, worker_id="phase3-test-worker")
    assert await worker.run_once() is True

    detail_response = await client.get(
        f"/api/v1/research/dossiers/{dossier_id}", headers=admin_headers
    )
    assert detail_response.status_code == 200, detail_response.text
    detail = detail_response.json()
    assert detail["dossier"]["status"] == "ready_for_review"
    assert detail["proposal"]["id"] == str(proposal_id)
    assert detail["dossier"]["progress"] == 1.0
    assert len(detail["agents"]) == 6
    assert all(agent["status"] == "completed" for agent in detail["agents"])
    assert all(agent["analysis_method"] == "rules" for agent in detail["agents"])
    assert any(
        gate["key"] == "historical_truth" and gate["status"] == "not_automated"
        for gate in detail["dossier"]["readiness"]["gates"]
    )
    # Gates are advisory: gaps are reported but the human can still approve.
    assert detail["dossier"]["readiness"]["can_approve"] is True
    assert detail["dossier"]["readiness"]["open_gap_count"] > 0
    assert (
        "not a fact-check certification"
        in " ".join(detail["dossier"]["readiness"]["limitations"]).casefold()
    )

    source_response = await client.post(
        f"/api/v1/research/dossiers/{dossier_id}/sources",
        headers={**admin_headers, "Idempotency-Key": "phase3-source-manual"},
        json={
            "title": "A primary archive record <script>alert(1)</script>",
            "url": "https://archive.example.org/records/18",
            "publisher": "National Archive",
            "source_type": "primary_source",
            "excerpt": "The canal opened to commercial shipping on 17 November 1869.",
            "fetch_public_url": False,
        },
    )
    assert source_response.status_code == 201, source_response.text
    source = source_response.json()
    assert source["provider"] == "user_source"
    assert source["independence_group"] == "domain:example.org"

    bad_claim = await client.post(
        f"/api/v1/research/dossiers/{dossier_id}/claims",
        headers={**admin_headers, "Idempotency-Key": "phase3-bad-claim-quote"},
        json={
            "text": "The canal opened in 1869.",
            "claim_type": "historical_fact",
            "is_material": True,
            "scope_note": "Opening date claim",
            "citations": [
                {
                    "source_id": source["id"],
                    "quote": "The record proves this happened.",
                    "locator": "Page 18",
                    "relationship": "supports",
                    "confidence": "low",
                    "rationale": "Test that an ungrounded quote is refused.",
                }
            ],
        },
    )
    assert bad_claim.status_code == 409
    assert "match the stored excerpt" in bad_claim.json()["error"]["message"]

    claim_response = await client.post(
        f"/api/v1/research/dossiers/{dossier_id}/claims",
        headers={**admin_headers, "Idempotency-Key": "phase3-claim-with-quote"},
        json={
            "text": "The canal opened in 1869.",
            "claim_type": "historical_fact",
            "is_material": True,
            "scope_note": (
                "Opening date claim; check whether this source is precise about event scope."
            ),
            "citations": [
                {
                    "source_id": source["id"],
                    "quote": "The canal opened to commercial shipping on 17 November 1869.",
                    "locator": "Catalog record 18, date field",
                    "relationship": "supports",
                    "confidence": "low",
                    "rationale": (
                        "The quotation is a source assertion, not independent verification."
                    ),
                }
            ],
        },
    )
    assert claim_response.status_code == 201, claim_response.text
    claim = claim_response.json()
    assert claim["review_status"] == "unreviewed"
    assert claim["atomicity_status"] == "candidate"
    assert len(claim["evidence"]) == 1

    async with app.state.database.session_factory() as session:
        source_row = await session.get(ResearchSource, uuid.UUID(source["id"]))
        claim_row = await session.get(ResearchClaim, uuid.UUID(claim["id"]))
        citation_links = list(
            (
                await session.scalars(
                    select(ResearchClaimEvidence).where(
                        ResearchClaimEvidence.claim_id == uuid.UUID(claim["id"])
                    )
                )
            ).all()
        )
        research_run = await session.scalar(
            select(ResearchRun).where(ResearchRun.dossier_id == dossier_id)
        )
        agent_runs = list(
            (
                await session.scalars(
                    select(ResearchAgentRun).where(ResearchAgentRun.run_id == research_run.id)
                )
            ).all()
        )
    assert source_row is not None
    assert claim_row is not None
    assert citation_links and citation_links[0].added_by == "human_researcher"
    assert research_run is not None and research_run.status == "completed"
    assert len(agent_runs) == 6
    assert all(agent.input_tokens == 0 and agent.output_tokens == 0 for agent in agent_runs)

    review = await client.post(
        f"/api/v1/research/dossiers/{dossier_id}/review",
        headers={**admin_headers, "Idempotency-Key": "phase3-needs-more-review"},
        json={
            "outcome": "needs_more_research",
            "note": "Add independent sources and clarify the date basis.",
            "sensitive_handling_acknowledged": False,
        },
    )
    assert review.status_code == 200, review.text
    assert review.json()["dossier"]["status"] == "needs_more_research"
    assert "no script or media production" in review.json()["message"].casefold()

    approved = await client.post(
        f"/api/v1/research/dossiers/{dossier_id}/review",
        headers={**admin_headers, "Idempotency-Key": "phase3-human-override-ready"},
        json={
            "outcome": "ready_for_future_development",
            "note": "Reviewer approves despite advisory gaps.",
            "sensitive_handling_acknowledged": True,
        },
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["dossier"]["status"] == "reviewed"

    export = await client.get(
        f"/api/v1/research/dossiers/{dossier_id}/export", headers=admin_headers
    )
    assert export.status_code == 200, export.text
    markdown = export.json()["markdown"]
    assert "Claim ledger" in markdown
    assert "National Archive" in markdown
    assert "&lt;script&gt;alert\\(1\\)&lt;/script&gt;" in markdown
    assert "not a certification of historical truth" in markdown
    assert "No script or media production is included" in markdown


@pytest.mark.asyncio
async def test_queued_research_can_be_cancelled_before_worker_claims_it(
    client: AsyncClient,
    admin_headers: dict[str, str],
    app,
) -> None:
    proposal_id = await seed_proposal(app)
    created = await client.post(
        "/api/v1/research/dossiers",
        headers=admin_headers,
        json={"proposal_id": str(proposal_id), "connectors": [], "allow_model_processing": False},
    )
    assert created.status_code == 202, created.text
    dossier_id = uuid.UUID(created.json()["id"])
    cancelled = await client.post(
        f"/api/v1/research/dossiers/{dossier_id}/cancel", headers=admin_headers
    )
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["dossier"]["status"] == "cancelled"
    async with app.state.database.session_factory() as session:
        job = await session.scalar(
            select(IntelligenceJob).where(IntelligenceJob.research_dossier_id == dossier_id)
        )
    assert job is not None and job.status == "cancelled"
    worker = IntelligenceWorker(app.state.intelligence_service, worker_id="phase3-cancel-worker")
    assert await worker.run_once() is False


@pytest.mark.asyncio
async def test_public_document_fetcher_rejects_private_urls_and_credentials() -> None:
    with pytest.raises(ValueError, match="credential-like"):
        canonical_public_url("https://archive.example.org/item?access_token=secret")
    with pytest.raises(ValueError, match="standard HTTP or HTTPS ports"):
        canonical_public_url("https://archive.example.org:8443/item")

    fetcher = ResearchDocumentFetcher()
    with pytest.raises(ValueError, match="Private and reserved source IP"):
        await fetcher._assert_public_host("http://127.0.0.1:8080/private")

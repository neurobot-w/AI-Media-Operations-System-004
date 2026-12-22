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


@pytest.fixture(autouse=True)
def offline_wikipedia(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every dossier searches Wikipedia; keep these tests off the network and repeatable."""
    from app.connectors.research import WikipediaResearchConnector

    async def no_documents(self, query: str, *, max_results: int) -> list:
        return []

    monkeypatch.setattr(WikipediaResearchConnector, "search", no_documents)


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
    # Gates are advisory, except the two a script needs: with no sources there are no
    # claims, so the dossier cannot be approved for a script yet.
    assert detail["dossier"]["readiness"]["can_approve"] is False
    assert detail["dossier"]["readiness"]["gates"][0]["key"] == "evidence_for_a_script"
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

    # A script needs six sourced claims before the dossier can be marked ready.
    for number in range(5):
        extra = await client.post(
            f"/api/v1/research/dossiers/{dossier_id}/claims",
            headers={**admin_headers, "Idempotency-Key": f"phase3-extra-claim-{number}"},
            json={
                "text": f"Canal shipping record {number + 2} dates the opening to 1869.",
                "claim_type": "source_assertion",
                "citations": [
                    {
                        "source_id": source["id"],
                        "quote": "The canal opened to commercial shipping on 17 November 1869.",
                        "locator": f"Catalog record 18, field {number}",
                        "relationship": "supports",
                        "confidence": "low",
                        "rationale": "A source assertion, not independent verification.",
                    }
                ],
            },
        )
        assert extra.status_code == 201, extra.text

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


@pytest.mark.asyncio
async def test_a_couple_of_model_claims_still_get_rule_claims_topped_up(
    client: AsyncClient,
    admin_headers: dict[str, str],
    app,
) -> None:
    # 2026-12-20: one model call found 2 claims, the model was then off, and the rules
    # were skipped because some claims existed. 40 sources ended as 2 claims.
    proposal_id = await seed_proposal(app)
    created = await client.post(
        "/api/v1/research/dossiers",
        headers={**admin_headers, "Idempotency-Key": "phase3-topup"},
        json={"proposal_id": str(proposal_id), "connectors": [], "allow_model_processing": False},
    )
    dossier_id = uuid.UUID(created.json()["id"])
    worker = IntelligenceWorker(app.state.intelligence_service, worker_id="phase3-topup-worker")
    assert await worker.run_once() is True
    excerpt = (
        "The canal opened to commercial shipping on 17 November 1869. "
        "In 1870 the canal carried 486 ships through the regional ports of trade. "
        "Canal tolls rose to 10 francs per ton in 1874 after the company borrowed heavily. "
        "By 1880 trade through the canal reached 2,026 ships a year from British ports. "
        "The company paid its first dividend on canal trade in 1875 to French shareholders. "
        "In 1882 British troops occupied the canal zone to protect regional trade routes. "
        "The Convention of Constantinople in 1888 declared the canal open to all trade."
    )
    source = await client.post(
        f"/api/v1/research/dossiers/{dossier_id}/sources",
        headers={**admin_headers, "Idempotency-Key": "phase3-topup-source"},
        json={
            "title": "Canal trade records",
            "url": "https://archive.example.org/records/canal",
            "publisher": "National Archive",
            "source_type": "primary_source",
            "excerpt": excerpt,
            "fetch_public_url": False,
        },
    )
    assert source.status_code == 201, source.text
    for number, quote in enumerate(excerpt.split(". ")[:2]):
        response = await client.post(
            f"/api/v1/research/dossiers/{dossier_id}/claims",
            headers={**admin_headers, "Idempotency-Key": f"phase3-topup-claim-{number}"},
            json={
                "text": quote.rstrip(".") + ".",
                "claim_type": "source_assertion",
                "citations": [
                    {
                        "source_id": source.json()["id"],
                        "quote": quote.rstrip(".") + ".",
                        "locator": "Record",
                        "relationship": "supports",
                        "confidence": "low",
                        "rationale": "Model-style claim for the test.",
                    }
                ],
            },
        )
        assert response.status_code == 201, response.text

    workflow = app.state.intelligence_service.research.workflow
    assert await workflow._material_claim_count(dossier_id) == 2
    async with app.state.database.session_factory() as session:
        dossier = await session.get(ResearchDossier, dossier_id)
        run_id = dossier.latest_run_id
    await workflow._agent_operation(
        {"run_id": str(run_id), "dossier_id": str(dossier_id), "allow_model_processing": False},
        "investigative_reporting",
    )
    # The rules lift up to four sentences per source on top of the two model claims.
    assert await workflow._material_claim_count(dossier_id) > 2


@pytest.mark.asyncio
async def test_a_dossier_starts_with_every_source_and_can_be_researched_again(
    client: AsyncClient,
    admin_headers: dict[str, str],
    app,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 2026-12-22: sources and the model had to be ticked by hand for every dossier, so
    # research ran on Wikipedia alone. Starting one now takes only the proposal.
    class Offline:
        configured = True

        async def search(self, query: str, *, max_results: int) -> list:
            return []

    registry = app.state.intelligence_service.research.connectors
    monkeypatch.setattr(registry, "get", lambda name: Offline())
    proposal_id = await seed_proposal(app)
    created = await client.post(
        "/api/v1/research/dossiers",
        headers={**admin_headers, "Idempotency-Key": "phase3-automatic"},
        json={"proposal_id": str(proposal_id)},
    )
    assert created.status_code in {200, 201, 202}, created.text
    dossier_id = uuid.UUID(created.json()["id"])
    async with app.state.database.session_factory() as session:
        dossier = await session.get(ResearchDossier, dossier_id)
        chosen = list(dossier.connector_selection)
        model = dossier.allow_model_processing
    assert chosen == list(dict.fromkeys(["wikipedia", *registry.automatic()]))
    assert chosen[0] == "wikipedia"
    assert model is True

    # While it is queued there is nothing to research again.
    early = await client.post(
        f"/api/v1/research/dossiers/{dossier_id}/deepen",
        headers={**admin_headers, "Idempotency-Key": "phase3-deepen-early"},
    )
    assert early.status_code == 409, early.text

    worker = IntelligenceWorker(app.state.intelligence_service, worker_id="phase3-auto-worker")
    assert await worker.run_once() is True
    again = await client.post(
        f"/api/v1/research/dossiers/{dossier_id}/deepen",
        headers={**admin_headers, "Idempotency-Key": "phase3-deepen"},
    )
    assert again.status_code in {200, 202}, again.text
    assert again.json()["dossier"]["status"] == "queued"

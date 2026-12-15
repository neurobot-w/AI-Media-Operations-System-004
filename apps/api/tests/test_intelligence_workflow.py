from __future__ import annotations

import uuid

import pytest
from app.intelligence.worker import IntelligenceWorker
from app.models import (
    DiscoveryRun,
    DocumentaryProposal,
    IntelligenceJob,
    OpportunityScore,
    TopicCandidate,
)
from httpx import AsyncClient
from sqlalchemy import select


@pytest.mark.asyncio
async def test_discovery_run_uses_manual_provenance_and_persists_langgraph_nodes(
    client: AsyncClient,
    admin_headers: dict[str, str],
    app,
) -> None:
    response = await client.post(
        "/api/v1/intelligence/discovery/runs",
        headers={**admin_headers, "Idempotency-Key": "phase2-run-manual-001"},
        json={
            "manual_topics": [
                {
                    "title": "How the Suez Canal reshaped global trade routes",
                    "category_slug": "geopolitics",
                    "subcategory": "trade-routes",
                    "angle": (
                        "Follow archival evidence about how a shipping route changed "
                        "strategic calculations."
                    ),
                    "publisher": "User-provided research lead",
                    "excerpt": "A manual lead for deterministic workflow tests.",
                    "event_date": "1869-11-17T00:00:00Z",
                }
            ],
            "include_youtube_signals": False,
            "include_competitor_analysis": False,
            "include_proposals": True,
        },
    )
    assert response.status_code == 202, response.text
    queued = response.json()
    run_id = uuid.UUID(queued["id"])
    assert queued["status"] == "queued"

    duplicate = await client.post(
        "/api/v1/intelligence/discovery/runs",
        headers={**admin_headers, "Idempotency-Key": "phase2-run-manual-001"},
        json={"include_youtube_signals": False},
    )
    assert duplicate.status_code == 202
    assert duplicate.json()["id"] == queued["id"]

    worker = IntelligenceWorker(
        app.state.intelligence_service, worker_id="test-intelligence-worker"
    )
    assert await worker.run_once() is True

    detail_response = await client.get(
        f"/api/v1/intelligence/discovery/runs/{run_id}",
        headers=admin_headers,
    )
    assert detail_response.status_code == 200, detail_response.text
    detail = detail_response.json()
    assert detail["run"]["status"] == "completed"
    assert detail["run"]["progress"] == 1.0
    assert detail["run"]["sources_collected"] >= 1
    assert detail["run"]["opportunities_found"] >= 1
    assert set(detail["state"]["completed_nodes"]) == {
        "initialize",
        "profile_niche",
        "plan_queries",
        "collect_sources",
        "cluster_topics",
        "analyze_trends",
        "analyze_competitors",
        "score_opportunities",
        "generate_proposals",
        "quality_check",
        "finalize",
    }
    assert detail["state"]["competitor_analysis"]["limitations"]

    opportunities_response = await client.get(
        "/api/v1/intelligence/opportunities",
        headers=admin_headers,
    )
    assert opportunities_response.status_code == 200, opportunities_response.text
    opportunities = opportunities_response.json()
    assert opportunities["count"] >= 1
    candidate_id = uuid.UUID(opportunities["items"][0]["id"])

    async with app.state.database.session_factory() as session:
        candidate = await session.get(TopicCandidate, candidate_id)
        score = await session.scalar(
            select(OpportunityScore).where(OpportunityScore.candidate_id == candidate_id)
        )
        proposal = await session.scalar(
            select(DocumentaryProposal).where(DocumentaryProposal.candidate_id == candidate_id)
        )
        run = await session.get(DiscoveryRun, run_id)
        job = await session.scalar(select(IntelligenceJob).where(IntelligenceJob.run_id == run_id))
    assert candidate is not None
    assert candidate.event_date is not None
    assert candidate.category_slug == "geopolitics"
    assert candidate.subcategory == "trade-routes"
    assert score is not None
    assert score.dimensions["audience_demand"]["basis"] == "unknown"
    assert score.dimensions["audience_demand"]["value"] is None
    assert score.ranking_eligible is True
    assert proposal is not None
    assert proposal.content["evidence_ids"]
    assert "thumbnail_directions" not in proposal.content
    assert "maps_diagrams_animations" not in proposal.content["development"]
    assert run is not None and run.status == "completed"
    assert job is not None and job.status == "completed"

    opportunity_response = await client.get(
        f"/api/v1/intelligence/opportunities/{candidate_id}",
        headers=admin_headers,
    )
    assert opportunity_response.status_code == 200
    opportunity = opportunity_response.json()
    assert opportunity["event_date"]
    assert opportunity["sources"][0]["event_date"] == opportunity["event_date"]
    assert opportunity["dimensions"]["audience_demand"]["value"] is None


@pytest.mark.asyncio
async def test_intelligence_api_reports_connector_status_and_taxonomy(
    client: AsyncClient,
    admin_headers: dict[str, str],
) -> None:
    status = await client.get("/api/v1/intelligence/status", headers=admin_headers)
    assert status.status_code == 200, status.text
    items = {item["name"]: item for item in status.json()["items"]}
    assert items["manual_research"]["status"] == "available"
    assert items["youtube_data_api_v3"]["status"] == "not_configured"
    assert items["tiktok_research"]["status"] == "disabled_by_configuration"

    taxonomy = await client.get("/api/v1/intelligence/taxonomy", headers=admin_headers)
    assert taxonomy.status_code == 200, taxonomy.text
    slugs = {item["slug"] for item in taxonomy.json()["items"]}
    assert {"history", "geopolitics", "world-affairs", "trade-routes"} <= slugs


@pytest.mark.asyncio
async def test_cancelling_queued_discovery_cancels_durable_job(
    client: AsyncClient,
    admin_headers: dict[str, str],
    app,
) -> None:
    queued_response = await client.post(
        "/api/v1/intelligence/discovery/runs",
        headers=admin_headers,
        json={"include_youtube_signals": False, "include_proposals": False},
    )
    assert queued_response.status_code == 202
    run_id = uuid.UUID(queued_response.json()["id"])
    cancelled = await client.post(
        f"/api/v1/intelligence/discovery/runs/{run_id}/cancel",
        headers=admin_headers,
    )
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"
    async with app.state.database.session_factory() as session:
        job = await session.scalar(select(IntelligenceJob).where(IntelligenceJob.run_id == run_id))
    assert job is not None and job.status == "cancelled"
    worker = IntelligenceWorker(app.state.intelligence_service, worker_id="test-cancelled-worker")
    assert await worker.run_once() is False


def test_plan_queries_alternates_evergreen_and_hot_news_queries() -> None:
    from app.intelligence.agents import TrendDiscoveryAgent

    queries = TrendDiscoveryAgent.plan_queries(
        [{"name": "Geopolitics"}, {"name": "World Affairs"}, {"name": "Elections"}],
        ["Manual topic"],
        max_queries=6,
    )
    assert queries[0] == "Manual topic"
    assert "historical context documentary Geopolitics" in queries
    hot = [query for query in queries if query.endswith("[news:7]")]
    assert hot, "hot-topic queries must not be starved by the query budget"
    assert len(queries) == 6
    assert len({query.casefold() for query in queries}) == len(queries)


def test_split_news_marker_strips_and_clamps_recency_window() -> None:
    from app.intelligence.workflow import _split_news_marker

    assert _split_news_marker("Geopolitics latest developments [news:7]") == (
        "Geopolitics latest developments",
        7,
    )
    assert _split_news_marker("plain evergreen query") == ("plain evergreen query", None)
    assert _split_news_marker("odd window [news:99]") == ("odd window", 30)
    assert _split_news_marker("not a marker [news:x]") == ("not a marker [news:x]", None)


def test_plan_queries_uses_niche_templates() -> None:
    from app.intelligence.agents import TrendDiscoveryAgent
    from app.intelligence.niche_presets import get_preset

    football = get_preset("football")
    queries = TrendDiscoveryAgent.plan_queries(
        [{"name": "Transfer sagas"}, {"name": "Rivalries"}],
        [],
        max_queries=4,
        hot_templates=football.hot_templates,
        evergreen_templates=football.evergreen_templates,
    )
    assert any("latest transfer news" in q for q in queries)
    assert not any("historical" in q.casefold() for q in queries)


def test_watchability_prefers_specific_stakes_over_generic() -> None:
    from app.intelligence.watchability import score_watchability

    dull = score_watchability("An overview of football")
    hot = score_watchability("Why Arsenal collapsed: the 2026 title race nobody saw coming")
    assert hot.score > dull.score + 20


@pytest.mark.asyncio
async def test_switch_niche_changes_active_categories(app) -> None:

    service = app.state.intelligence_service
    presets = await service.list_niche_presets()
    assert {"football", "cooking", "trading", "cars"} <= {p.slug for p in presets.items}
    from app.schemas.intelligence import NicheSwitchRequest

    out = await service.switch_niche(NicheSwitchRequest(preset_slug="football"))
    assert out.active_niche == "football"
    enabled = [c.name for c in out.categories if c.enabled]
    assert "Football" in enabled and "History" not in enabled
    custom = await service.switch_niche(NicheSwitchRequest(custom_label="Bonsai gardening"))
    assert custom.niche_label == "Bonsai gardening"
    back = await service.switch_niche(NicheSwitchRequest(preset_slug="history-documentaries"))
    assert "History" in [c.name for c in back.categories if c.enabled]

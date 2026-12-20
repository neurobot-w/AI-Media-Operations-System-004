from __future__ import annotations

import asyncio
import logging
import math
import re
import uuid
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any, TypedDict, cast

from langgraph.graph import END, START, StateGraph
from sqlalchemy import func, select

from app.connectors.base import ConnectorError, SearchRequest
from app.intelligence.agents import (
    CompetitorAnalysisAgent,
    ContentStrategistAgent,
    NicheIntelligenceAgent,
    OpportunityScoringAgent,
    TrendDiscoveryAgent,
)
from app.intelligence.deduplication import (
    candidate_cluster_threshold,
    cosine_similarity,
    lexical_similarity,
    normalize_topic,
)
from app.intelligence.niche_presets import preset_for_active
from app.intelligence.scoring import DimensionAssessment
from app.intelligence.service import _aware, _aware_iso
from app.intelligence.social_signals import (
    TopicMeasurement,
    competition_value,
    demand_value,
    keyword_query,
    timeliness_value,
)
from app.intelligence.types import (
    AgentEvidence,
    CompetitorAnalysisInput,
    CompetitorVideoObservation,
    NicheAnalysisInput,
    TrendAnalysisInput,
)
from app.intelligence.watchability import score_watchability
from app.models import (
    CandidateSource,
    DiscoveryRun,
    DiscoverySignal,
    DocumentaryProposal,
    NicheCategory,
    NicheConfiguration,
    OpportunityScore,
    ProposalSource,
    ResearchQuery,
    RunSource,
    ScoringConfiguration,
    SourceRegistry,
    TopicCandidate,
    TopicCluster,
)
from app.services.llm.retry import LLMRouter

logger = logging.getLogger(__name__)

_NEWS_QUERY_MARKER = re.compile(r"^(?P<query>.+?)\s*\[news:(?P<days>\d{1,2})\]$", re.DOTALL)


def _split_news_marker(query: str) -> tuple[str, int | None]:
    """Strip a trailing [news:N] marker; return (clean_query, days | None)."""
    stripped = query.strip()
    match = _NEWS_QUERY_MARKER.match(stripped)
    if match is None:
        return stripped, None
    clean = match.group("query").strip()
    if not clean:
        return stripped, None
    return clean, min(30, max(1, int(match.group("days"))))


STAGE_ORDER = (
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
)


class DiscoveryState(TypedDict, total=False):
    run_id: str
    rotation: int
    request_data: dict[str, Any]
    config_snapshot: dict[str, Any]
    stage_status: dict[str, str]
    completed_nodes: list[str]
    categories: list[dict[str, Any]]
    niche_config: dict[str, Any]
    scoring_config: dict[str, Any]
    manual_topics: list[dict[str, Any]]
    query_plan: list[str]
    source_ids: list[str]
    candidate_ids: list[str]
    score_ids: list[str]
    proposal_ids: list[str]
    niche_profile: dict[str, Any]
    competitor_analysis: dict[str, Any]
    competitor_matches: dict[str, dict[str, Any]]
    existing_cluster_labels: list[str]
    errors: list[dict[str, str]]
    warnings: list[str]
    current_node: str
    progress: float
    cancelled: bool


class DiscoveryWorkflow:
    """Checkpointed LangGraph intelligence pipeline; each node persists its output in PostgreSQL."""

    def __init__(self, service: Any, *, llm_router: LLMRouter) -> None:
        self.service = service
        self.database = service.database
        self.niche_agent = NicheIntelligenceAgent(llm_router)
        self.trend_agent = TrendDiscoveryAgent(llm_router)
        self.competitor_agent = CompetitorAnalysisAgent()
        self.scoring_agent = OpportunityScoringAgent()
        self.strategist_agent = ContentStrategistAgent(llm_router)
        graph = StateGraph(DiscoveryState)
        graph.add_node("initialize", self._initialize_node)
        graph.add_node("profile_niche", self._profile_niche_node)
        graph.add_node("plan_queries", self._plan_queries_node)
        graph.add_node("collect_sources", self._collect_sources_node)
        graph.add_node("cluster_topics", self._cluster_topics_node)
        graph.add_node("analyze_trends", self._analyze_trends_node)
        graph.add_node("analyze_competitors", self._analyze_competitors_node)
        graph.add_node("score_opportunities", self._score_opportunities_node)
        graph.add_node("generate_proposals", self._generate_proposals_node)
        graph.add_node("quality_check", self._quality_check_node)
        graph.add_node("finalize", self._finalize_node)
        graph.add_edge(START, "initialize")
        graph.add_edge("initialize", "profile_niche")
        graph.add_edge("profile_niche", "plan_queries")
        graph.add_edge("plan_queries", "collect_sources")
        graph.add_edge("collect_sources", "cluster_topics")
        graph.add_edge("cluster_topics", "analyze_trends")
        graph.add_edge("analyze_trends", "analyze_competitors")
        graph.add_edge("analyze_competitors", "score_opportunities")
        graph.add_edge("score_opportunities", "generate_proposals")
        graph.add_edge("generate_proposals", "quality_check")
        graph.add_edge("quality_check", "finalize")
        graph.add_edge("finalize", END)
        self.graph = graph.compile()

    async def execute(self, run_id: uuid.UUID) -> DiscoveryState:
        await self.service.bootstrap()
        async with self.database.session_factory() as session:
            row = await session.get(DiscoveryRun, run_id)
            if row is None:
                raise ValueError("Discovery run was not found.")
            if row.status in {"completed", "cancelled"}:
                return cast(DiscoveryState, row.state_json or {})
            if row.status != "cancelling":
                row.status = "running"
            row.started_at = row.started_at or datetime.now(UTC)
            state = cast(DiscoveryState, row.state_json or {})
            state.update(
                {
                    "run_id": str(row.id),
                    "request_data": dict(row.request_data or {}),
                    "config_snapshot": dict(row.config_snapshot or {}),
                    "stage_status": dict(row.stage_status or {}),
                    "completed_nodes": [
                        name
                        for name, stage in dict(row.stage_status or {}).items()
                        if stage == "completed"
                    ],
                    "errors": list(state.get("errors", [])),
                    "warnings": list(state.get("warnings", [])),
                }
            )
            row.state_json = dict(state)
            await session.commit()
        result = await self.graph.ainvoke(
            state, config={"configurable": {"thread_id": str(run_id)}}
        )
        return cast(DiscoveryState, result)

    async def _node(
        self,
        state: DiscoveryState,
        name: str,
        operation: Any,
    ) -> DiscoveryState:
        if state.get("cancelled", False):
            return state
        if await self._mark_cancelled_if_requested(state):
            return {**state, "cancelled": True, "current_node": "cancelled"}
        stage_status = dict(state.get("stage_status", {}))
        if stage_status.get(name) == "completed":
            return state
        stage_status[name] = "running"
        state = {**state, "stage_status": stage_status, "current_node": name}
        await self._save_checkpoint(state, name, "running")
        try:
            updates = await operation(state)
        except Exception as exc:
            stage_status[name] = "failed"
            error_item = {
                "node": name,
                "category": getattr(exc, "category", "workflow_error"),
                "exception_type": type(exc).__name__,
            }
            errors = list(state.get("errors", []))
            errors.append(error_item)
            failed_state: DiscoveryState = {
                **state,
                "stage_status": stage_status,
                "errors": errors,
            }
            await self._save_checkpoint(failed_state, name, "running")
            logger.error(
                "intelligence_node_failed",
                extra={
                    "run_id": state.get("run_id"),
                    "node": name,
                    "exception_type": type(exc).__name__,
                },
            )
            raise
        combined: DiscoveryState = {**state, **updates}
        stage_status = dict(combined.get("stage_status", {}))
        stage_status[name] = "completed"
        combined["stage_status"] = stage_status
        completed = list(combined.get("completed_nodes", []))
        if name not in completed:
            completed.append(name)
        combined["completed_nodes"] = completed
        checkpoint_status = "completed" if name == "finalize" else "running"
        await self._save_checkpoint(combined, name, checkpoint_status)
        return combined

    async def _mark_cancelled_if_requested(self, state: DiscoveryState) -> bool:
        async with self.database.session_factory() as session:
            run = await session.get(DiscoveryRun, uuid.UUID(state["run_id"]))
            if run is None or run.status not in {"cancelling", "cancelled"}:
                return False
            run.status = "cancelled"
            run.current_node = "cancelled"
            run.lease_until = None
            run.completed_at = datetime.now(UTC)
            run.state_json = self._json_safe_state({**state, "cancelled": True})
            await session.commit()
            return True

    async def _save_checkpoint(self, state: DiscoveryState, node: str, status: str) -> None:
        run_uuid = uuid.UUID(state["run_id"])
        progress = (
            1.0
            if status == "completed"
            else min(0.99, len(state.get("completed_nodes", [])) / len(STAGE_ORDER))
        )
        now = datetime.now(UTC)
        async with self.database.session_factory() as session:
            row = await session.get(DiscoveryRun, run_uuid)
            if row is None:
                return
            if row.status not in {"cancelling", "cancelled"}:
                row.status = status
            row.current_node = node if row.status != "cancelling" else "cancelling"
            row.progress = progress
            if row.status == "completed":
                row.completed_at = now
                row.lease_until = None
            elif row.status == "running":
                row.lease_until = now + timedelta(
                    seconds=self.service.settings.intelligence_worker_lease_seconds
                )
            row.stage_status = dict(state.get("stage_status", {}))
            row.state_json = self._json_safe_state(state)
            row.sources_collected = len(set(state.get("source_ids", [])))
            row.opportunities_found = len(set(state.get("candidate_ids", [])))
            row.error_count = len(state.get("errors", []))
            row.error_summary = {
                "warnings": state.get("warnings", [])[-20:],
                "errors": state.get("errors", [])[-10:],
            }
            await session.commit()

    @staticmethod
    def _json_safe_state(state: DiscoveryState) -> dict[str, Any]:
        return {
            key: value
            for key, value in state.items()
            if key
            in {
                "run_id",
                "request_data",
                "config_snapshot",
                "stage_status",
                "completed_nodes",
                "categories",
                "rotation",
                "niche_config",
                "scoring_config",
                "manual_topics",
                "query_plan",
                "source_ids",
                "candidate_ids",
                "score_ids",
                "proposal_ids",
                "niche_profile",
                "competitor_analysis",
                "competitor_matches",
                "errors",
                "warnings",
                "cancelled",
            }
        }

    async def _initialize_node(self, state: DiscoveryState) -> DiscoveryState:
        return await self._node(state, "initialize", self._initialize)

    async def _profile_niche_node(self, state: DiscoveryState) -> DiscoveryState:
        return await self._node(state, "profile_niche", self._profile_niche)

    async def _plan_queries_node(self, state: DiscoveryState) -> DiscoveryState:
        return await self._node(state, "plan_queries", self._plan_queries)

    async def _collect_sources_node(self, state: DiscoveryState) -> DiscoveryState:
        return await self._node(state, "collect_sources", self._collect_sources)

    async def _cluster_topics_node(self, state: DiscoveryState) -> DiscoveryState:
        return await self._node(state, "cluster_topics", self._cluster_topics)

    async def _analyze_trends_node(self, state: DiscoveryState) -> DiscoveryState:
        return await self._node(state, "analyze_trends", self._analyze_trends)

    async def _analyze_competitors_node(self, state: DiscoveryState) -> DiscoveryState:
        return await self._node(state, "analyze_competitors", self._analyze_competitors)

    async def _score_opportunities_node(self, state: DiscoveryState) -> DiscoveryState:
        return await self._node(state, "score_opportunities", self._score_opportunities)

    async def _generate_proposals_node(self, state: DiscoveryState) -> DiscoveryState:
        return await self._node(state, "generate_proposals", self._generate_proposals)

    async def _quality_check_node(self, state: DiscoveryState) -> DiscoveryState:
        return await self._node(state, "quality_check", self._quality_check)

    async def _finalize_node(self, state: DiscoveryState) -> DiscoveryState:
        return await self._node(state, "finalize", self._finalize)

    async def _initialize(self, state: DiscoveryState) -> DiscoveryState:
        await self.service.bootstrap()
        async with self.database.session_factory() as session:
            niche = await session.get(NicheConfiguration, "default")
            scoring = await session.get(ScoringConfiguration, "default")
            categories = list(
                (
                    await session.scalars(
                        select(NicheCategory)
                        .where(NicheCategory.enabled.is_(True))
                        .order_by(NicheCategory.name)
                    )
                ).all()
            )
            existing_clusters = list(
                (
                    await session.scalars(
                        select(TopicCluster).order_by(TopicCluster.updated_at.desc()).limit(1000)
                    )
                ).all()
            )
            saved_leads = list(
                (
                    await session.scalars(
                        select(SourceRegistry)
                        .where(
                            SourceRegistry.is_manual.is_(True),
                            SourceRegistry.availability_status == "available",
                        )
                        .order_by(SourceRegistry.retrieved_at.desc())
                        .limit(30)
                    )
                ).all()
            )
            run_niche = await session.scalar(
                select(DiscoveryRun.niche_slug).where(DiscoveryRun.id == uuid.UUID(state["run_id"]))
            )
            rotation = int(
                await session.scalar(
                    select(func.count(DiscoveryRun.id)).where(
                        DiscoveryRun.niche_slug == run_niche,
                        DiscoveryRun.id != uuid.UUID(state["run_id"]),
                    )
                )
                or 0
            )
        request_data = state.get("request_data", {})
        config_snapshot = state.get("config_snapshot", {})
        niche_snapshot = config_snapshot.get("niche", {})
        scoring_snapshot = config_snapshot.get("scoring", {})
        manual_topics = list(request_data.get("manual_topics", []))
        manual_urls = {
            str(item.get("source_url")) for item in manual_topics if item.get("source_url")
        }
        enabled_slugs = {row.slug for row in categories}
        # A run the user queued with a topic of their own looks into that topic only.
        focused = bool(manual_topics or request_data.get("explicit_queries"))
        for lead in [] if focused else saved_leads:
            if lead.original_url and lead.original_url in manual_urls:
                continue
            # A lead belongs to the niche it was saved under. Leads saved before
            # niches were tracked are kept only when their category is in this niche,
            # so one niche's topics never resurface in another niche's proposals.
            lead_meta = lead.external_metadata or {}
            lead_niche = lead_meta.get("niche_slug")
            if lead_niche:
                if lead_niche != run_niche:
                    continue
            elif lead_meta.get("category_slug") not in enabled_slugs:
                continue
            manual_topics.append(
                {
                    "title": lead.title,
                    "category_slug": (lead.external_metadata or {}).get("category_slug"),
                    "subcategory": (lead.external_metadata or {}).get("subcategory"),
                    "angle": (lead.external_metadata or {}).get("angle"),
                    "source_url": lead.original_url,
                    "publisher": lead.publisher,
                    "excerpt": lead.excerpt or "",
                    "publication_date": lead.publication_date.isoformat()
                    if lead.publication_date
                    else None,
                    "event_date": lead.event_date.isoformat() if lead.event_date else None,
                    "source_id": str(lead.id),
                    "saved_lead": True,
                }
            )
        parent_map = {row.id: row.slug for row in categories}
        by_slug = {row.slug: row for row in categories}
        category_payload: list[dict[str, Any]] = []
        for row in categories:
            parent = by_slug.get(parent_map.get(row.parent_id, "")) if row.parent_id else None
            children = [item.slug for item in categories if item.parent_id == row.id]
            category_payload.append(
                {
                    "slug": row.slug,
                    "name": row.name,
                    "category_type": row.category_type,
                    "parent_slug": parent.slug if parent else None,
                    "description": row.description,
                    "keywords": list(row.keywords or []),
                    "evergreen_potential": row.evergreen_potential,
                    "emerging": row.emerging,
                    "children": children,
                }
            )
        return {
            "rotation": rotation,
            "manual_topics": manual_topics,
            "categories": category_payload,
            "niche_config": {
                "active_niche": niche_snapshot.get(
                    "active_niche", niche.active_niche if niche else "history-documentaries"
                ),
                "niche_label": niche_snapshot.get(
                    "niche_label", niche.niche_label if niche else "History & Documentaries"
                ),
                "target_audience": niche_snapshot.get(
                    "target_audience",
                    niche.target_audience
                    if niche
                    else "Curious adults interested in history, geopolitics and world affairs",
                ),
                "target_regions": list(
                    niche_snapshot.get("target_regions", niche.target_regions if niche else [])
                    or []
                ),
                "discovery_windows_days": list(
                    niche_snapshot.get(
                        "discovery_windows_days",
                        niche.discovery_windows_days if niche else [7, 14, 30, 90],
                    )
                    or [7, 14, 30, 90]
                ),
                "discovery_batch_size": int(
                    niche_snapshot.get(
                        "discovery_batch_size", niche.discovery_batch_size if niche else 8
                    )
                ),
                "min_data_completeness": float(
                    niche_snapshot.get(
                        "min_data_completeness", niche.min_data_completeness if niche else 0.4
                    )
                ),
            },
            "scoring_config": {
                "weights": dict(
                    scoring_snapshot.get("weights", scoring.weights if scoring else {})
                ),
                "min_data_completeness": float(
                    scoring_snapshot.get(
                        "min_data_completeness", scoring.min_data_completeness if scoring else 0.4
                    )
                ),
                "version": scoring_snapshot.get("version", scoring.version if scoring else 1),
            },
            "source_ids": list(state.get("source_ids", [])),
            "candidate_ids": list(state.get("candidate_ids", [])),
            "score_ids": list(state.get("score_ids", [])),
            "proposal_ids": list(state.get("proposal_ids", [])),
            "warnings": list(state.get("warnings", [])),
            "errors": list(state.get("errors", [])),
            "completed_nodes": list(state.get("completed_nodes", [])),
            "stage_status": dict(state.get("stage_status", {})),
            "existing_cluster_labels": [row.label for row in existing_clusters],
        }

    async def _profile_niche(self, state: DiscoveryState) -> DiscoveryState:
        async with self.database.session_factory() as session:
            existing_titles = list(
                (
                    await session.scalars(
                        select(TopicCandidate.working_title)
                        .order_by(TopicCandidate.discovered_at.desc())
                        .limit(100)
                    )
                ).all()
            )
            source_rows = list(
                (
                    await session.scalars(
                        select(SourceRegistry)
                        .join(DiscoverySignal, DiscoverySignal.source_id == SourceRegistry.id)
                        .where(DiscoverySignal.run_id == uuid.UUID(state["run_id"]))
                        .limit(30)
                    )
                ).all()
            )
        evidence = [self._agent_evidence(row) for row in source_rows]
        output = await self.niche_agent.run(
            NicheAnalysisInput(
                categories=state.get("categories", []),
                target_audience=str(state.get("niche_config", {}).get("target_audience", "")),
                existing_coverage=[str(value) for value in existing_titles],
                recent_signals=evidence,
            )
        )
        return {"niche_profile": output.model_dump(mode="json")}

    async def _plan_queries(self, state: DiscoveryState) -> DiscoveryState:
        manual_titles = [
            str(item.get("title", ""))
            for item in state.get("manual_topics", [])
            if str(item.get("title", "")).strip()
        ]
        explicit = [str(item) for item in state.get("request_data", {}).get("explicit_queries", [])]
        niche_cfg = state.get("niche_config", {})
        preset = preset_for_active(niche_cfg.get("active_niche"), niche_cfg.get("niche_label"))
        request_data = state.get("request_data", {})
        focused = bool(request_data.get("manual_topics") or explicit)
        category_queries = self.trend_agent.plan_queries(
            []
            if focused
            else [
                category
                for category in state.get("categories", [])
                if category.get("category_type") == "subcategory" or not category.get("parent_slug")
            ],
            manual_titles + explicit,
            max_queries=min(
                self.service.settings.discovery_max_queries,
                int(state.get("niche_config", {}).get("discovery_batch_size", 8)),
            ),
            hot_templates=preset.hot_templates,
            evergreen_templates=preset.evergreen_templates,
            rotation=int(state.get("rotation", 0)),
        )
        return {"query_plan": category_queries}

    async def _collect_sources(self, state: DiscoveryState) -> DiscoveryState:
        run_id = uuid.UUID(state["run_id"])
        source_ids = set(state.get("source_ids", []))
        errors = list(state.get("errors", []))
        warnings = list(state.get("warnings", []))
        request_data = state.get("request_data", {})
        manual_topics = list(state.get("manual_topics", []))

        async def save_signal(
            *,
            source_id: uuid.UUID,
            query_id: uuid.UUID | None,
            topic: str,
            signal_kind: str,
            publication_date: datetime | None,
            event_date: datetime | None,
            signal_data: dict[str, Any],
        ) -> None:
            key = normalize_topic(topic)
            if not key:
                return
            async with self.database.session_factory() as session:
                if await session.get(RunSource, (run_id, source_id)) is None:
                    session.add(RunSource(run_id=run_id, source_id=source_id))
                existing = await session.scalar(
                    select(DiscoverySignal).where(
                        DiscoverySignal.run_id == run_id,
                        DiscoverySignal.source_id == source_id,
                        DiscoverySignal.normalized_key == key,
                    )
                )
                if existing is None:
                    session.add(
                        DiscoverySignal(
                            run_id=run_id,
                            source_id=source_id,
                            query_id=query_id,
                            topic_text=topic[:500],
                            normalized_key=key,
                            signal_kind=signal_kind,
                            event_date=_aware(event_date),
                            published_at=_aware(publication_date),
                            observed_at=datetime.now(UTC),
                            signal_data=self.service._safe_metadata(signal_data),
                        )
                    )
                await session.commit()
            source_ids.add(str(source_id))

        for item in manual_topics:
            title = str(item.get("title", "")).strip()
            if not title:
                continue
            source_id_value = item.get("source_id")
            if source_id_value:
                source_id = uuid.UUID(str(source_id_value))
            else:
                source = await self.service._store_source(
                    title=title,
                    url=str(item["source_url"]) if item.get("source_url") else None,
                    publisher=str(item.get("publisher") or "User-provided lead"),
                    author=None,
                    publication_date=self._parse_datetime(item.get("publication_date")),
                    event_date=self._parse_datetime(item.get("event_date")),
                    source_type="manual_lead",
                    platform="manual",
                    provider="manual",
                    excerpt=str(item.get("excerpt") or ""),
                    external_metadata={
                        "category_slug": item.get("category_slug"),
                        "subcategory": item.get("subcategory"),
                        "angle": item.get("angle"),
                        "niche_slug": state.get("config_snapshot", {})
                        .get("niche", {})
                        .get("active_niche"),
                    },
                    is_manual=True,
                )
                source_id = source.id
            query_id = await self._ensure_query(run_id, title[:500], "manual", status="succeeded")
            await save_signal(
                source_id=source_id,
                query_id=query_id,
                topic=title,
                signal_kind="manual_lead",
                publication_date=self._parse_datetime(item.get("publication_date")),
                event_date=self._parse_datetime(item.get("event_date")),
                signal_data={
                    "category_slug": item.get("category_slug"),
                    "subcategory": item.get("subcategory"),
                    "angle": item.get("angle"),
                    "manual": True,
                },
            )

        search_provider = self.service.connectors.search
        max_results = (
            request_data.get("max_results_per_query") or self.service.settings.tavily_max_results
        )
        max_results = min(max(1, int(max_results)), 20)
        for planned_query in state.get("query_plan", []):
            query, news_days = _split_news_marker(str(planned_query))
            if search_provider is None or not search_provider.configured:
                await self._ensure_query(
                    run_id,
                    query,
                    self.service.settings.web_search_provider,
                    status="not_configured",
                )
                continue
            query_id = await self._ensure_query(
                run_id, query, search_provider.name, status="running"
            )
            try:
                results = await search_provider.search(
                    SearchRequest(
                        query=query,
                        max_results=max_results,
                        search_depth="basic",
                        topic="news" if news_days else None,
                        days=news_days,
                    )
                )
                for result in results[:max_results]:
                    source = await self.service._store_source(
                        title=result.title,
                        url=str(result.url),
                        publisher=result.publisher,
                        author=result.author,
                        publication_date=result.published_at,
                        event_date=None,
                        source_type=result.source_type,
                        platform="web_search",
                        provider=result.provider,
                        excerpt=result.excerpt,
                        external_metadata=result.metadata,
                    )
                    await save_signal(
                        source_id=source.id,
                        query_id=query_id,
                        topic=result.title,
                        signal_kind="web_search_result",
                        publication_date=result.published_at,
                        event_date=None,
                        signal_data={"query": query, "publisher": result.publisher},
                    )
                await self._update_query(query_id, "succeeded", len(results))
            except ConnectorError as error:
                await self._update_query(query_id, "failed", 0, error.category)
                errors.append(
                    {
                        "node": "collect_sources",
                        "provider": error.provider,
                        "category": error.category,
                    }
                )
                warnings.append(error.safe_message)
            except Exception as exc:
                await self._update_query(query_id, "failed", 0, "unexpected_error")
                errors.append(
                    {
                        "node": "collect_sources",
                        "provider": search_provider.name,
                        "category": "unexpected_error",
                    }
                )
                logger.warning("search_query_failed", extra={"exception_type": type(exc).__name__})

        # Social platforms: what people in this niche are talking about right now.
        social = self.service.social
        if social.enabled and request_data.get("include_social_signals", True):
            niche_cfg = state.get("niche_config", {})
            social_queries: list[str] = []
            own_topics = [
                str(item.get("title") or "")
                for item in request_data.get("manual_topics") or []
                if isinstance(item, dict)
            ] + [str(item) for item in request_data.get("explicit_queries") or []]
            own_topics = [" ".join(item.split()) for item in own_topics if item.strip()]
            label_query = keyword_query(str(niche_cfg.get("niche_label") or ""), limit=3)
            if own_topics:
                # The user's own topic: ask the platforms about it, not about the niche.
                social_queries.extend(dict.fromkeys(item[:240] for item in own_topics[:3]))
            elif label_query:
                social_queries.append(label_query)
            for category in [] if own_topics else state.get("categories", []):
                name = str(category.get("name") or "")
                if ":" in name or category.get("parent_slug") is None:
                    continue
                candidate_query = keyword_query(name, limit=3)
                if candidate_query and candidate_query not in social_queries:
                    social_queries.append(candidate_query)
            rotation = int(state.get("rotation", 0))
            extra = social_queries[1:]
            if extra:
                shift = rotation % len(extra)
                extra = extra[shift:] + extra[:shift]
            for social_query in [*social_queries[:1], *extra[:2]]:
                query_id = await self._ensure_query(
                    run_id, social_query, "social_platforms", status="running"
                )
                try:
                    posts = await social.trending(social_query)
                except Exception as exc:  # the collector is best effort by design
                    await self._update_query(query_id, "failed", 0, "unexpected_error")
                    logger.warning(
                        "social_signals_failed", extra={"exception_type": type(exc).__name__}
                    )
                    continue
                for post in posts:
                    source = await self.service._store_source(
                        title=post.title,
                        url=post.url,
                        publisher=post.author or post.platform,
                        author=post.author,
                        publication_date=post.published_at,
                        event_date=None,
                        source_type="reputable_news"
                        if post.platform == "google_news"
                        else "social_post",
                        platform=post.platform,
                        provider="social_signals",
                        excerpt=post.title,
                        external_metadata={
                            "engagement": post.engagement,
                            "metrics": post.metrics,
                            "query": social_query,
                        },
                    )
                    await save_signal(
                        source_id=source.id,
                        query_id=query_id,
                        topic=post.title,
                        signal_kind="social_post",
                        publication_date=post.published_at,
                        event_date=None,
                        signal_data={
                            "platform": post.platform,
                            "engagement": post.engagement,
                            **post.metrics,
                        },
                    )
                await self._update_query(query_id, "succeeded", len(posts))

        if (
            request_data.get("include_youtube_signals", True)
            and self.service.connectors.youtube.configured
        ):
            for query in state.get("query_plan", [])[
                : min(5, self.service.settings.discovery_max_queries)
            ]:
                query_id = await self._ensure_query(
                    run_id, query, "youtube_data_api_v3", status="running"
                )
                try:
                    videos = await self.service.connectors.youtube.search_videos(
                        query,
                        max_results=min(max_results, 10),
                    )
                    for video in videos[:max_results]:
                        metadata = {
                            "view_count": video.view_count,
                            "like_count": video.like_count,
                            "comment_count": video.comment_count,
                            "duration_seconds": video.duration_seconds,
                            "category_id": video.category_id,
                            "channel_id": video.channel_id,
                        }
                        source = await self.service._store_source(
                            title=video.title,
                            url=str(video.video_url),
                            publisher=f"YouTube channel {video.channel_id}",
                            author=None,
                            publication_date=video.published_at,
                            event_date=None,
                            source_type="platform_metadata",
                            platform="youtube",
                            provider="youtube_data_api_v3",
                            excerpt=video.description,
                            external_metadata=metadata,
                            content_identifier=video.video_id,
                        )
                        await save_signal(
                            source_id=source.id,
                            query_id=query_id,
                            topic=video.title,
                            signal_kind="youtube_video_metadata",
                            publication_date=video.published_at,
                            event_date=None,
                            signal_data={**metadata, "channel_id": video.channel_id},
                        )
                    await self._update_query(query_id, "succeeded", len(videos))
                except ConnectorError as error:
                    await self._update_query(query_id, "failed", 0, error.category)
                    errors.append(
                        {
                            "node": "collect_sources",
                            "provider": error.provider,
                            "category": error.category,
                        }
                    )
                    warnings.append(error.safe_message)
                except Exception as exc:
                    await self._update_query(query_id, "failed", 0, "unexpected_error")
                    errors.append(
                        {
                            "node": "collect_sources",
                            "provider": "youtube_data_api_v3",
                            "category": "unexpected_error",
                        }
                    )
                    logger.warning(
                        "youtube_discovery_query_failed",
                        extra={"exception_type": type(exc).__name__},
                    )
        else:
            if request_data.get("include_youtube_signals", True):
                warnings.append(
                    "YouTube Data API is not configured; public video discovery was skipped."
                )

        if len(source_ids) > self.service.settings.discovery_max_signals:
            source_ids = set(sorted(source_ids)[: self.service.settings.discovery_max_signals])
            warnings.append("Discovery signals were capped by DISCOVERY_MAX_SIGNALS.")
        return {
            "source_ids": sorted(source_ids),
            "errors": errors[-100:],
            "warnings": warnings[-100:],
        }

    async def _ensure_query(
        self, run_id: uuid.UUID, query: str, provider: str, *, status: str
    ) -> uuid.UUID:
        async with self.database.session_factory() as session:
            row = await session.scalar(
                select(ResearchQuery).where(
                    ResearchQuery.run_id == run_id,
                    ResearchQuery.query == query[:500],
                    ResearchQuery.provider == provider[:80],
                )
            )
            if row is None:
                row = ResearchQuery(
                    run_id=run_id,
                    query=query[:500],
                    provider=provider[:80],
                    status=status,
                    result_count=0,
                )
                session.add(row)
                await session.flush()
            elif row.status not in {"succeeded", "not_configured"}:
                row.status = status
            await session.commit()
            return cast(uuid.UUID, row.id)

    async def _update_query(
        self, query_id: uuid.UUID, status: str, count: int, error: str | None = None
    ) -> None:
        async with self.database.session_factory() as session:
            row = await session.get(ResearchQuery, query_id)
            if row:
                row.status = status
                row.result_count = count
                row.error_category = error[:80] if error else None
                await session.commit()

    async def _cluster_topics(self, state: DiscoveryState) -> DiscoveryState:
        run_id = uuid.UUID(state["run_id"])
        async with self.database.session_factory() as session:
            signals = list(
                (
                    await session.scalars(
                        select(DiscoverySignal)
                        .where(DiscoverySignal.run_id == run_id)
                        .order_by(DiscoverySignal.observed_at)
                    )
                ).all()
            )
            categories = list(
                (
                    await session.scalars(
                        select(NicheCategory).where(NicheCategory.enabled.is_(True))
                    )
                ).all()
            )
            existing_clusters = list(
                (
                    await session.scalars(
                        select(TopicCluster).order_by(TopicCluster.updated_at.desc()).limit(1000)
                    )
                ).all()
            )
        grouped: dict[str, list[DiscoverySignal]] = defaultdict(list)
        for signal in signals:
            grouped[signal.normalized_key].append(signal)
        if not grouped:
            return {"candidate_ids": []}

        titles = [items[0].topic_text for items in grouped.values()]
        embeddings_by_key: dict[str, list[float]] = {}
        embedding_model = self.service.settings.openai_embedding_model or None
        if self.service.connectors.embeddings.configured and titles:
            try:
                for start in range(0, min(len(titles), 80), 80):
                    batch = titles[start : start + 80]
                    vectors = await self.service.connectors.embeddings.embed(batch)
                    embeddings_by_key.update(
                        {
                            normalize_topic(title): vector
                            for title, vector in zip(batch, vectors, strict=False)
                        }
                    )
            except ConnectorError as error:
                logger.warning(
                    "semantic_deduplication_unavailable", extra={"category": error.category}
                )

        candidate_ids: list[str] = []
        for normalized_key, source_signals in grouped.items():
            title = source_signals[0].topic_text
            group_data = next(
                (item.signal_data for item in source_signals if item.signal_data.get("manual")), {}
            )
            category, subcategory = self._match_category(
                title,
                categories,
                group_data.get("category_slug"),
                group_data.get("subcategory"),
            )
            vector = embeddings_by_key.get(normalized_key)
            matched_cluster = None
            highest_similarity = 0.0
            for cluster in existing_clusters:
                similarity = lexical_similarity(title, cluster.label)
                if (
                    vector
                    and cluster.embedding
                    and embedding_model
                    and cluster.embedding_model == embedding_model
                ):
                    semantic = cosine_similarity(vector, cluster.embedding)
                    if semantic > similarity:
                        similarity = semantic
                threshold = candidate_cluster_threshold(title, cluster.label)
                if similarity >= threshold and similarity > highest_similarity:
                    matched_cluster = cluster
                    highest_similarity = similarity
            async with self.database.session_factory() as session:
                candidate = await session.scalar(
                    select(TopicCandidate).where(
                        TopicCandidate.run_id == run_id,
                        TopicCandidate.normalized_key == normalized_key,
                    )
                )
                if matched_cluster is None:
                    cluster = await session.scalar(
                        select(TopicCluster).where(TopicCluster.normalized_key == normalized_key)
                    )
                    if cluster is None:
                        cluster = TopicCluster(
                            normalized_key=normalized_key,
                            label=title[:500],
                            category_slug=category,
                            related_subjects=list(
                                dict.fromkeys([value for value in [subcategory, category] if value])
                            ),
                            embedding=vector,
                            embedding_model=embedding_model if vector else None,
                            updated_at=datetime.now(UTC),
                        )
                        session.add(cluster)
                        await session.flush()
                        existing_clusters.append(cluster)
                else:
                    cluster = await session.get(TopicCluster, matched_cluster.id)
                    assert cluster is not None
                    subjects = list(cluster.related_subjects or [])
                    for value in [category, subcategory]:
                        if value and value not in subjects:
                            subjects.append(value)
                    cluster.related_subjects = subjects[:30]
                    cluster.category_slug = cluster.category_slug or category
                    cluster.updated_at = datetime.now(UTC)
                    if not cluster.embedding and vector:
                        cluster.embedding = vector
                        cluster.embedding_model = embedding_model
                known_sources = (
                    {
                        str(value)
                        for value in await session.scalars(
                            select(CandidateSource.source_id).where(
                                CandidateSource.candidate_id == candidate.id
                            )
                        )
                    }
                    if candidate
                    else set()
                )
                source_ids: set[str] = set()
                for signal in source_signals:
                    source_id = str(signal.source_id)
                    source_ids.add(source_id)
                    if await session.get(RunSource, (run_id, signal.source_id)) is None:
                        session.add(RunSource(run_id=run_id, source_id=signal.source_id))
                    if candidate and source_id in known_sources:
                        continue
                    if candidate:
                        session.add(
                            CandidateSource(candidate_id=candidate.id, source_id=signal.source_id)
                        )
                related = list(dict.fromkeys([value for value in [category, subcategory] if value]))
                if candidate is None:
                    event_date = next(
                        (item.event_date for item in source_signals if item.event_date), None
                    )
                    manual_angle = (
                        group_data.get("angle")
                        if isinstance(group_data.get("angle"), str)
                        else None
                    )
                    candidate = TopicCandidate(
                        run_id=run_id,
                        cluster_id=cluster.id,
                        normalized_key=normalized_key,
                        working_title=title[:1000],
                        category_slug=category,
                        subcategory=subcategory,
                        related_subjects=related,
                        trend_types=[],
                        story_angle=manual_angle,
                        rationale=(
                            "Candidate extracted from public search/platform metadata or a "
                            "user-provided lead; evidence is not independently verified."
                        ),
                        evergreen_potential=next(
                            (
                                item.evergreen_potential
                                for item in categories
                                if item.slug == subcategory
                            ),
                            None,
                        ),
                        timeliness="unknown",
                        qualitative_interest="unknown",
                        momentum_status="insufficient_history",
                        event_date=_aware(event_date),
                        trend_metrics={},
                        evidence_count=len(source_ids),
                        discovered_at=datetime.now(UTC),
                        created_at=datetime.now(UTC),
                        updated_at=datetime.now(UTC),
                    )
                    session.add(candidate)
                    await session.flush()
                    for source_id in source_ids:
                        session.add(
                            CandidateSource(
                                candidate_id=candidate.id, source_id=uuid.UUID(source_id)
                            )
                        )
                else:
                    candidate.evidence_count = len(known_sources | source_ids)
                    candidate.updated_at = datetime.now(UTC)
                    if not candidate.story_angle and isinstance(group_data.get("angle"), str):
                        candidate.story_angle = str(group_data["angle"])[:1200]
                await session.commit()
                candidate_ids.append(str(candidate.id))
        return {"candidate_ids": list(dict.fromkeys(candidate_ids))}

    @staticmethod
    def _match_category(
        title: str,
        categories: list[NicheCategory],
        explicit_category: object,
        explicit_subcategory: object,
    ) -> tuple[str | None, str | None]:
        by_slug = {item.slug: item for item in categories if item.enabled}
        by_name = {item.name.casefold(): item for item in categories if item.enabled}
        explicit_values = [
            value for value in (explicit_subcategory, explicit_category) if isinstance(value, str)
        ]
        for value in explicit_values:
            explicit = by_slug.get(value) or by_name.get(value.casefold())
            if explicit is None:
                continue
            if explicit.category_type == "main":
                return explicit.slug, None
            parent = next((item for item in categories if item.id == explicit.parent_id), None)
            if parent is not None:
                return parent.slug, explicit.slug
        lowered = title.casefold()
        best: tuple[int, NicheCategory] | None = None
        for category in categories:
            if category.category_type != "subcategory" or not category.enabled:
                continue
            score = sum(
                1
                for keyword in (category.keywords or [])
                if isinstance(keyword, str) and keyword.casefold() in lowered
            )
            if score and (best is None or score > best[0]):
                best = (score, category)
        if best is None:
            return None, None
        parent = next((item for item in categories if item.id == best[1].parent_id), None)
        return (parent.slug if parent else None, best[1].slug)

    async def _analyze_trends(self, state: DiscoveryState) -> DiscoveryState:
        trend_model_calls = 0
        candidate_ids = [uuid.UUID(value) for value in state.get("candidate_ids", [])]
        now = datetime.now(UTC)
        windows = list(state.get("niche_config", {}).get("discovery_windows_days", [7, 14, 30, 90]))
        windows = sorted(
            set(int(value) for value in windows if isinstance(value, int) and value > 0)
        )
        if not windows:
            windows = [7, 14, 30, 90]
        competitor_observations = await self.service.competitors.observations(
            limit_videos_per_channel=300
        )
        competitor_subjects = [
            video.title for channel in competitor_observations for video in channel.videos
        ]
        for candidate_id in candidate_ids:
            async with self.database.session_factory() as session:
                candidate = await session.get(TopicCandidate, candidate_id)
                if candidate is None:
                    continue
                sources = list(
                    (
                        await session.scalars(
                            select(SourceRegistry)
                            .join(CandidateSource, CandidateSource.source_id == SourceRegistry.id)
                            .where(CandidateSource.candidate_id == candidate_id)
                        )
                    ).all()
                )
                previous_count = int(
                    await session.scalar(
                        select(func.count())
                        .select_from(DiscoverySignal)
                        .where(
                            DiscoverySignal.normalized_key == candidate.normalized_key,
                            DiscoverySignal.observed_at < now - timedelta(days=7),
                        )
                    )
                    or 0
                )
                counts: dict[str, int | None] = {}
                for days in windows:
                    count = int(
                        await session.scalar(
                            select(func.count(func.distinct(DiscoverySignal.source_id))).where(
                                DiscoverySignal.normalized_key == candidate.normalized_key,
                                DiscoverySignal.observed_at >= now - timedelta(days=days),
                            )
                        )
                        or 0
                    )
                    counts[f"observations_{days}d"] = count
                recent_7 = counts.get("observations_7d")
                previous_7 = None
                if previous_count:
                    previous_7 = int(
                        await session.scalar(
                            select(func.count(func.distinct(DiscoverySignal.source_id))).where(
                                DiscoverySignal.normalized_key == candidate.normalized_key,
                                DiscoverySignal.observed_at >= now - timedelta(days=14),
                                DiscoverySignal.observed_at < now - timedelta(days=7),
                            )
                        )
                        or 0
                    )
                category_row = (
                    await session.scalar(
                        select(NicheCategory).where(NicheCategory.slug == candidate.subcategory)
                    )
                    if candidate.subcategory
                    else None
                )
                event_date = _aware(candidate.event_date)
                payload = TrendAnalysisInput(
                    title=candidate.working_title,
                    category_slug=candidate.category_slug,
                    subcategory=candidate.subcategory,
                    sources=[self._agent_evidence(source) for source in sources],
                    competitor_subjects=competitor_subjects,
                    observations={"recent_7d": recent_7, "previous_7d": previous_7, **counts},
                    previous_period_observations={"previous_7d": previous_7},
                    event_date=event_date.isoformat() if event_date else None,
                    evergreen_potential=category_row.evergreen_potential if category_row else None,
                )
                # Leave the DB session before model requests.
                # Never hold a connection during inference.
            # Model calls are rationed per run so discovery cannot use up the quota
            # that script writing depends on; momentum itself is always computed.
            trend_model_calls += 1
            result = await self.trend_agent.analyze(
                payload,
                use_model=trend_model_calls <= self.service.settings.discovery_trend_llm_calls,
            )
            metrics = {
                **counts,
                "recent_7d": recent_7,
                "previous_7d": previous_7,
                "momentum_status": result.momentum_status,
                "method": "persisted_observation_counts",
                "audience_interest_growth": "unknown_without_authorized_interest_history",
            }
            async with self.database.session_factory() as session:
                row = await session.get(TopicCandidate, candidate_id)
                if row:
                    row.story_angle = result.story_angle[:1200]
                    row.rationale = result.rationale[:1600]
                    row.trend_types = list(result.trend_types)
                    row.evergreen_potential = payload.evergreen_potential
                    row.timeliness = result.timeliness
                    row.qualitative_interest = result.qualitative_interest
                    row.momentum_status = result.momentum_status
                    row.trend_metrics = metrics
                    row.updated_at = now
                    await session.commit()
        return {"candidate_ids": [str(value) for value in candidate_ids]}

    async def _analyze_competitors(self, state: DiscoveryState) -> DiscoveryState:
        if not state.get("request_data", {}).get("include_competitor_analysis", True):
            return {
                "competitor_analysis": {
                    "channels": [],
                    "analysis_scope": "Skipped by request configuration",
                    "limitations": ["Competitor analysis was disabled for this discovery run."],
                },
                "competitor_matches": {},
            }
        observations = await self.service.competitors.observations(limit_videos_per_channel=300)
        titles = []
        async with self.database.session_factory() as session:
            candidates = list(
                (
                    await session.scalars(
                        select(TopicCandidate).where(
                            TopicCandidate.id.in_(
                                [uuid.UUID(value) for value in state.get("candidate_ids", [])]
                            )
                        )
                    )
                ).all()
            )
            titles = [row.working_title for row in candidates]
        output = self.competitor_agent.analyze(
            CompetitorAnalysisInput(
                channels=observations,
                discovered_topics=titles,
            )
        )
        video_items = [video for channel in observations for video in channel.videos]
        matches: dict[str, dict[str, Any]] = {}
        for candidate in candidates:
            related = [
                video
                for video in video_items
                if lexical_similarity(candidate.working_title, video.title) >= 0.28
            ]
            matches[str(candidate.id)] = {
                "tracked_sample_size": len(video_items),
                "matched_video_count": len(related),
                "matched_video_titles": [video.title for video in related[:15]],
                "matched_views_per_day": [
                    rate
                    for video in related
                    if (rate := self._estimate_views_per_day(video)) is not None
                ],
                "all_views_per_day": [
                    rate
                    for video in video_items
                    if (rate := self._estimate_views_per_day(video)) is not None
                ],
                "sample_limitations": [
                    "Tracked sample only; absence here does not prove platform-wide absence.",
                    "No private competitor analytics are available.",
                ],
            }
        return {
            "competitor_analysis": output.model_dump(mode="json"),
            "competitor_matches": matches,
        }

    async def _score_opportunities(self, state: DiscoveryState) -> DiscoveryState:
        candidate_ids = [uuid.UUID(value) for value in state.get("candidate_ids", [])]
        score_ids: list[str] = []
        config = state.get("scoring_config", {})
        weights = dict(config.get("weights", {}))
        version = str(config.get("version", 1))
        min_completeness = float(config.get("min_data_completeness", 0.4))
        # Public figures are fetched before any database session is opened, so a slow
        # provider never holds a connection.
        measurements: dict[uuid.UUID, TopicMeasurement] = {}
        if self.service.social.enabled and candidate_ids:
            async with self.database.session_factory() as session:
                titles = {
                    row.id: row.working_title
                    for row in (
                        await session.scalars(
                            select(TopicCandidate).where(TopicCandidate.id.in_(candidate_ids))
                        )
                    ).all()
                }
            gate = asyncio.Semaphore(4)

            async def measure_one(key: uuid.UUID, title: str) -> None:
                async with gate:
                    try:
                        measurements[key] = await self.service.social.measure(title)
                    except Exception as exc:  # best effort: unknown stays unknown
                        logger.warning(
                            "topic_measurement_failed",
                            extra={"exception_type": type(exc).__name__},
                        )

            await asyncio.gather(*(measure_one(key, title) for key, title in titles.items()))
        for candidate_id in candidate_ids:
            async with self.database.session_factory() as session:
                candidate = await session.get(TopicCandidate, candidate_id)
                if candidate is None:
                    continue
                existing = await session.scalar(
                    select(OpportunityScore).where(
                        OpportunityScore.candidate_id == candidate_id,
                        OpportunityScore.scoring_version == version,
                    )
                )
                if existing is not None:
                    score_ids.append(str(existing.id))
                    continue
                measured = measurements.get(candidate_id)
                if measured is not None:
                    candidate.trend_metrics = {
                        **dict(candidate.trend_metrics or {}),
                        "market_figures": measured.as_dict(),
                    }
                sources = list(
                    (
                        await session.scalars(
                            select(SourceRegistry)
                            .join(CandidateSource, CandidateSource.source_id == SourceRegistry.id)
                            .where(CandidateSource.candidate_id == candidate_id)
                        )
                    ).all()
                )
                source_count = len(sources)
                source_types = {source.source_type for source in sources}
                competitor_data = state.get("competitor_matches", {}).get(str(candidate_id), {})
                matched_rates = competitor_data.get("matched_views_per_day", [])
                all_rates = competitor_data.get("all_views_per_day", [])
                dimensions: dict[str, DimensionAssessment] = {}
                evidence_ids = [str(source.id) for source in sources]
                social_sources = [
                    source
                    for source in sources
                    if source.provider == "social_signals" and source.platform != "google_news"
                ]
                social_engagement = sum(
                    int((source.external_metadata or {}).get("engagement") or 0)
                    for source in social_sources
                )
                working_title = candidate.working_title
                # Audience proxy only uses age-normalized public video rates for a comparison.
                # Search coverage alone is not audience demand.
                if matched_rates and all_rates:
                    baseline = sorted(all_rates)[len(all_rates) // 2]
                    matched = sorted(matched_rates)[len(matched_rates) // 2]
                    ratio = matched / max(baseline, 1.0)
                    value = max(0.0, min(100.0, 50 + 25 * math.log2(max(ratio, 0.01))))
                    dimensions["audience_demand"] = DimensionAssessment(
                        value=round(value, 2),
                        basis="estimated",
                        reason=(
                            f"Estimated from median age-normalized public views-per-day for "
                            f"{len(matched_rates)} topic-matched videos relative to "
                            f"{len(all_rates)} tracked public videos; "
                            "this is not audience analytics."
                        ),
                        evidence_ids=evidence_ids,
                        data_points=len(matched_rates),
                    )
                elif measured is not None and (
                    demand := demand_value(measured, social_engagement, len(social_sources))
                ):
                    dimensions["audience_demand"] = DimensionAssessment(
                        value=demand[0],
                        basis="observed",
                        reason=demand[1],
                        evidence_ids=evidence_ids,
                        data_points=demand[2],
                    )
                else:
                    dimensions["audience_demand"] = DimensionAssessment(
                        value=None,
                        basis="unknown",
                        reason=(
                            "No comparable age-normalized public video sample was available; "
                            "search-result counts are not audience demand."
                        ),
                        evidence_ids=evidence_ids,
                        data_points=0,
                    )
                if candidate.category_slug:
                    dimensions["niche_relevance"] = DimensionAssessment(
                        value=82 if candidate.subcategory else 65,
                        basis="estimated",
                        reason=(
                            "Category alignment is inferred from the configurable niche taxonomy "
                            "and title/keyword matching, not audience measurement."
                        ),
                        evidence_ids=evidence_ids,
                        data_points=1,
                    )
                else:
                    dimensions["niche_relevance"] = DimensionAssessment(
                        value=None,
                        basis="unknown",
                        reason="No category was confidently mapped to the configured taxonomy.",
                        evidence_ids=evidence_ids,
                    )
                tracked_sample = int(competitor_data.get("tracked_sample_size", 0))
                matched_count = int(competitor_data.get("matched_video_count", 0))
                if tracked_sample:
                    coverage = min(1.0, matched_count / tracked_sample)
                    dimensions["competitive_opportunity"] = DimensionAssessment(
                        value=round((1 - coverage) * 100, 2),
                        basis="estimated",
                        reason=(
                            f"A sample-based gap: {matched_count} title/description matches "
                            f"among {tracked_sample} tracked videos. This does not represent "
                            "all competitors or the entire platform."
                        ),
                        evidence_ids=evidence_ids,
                        data_points=tracked_sample,
                    )
                elif measured is not None and (room := competition_value(measured)):
                    dimensions["competitive_opportunity"] = DimensionAssessment(
                        value=room[0],
                        basis="observed",
                        reason=room[1],
                        evidence_ids=evidence_ids,
                        data_points=room[2],
                    )
                else:
                    dimensions["competitive_opportunity"] = DimensionAssessment(
                        value=None,
                        basis="unknown",
                        reason=(
                            "No current tracked competitor video sample exists; a platform-wide "
                            "content gap cannot be inferred."
                        ),
                        evidence_ids=evidence_ids,
                    )
                dates = [
                    _aware(source.publication_date) for source in sources if source.publication_date
                ]
                event_date = _aware(candidate.event_date)
                if event_date:
                    days_until = (event_date - datetime.now(UTC)).days
                    event_timeliness = (
                        90 if 0 <= days_until <= 30 else 70 if -30 <= days_until < 0 else 55
                    )
                    dimensions["timeliness"] = DimensionAssessment(
                        value=event_timeliness,
                        basis="observed",
                        reason=(
                            f"Explicit event date is {max(days_until, 0)} day(s) away or has "
                            "recently passed; verify context before production."
                        ),
                        evidence_ids=evidence_ids,
                        data_points=1,
                    )
                elif measured is not None and (pulse := timeliness_value(measured)):
                    dimensions["timeliness"] = DimensionAssessment(
                        value=pulse[0],
                        basis="observed",
                        reason=pulse[1],
                        evidence_ids=evidence_ids,
                        data_points=pulse[2],
                    )
                elif dates:
                    age_days = min(
                        max(0, (datetime.now(UTC) - value).days)
                        for value in dates
                        if value is not None
                    )
                    dimensions["timeliness"] = DimensionAssessment(
                        value=85
                        if age_days <= 7
                        else 70
                        if age_days <= 30
                        else 55
                        if age_days <= 90
                        else 35,
                        basis="estimated",
                        reason=(
                            f"Based on the newest of {len(dates)} source publication dates "
                            f"({age_days} day(s) old); publication recency is not proof of future "
                            "documentary performance."
                        ),
                        evidence_ids=evidence_ids,
                        data_points=len(dates),
                    )
                else:
                    dimensions["timeliness"] = DimensionAssessment(
                        value=None,
                        basis="unknown",
                        reason="No publication date or event date was available.",
                        evidence_ids=evidence_ids,
                    )
                if candidate.evergreen_potential is not None:
                    dimensions["evergreen_value"] = DimensionAssessment(
                        value=float(candidate.evergreen_potential),
                        basis="estimated",
                        reason=(
                            "Editorial evergreen prior from the configurable niche taxonomy; "
                            "not a measured audience statistic."
                        ),
                        evidence_ids=evidence_ids,
                        data_points=1,
                    )
                else:
                    dimensions["evergreen_value"] = DimensionAssessment(
                        value=None,
                        basis="unknown",
                        reason="The taxonomy has no evergreen assessment for this subject.",
                        evidence_ids=evidence_ids,
                    )
                if tracked_sample and competitor_data.get("matched_video_titles") is not None:
                    angle = candidate.story_angle or candidate.working_title
                    similarity = max(
                        (
                            lexical_similarity(angle, title)
                            for title in competitor_data.get("matched_video_titles", [])
                        ),
                        default=0.0,
                    )
                    dimensions["originality"] = DimensionAssessment(
                        value=round(max(0.0, min(100.0, 100 * (1 - similarity))), 2),
                        basis="estimated",
                        reason=(
                            "Distinctiveness estimate from lexical overlap with the currently "
                            "tracked competitor title sample; it does not assess visual or script "
                            "originality."
                        ),
                        evidence_ids=evidence_ids,
                        data_points=tracked_sample,
                    )
                elif measured is not None and measured.youtube_titles:
                    angle = candidate.story_angle or working_title
                    closest = max(
                        measured.youtube_titles,
                        key=lambda title: lexical_similarity(angle, title),
                    )
                    similarity = lexical_similarity(angle, closest)
                    dimensions["originality"] = DimensionAssessment(
                        value=round(max(0.0, min(100.0, 100 * (1 - similarity))), 2),
                        basis="observed",
                        reason=(
                            f"Compared with {len(measured.youtube_titles)} YouTube videos already "
                            f'published on this topic; the closest title is "{closest[:120]}" '
                            f"at {similarity:.0%} word overlap."
                        ),
                        evidence_ids=evidence_ids,
                        data_points=len(measured.youtube_titles),
                    )
                else:
                    dimensions["originality"] = DimensionAssessment(
                        value=None,
                        basis="unknown",
                        reason=(
                            "No tracked competitor title sample is available to compare this "
                            "angle against."
                        ),
                        evidence_ids=evidence_ids,
                    )
                qualifying_source_types = {
                    "primary_source",
                    "government_institutional",
                    "academic",
                    "reputable_news",
                    "specialist_publication",
                }
                higher_quality_count = len(qualifying_source_types & source_types)
                if source_count:
                    feasibility_value = min(90, 35 + source_count * 8 + higher_quality_count * 8)
                    dimensions["feasibility"] = DimensionAssessment(
                        value=float(feasibility_value),
                        basis="estimated",
                        reason=(
                            f"Estimated from {source_count} available source records, including "
                            f"{higher_quality_count} classified research-source type(s); source "
                            "quality, access, rights and completeness remain unverified."
                        ),
                        evidence_ids=evidence_ids,
                        data_points=source_count,
                    )
                else:
                    dimensions["feasibility"] = DimensionAssessment(
                        value=None,
                        basis="unknown",
                        reason="No source records are linked to this candidate.",
                    )
                result = self.scoring_agent.run(
                    dimensions,
                    weights=weights,
                    min_data_completeness=min_completeness,
                    evidence_source_count=source_count,
                    distinct_source_types=len(source_types),
                    methodology_version="phase2-v1",
                )
                score = OpportunityScore(
                    candidate_id=candidate_id,
                    scoring_version=version,
                    dimensions=result.dimensions,
                    total_score=result.total_score,
                    data_completeness=result.data_completeness,
                    confidence=result.confidence,
                    ranking_eligible=result.ranking_eligible,
                    missing_data=list(result.missing_data),
                    methodology_version=result.methodology_version,
                )
                session.add(score)
                await session.commit()
                await session.refresh(score)
                score_ids.append(str(score.id))
        return {"score_ids": score_ids}

    async def _generate_proposals(self, state: DiscoveryState) -> DiscoveryState:
        if not state.get("request_data", {}).get("include_proposals", True):
            return {"proposal_ids": []}
        candidate_ids = [uuid.UUID(value) for value in state.get("candidate_ids", [])]
        version = str(state.get("scoring_config", {}).get("version", 1))
        niche_cfg = state.get("niche_config", {})
        preset = preset_for_active(niche_cfg.get("active_niche"), niche_cfg.get("niche_label"))
        async with self.database.session_factory() as session:
            pairs = []
            for candidate_id in candidate_ids:
                candidate = await session.get(TopicCandidate, candidate_id)
                if candidate is None:
                    continue
                score = await session.scalar(
                    select(OpportunityScore).where(
                        OpportunityScore.candidate_id == candidate_id,
                        OpportunityScore.scoring_version == version,
                        OpportunityScore.ranking_eligible.is_(True),
                    )
                )
                if score is not None:
                    pairs.append((candidate, score))

            # Rank by evidence score blended with "would people watch this" so
            # strong-evidence but dull topics do not crowd out exciting ones.
            def _rank(item: Any) -> float:
                watch = score_watchability(
                    item[0].working_title,
                    trend_types=list(item[0].trend_types or []),
                    source_count=0,
                ).score
                return 0.55 * (item[1].total_score or 0) + 0.45 * watch

            pairs.sort(key=_rank, reverse=True)
            batch_size = int(state.get("niche_config", {}).get("discovery_batch_size", 8))
            selected = pairs[: min(batch_size, 8)]
            if len(pairs) > len(selected):
                exciting = [
                    p
                    for p in selected
                    if score_watchability(
                        p[0].working_title, trend_types=list(p[0].trend_types or [])
                    ).score
                    >= 45
                ]
                selected = exciting or selected
        proposal_ids: list[str] = []
        for candidate, score in selected:
            sources = await self._candidate_evidence(candidate.id)
            competitor_data = state.get("competitor_matches", {}).get(str(candidate.id), {})
            category_name = next(
                (
                    str(row.get("name"))
                    for row in state.get("categories", [])
                    if row.get("slug") == candidate.category_slug
                ),
                candidate.category_slug or "Documentary research",
            )
            content, generation_method, warnings = await self.strategist_agent.run(
                topic=candidate.working_title,
                category=category_name,
                subcategory=candidate.subcategory,
                story_angle=candidate.story_angle or candidate.working_title,
                rationale=candidate.rationale
                or "Evidence is incomplete; validate before production.",
                target_audience=str(
                    state.get("niche_config", {}).get(
                        "target_audience", "Curious documentary viewers"
                    )
                ),
                score=score.total_score,
                confidence=score.confidence,
                trend_types=list(candidate.trend_types or []),
                competitor_observations=list(competitor_data.get("matched_video_titles", [])),
                content_gaps=[candidate.working_title]
                if not competitor_data.get("matched_video_count")
                and competitor_data.get("tracked_sample_size")
                else [],
                sources=sources,
                niche_label=preset.name,
                hook_style=preset.hook_style,
                content_format=preset.content_format,
            )
            if warnings:
                current_warnings = list(state.get("warnings", []))
                current_warnings.extend(warnings)
                state["warnings"] = current_warnings[-100:]
            async with self.database.session_factory() as session:
                existing = await session.scalar(
                    select(DocumentaryProposal).where(
                        DocumentaryProposal.run_id == uuid.UUID(state["run_id"]),
                        DocumentaryProposal.candidate_id == candidate.id,
                    )
                )
                if existing:
                    existing.content = content.model_dump(mode="json")
                    existing.generation_method = generation_method
                    existing.opportunity_score = score.total_score
                    existing.confidence = score.confidence
                    existing.working_title = content.working_title
                    existing.updated_at = datetime.now(UTC)
                    proposal = existing
                else:
                    proposal = DocumentaryProposal(
                        run_id=uuid.UUID(state["run_id"]),
                        candidate_id=candidate.id,
                        working_title=content.working_title,
                        status="draft",
                        content=content.model_dump(mode="json"),
                        generation_method=generation_method,
                        opportunity_score=score.total_score,
                        confidence=score.confidence,
                    )
                    session.add(proposal)
                    await session.flush()
                allowed_sources = {uuid.UUID(source.source_id) for source in sources}
                for source_id in allowed_sources:
                    if await session.get(ProposalSource, (proposal.id, source_id)) is None:
                        session.add(ProposalSource(proposal_id=proposal.id, source_id=source_id))
                await session.commit()
                proposal_ids.append(str(proposal.id))
        return {"proposal_ids": proposal_ids}

    async def _quality_check(self, state: DiscoveryState) -> DiscoveryState:
        warnings = list(state.get("warnings", []))
        async with self.database.session_factory() as session:
            candidates = (
                list(
                    (
                        await session.scalars(
                            select(TopicCandidate).where(
                                TopicCandidate.id.in_(
                                    [uuid.UUID(value) for value in state.get("candidate_ids", [])]
                                )
                            )
                        )
                    ).all()
                )
                if state.get("candidate_ids")
                else []
            )
            scores = (
                list(
                    (
                        await session.scalars(
                            select(OpportunityScore).where(
                                OpportunityScore.id.in_(
                                    [uuid.UUID(value) for value in state.get("score_ids", [])]
                                )
                            )
                        )
                    ).all()
                )
                if state.get("score_ids")
                else []
            )
            proposals = (
                list(
                    (
                        await session.scalars(
                            select(DocumentaryProposal).where(
                                DocumentaryProposal.id.in_(
                                    [uuid.UUID(value) for value in state.get("proposal_ids", [])]
                                )
                            )
                        )
                    ).all()
                )
                if state.get("proposal_ids")
                else []
            )
            for proposal in proposals:
                refs = set(proposal.content.get("evidence_ids", []))
                valid_sources = set(
                    str(value)
                    for value in await session.scalars(
                        select(ProposalSource.source_id).where(
                            ProposalSource.proposal_id == proposal.id
                        )
                    )
                )
                if not refs.issubset(valid_sources):
                    warnings.append(
                        f"Proposal {proposal.id} contains an unresolved evidence reference "
                        "and requires review."
                    )
            for score in scores:
                for name, component in score.dimensions.items():
                    if component.get("basis") == "unknown" and component.get("value") is not None:
                        raise ValueError(
                            f"Quality check rejected an invented value for unknown "
                            f"dimension {name}."
                        )
        if len(candidates) != len(set(state.get("candidate_ids", []))):
            warnings.append("Some candidate rows were not found during the final integrity check.")
        return {"warnings": list(dict.fromkeys(warnings))[-100:]}

    async def _finalize(self, state: DiscoveryState) -> DiscoveryState:
        if state.get("cancelled", False):
            return {"current_node": "cancelled", "cancelled": True}
        run_id = uuid.UUID(state["run_id"])
        completed_at = datetime.now(UTC)
        async with self.database.session_factory() as session:
            run = await session.get(DiscoveryRun, run_id)
            if run:
                run.status = "completed"
                run.current_node = "completed"
                run.progress = 1.0
                run.completed_at = completed_at
                run.lease_until = None
                run.sources_collected = len(set(state.get("source_ids", [])))
                run.opportunities_found = len(set(state.get("candidate_ids", [])))
                run.error_count = len(state.get("errors", []))
                run.error_summary = {
                    "warnings": state.get("warnings", [])[-20:],
                    "errors": state.get("errors", [])[-10:],
                }
                run.stage_status = dict(state.get("stage_status", {}))
                run.state_json = self._json_safe_state(state)
                await session.commit()
        return {"current_node": "completed", "progress": 1.0}

    async def _candidate_evidence(self, candidate_id: uuid.UUID) -> list[AgentEvidence]:
        async with self.database.session_factory() as session:
            sources = list(
                (
                    await session.scalars(
                        select(SourceRegistry)
                        .join(CandidateSource, CandidateSource.source_id == SourceRegistry.id)
                        .where(CandidateSource.candidate_id == candidate_id)
                    )
                ).all()
            )
        return [self._agent_evidence(row) for row in sources]

    @staticmethod
    def _agent_evidence(row: SourceRegistry) -> AgentEvidence:
        return AgentEvidence(
            source_id=str(row.id),
            title=row.title,
            publisher=row.publisher,
            source_type=row.source_type
            if row.source_type
            in {
                "primary_source",
                "government_institutional",
                "academic",
                "reputable_news",
                "specialist_publication",
                "commentary",
                "social_media",
                "search_snippet",
                "platform_metadata",
                "manual_lead",
                "unverified",
            }
            else "unverified",
            excerpt=(row.excerpt or "")[:700],
            url=row.original_url,
            publication_date=_aware_iso(row.publication_date),
            event_date=_aware_iso(row.event_date),
        )

    @staticmethod
    def _estimate_views_per_day(video: CompetitorVideoObservation) -> float | None:
        if video.view_count is None:
            return None
        published_at = DiscoveryWorkflow._parse_datetime(video.published_at)
        if published_at is None:
            return None
        age_days = max(1.0, (datetime.now(UTC) - published_at).total_seconds() / 86400)
        return round(video.view_count / age_days, 2)

    @staticmethod
    def _parse_datetime(value: Any) -> datetime | None:
        if not isinstance(value, str):
            return None
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)

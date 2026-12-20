from __future__ import annotations

import hashlib
import logging
import uuid
from datetime import UTC, datetime, time, timedelta
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy import and_, func, select, update
from sqlalchemy.exc import IntegrityError

from app.connectors.registry import ConnectorRegistry
from app.core.config import Settings
from app.database.engine import Database
from app.intelligence.competitors import CompetitorService
from app.intelligence.niche_presets import (
    DEFAULT_PRESET_SLUG,
    PRESETS,
    NichePreset,
    preset_for_active,
    resolve_preset,
    slugify,
)
from app.intelligence.niche_scope import _niche_run_ids, active_niche_slug
from app.intelligence.taxonomy import DEFAULT_WEIGHTS, seed_defaults, taxonomy_payload
from app.models import (
    ApiUsageEvent,
    CandidateSource,
    CompetitorChannel,
    CompetitorVideo,
    DiscoveryRun,
    DiscoverySignal,
    DocumentaryProposal,
    IntelligenceJob,
    IntelligenceSchedule,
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
from app.schemas.intelligence import (
    ConnectorStatusItem,
    ConnectorStatusResponse,
    DiscoveryRunList,
    DiscoveryRunOut,
    ManualLeadCreate,
    ManualLeadOut,
    NicheConfigurationOut,
    NicheConfigurationUpdate,
    NichePresetList,
    NichePresetOut,
    NicheSwitchRequest,
    OpportunityDetail,
    OpportunityList,
    OpportunityOut,
    ProposalList,
    ProposalOut,
    ProposalUpdate,
    ScheduleOut,
    ScheduleUpdate,
    ScoringConfigurationOut,
    ScoringConfigurationUpdate,
    SocialPlatformStatus,
    SocialTrendList,
    SocialTrendPost,
    SourceList,
    SourceOut,
    TaxonomyCategoryIn,
    TaxonomyCategoryList,
    TaxonomyCategoryOut,
    TrendList,
    TrendOut,
)
from app.services.health import redis_is_ready
from app.services.llm.retry import LLMRouter

logger = logging.getLogger(__name__)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _aware_iso(value: datetime | None) -> str | None:
    aware = _aware(value)
    return aware.isoformat() if aware is not None else None


def _canonical_url(value: str) -> tuple[str, str]:
    parsed = urlsplit(value)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username
        or parsed.password
    ):
        raise ValueError(
            "Source URLs must be public HTTP or HTTPS URLs without embedded credentials."
        )
    query = [
        (key, item)
        for key, item in parse_qsl(parsed.query, keep_blank_values=True)
        if not key.casefold().startswith("utm_") and key.casefold() not in {"fbclid", "gclid"}
    ]
    canonical = urlunsplit(
        (parsed.scheme.lower(), parsed.netloc.lower(), parsed.path or "/", urlencode(query), "")
    )
    return canonical, hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _source_out(row: SourceRegistry) -> SourceOut:
    return SourceOut(
        id=row.id,
        title=row.title,
        original_url=row.original_url,
        publisher=row.publisher,
        author=row.author,
        publication_date=_aware(row.publication_date),
        event_date=_aware(row.event_date),
        retrieved_at=_aware(row.retrieved_at) or datetime.now(UTC),
        source_type=row.source_type,
        platform=row.platform,
        provider=row.provider,
        excerpt=row.excerpt,
        content_identifier=row.content_identifier,
        reliability_assessment=row.reliability_assessment,
        availability_status=row.availability_status,
        is_manual=row.is_manual,
        retention_expires_at=_aware(row.retention_expires_at),
        engagement=_engagement(row),
        metrics=dict((row.external_metadata or {}).get("metrics") or {})
        if row.provider == "social_signals"
        else {},
    )


def _engagement(row: SourceRegistry) -> int | None:
    value = (row.external_metadata or {}).get("engagement")
    if row.provider != "social_signals" or row.platform == "google_news":
        return None
    return int(value) if isinstance(value, int | float) else None


def _run_out(row: DiscoveryRun) -> DiscoveryRunOut:
    return DiscoveryRunOut(
        id=row.id,
        status=row.status,
        triggered_by=row.triggered_by,
        current_node=row.current_node,
        progress=row.progress,
        stage_status=dict(row.stage_status or {}),
        sources_collected=row.sources_collected,
        opportunities_found=row.opportunities_found,
        error_count=row.error_count,
        error_summary=dict(row.error_summary or {}),
        attempt_count=row.attempt_count,
        max_attempts=row.max_attempts,
        created_at=_aware(row.created_at) or datetime.now(UTC),
        started_at=_aware(row.started_at),
        completed_at=_aware(row.completed_at),
    )


def _opportunity_out(
    candidate: TopicCandidate,
    score: OpportunityScore | None,
    *,
    origin: str = "auto",
    proposal: DocumentaryProposal | None = None,
) -> OpportunityOut:
    return OpportunityOut(
        origin=origin,
        proposal_id=proposal.id if proposal else None,
        decision=_decision(proposal),
        id=candidate.id,
        run_id=candidate.run_id,
        cluster_id=candidate.cluster_id,
        working_title=candidate.working_title,
        category_slug=candidate.category_slug,
        subcategory=candidate.subcategory,
        related_subjects=list(candidate.related_subjects or []),
        trend_types=list(candidate.trend_types or []),
        story_angle=candidate.story_angle,
        rationale=candidate.rationale,
        evergreen_potential=candidate.evergreen_potential,
        event_date=_aware(candidate.event_date),
        timeliness=candidate.timeliness,
        qualitative_interest=candidate.qualitative_interest,
        momentum_status=candidate.momentum_status,
        trend_metrics=dict(candidate.trend_metrics or {}),
        evidence_count=candidate.evidence_count,
        discovered_at=_aware(candidate.discovered_at) or datetime.now(UTC),
        score=score.total_score if score else None,
        scoring_version=score.scoring_version if score else None,
        methodology_version=score.methodology_version if score else None,
        confidence=score.confidence if score else "low",
        data_completeness=score.data_completeness if score else 0.0,
        ranking_eligible=score.ranking_eligible if score else False,
        dimensions=dict(score.dimensions or {}) if score else {},
    )


def _decision(proposal: DocumentaryProposal | None) -> str:
    """What the user decided about an opportunity: undecided, approved or rejected."""
    if proposal is None or proposal.status in {"draft", "saved"}:
        return "undecided"
    return "approved" if proposal.status == "approved" else "rejected"


# Discovery runs the user queued themselves, as opposed to refreshes and schedules.
QUEUED_TRIGGERS = ("manual",)


class IntelligenceService:
    def __init__(
        self,
        database: Database,
        settings: Settings,
        *,
        redis_client: Any | None,
        llm_router: LLMRouter,
    ) -> None:
        self.database = database
        self.settings = settings
        self.redis_client: Any | None = redis_client
        self.llm_router = llm_router
        self._bootstrapped = False
        self.connectors = ConnectorRegistry(
            settings,
            redis_client=redis_client,
            usage_recorder=self.record_usage,
            quota_guard=self.youtube_quota_allowed,
        )
        from app.intelligence.social_signals import SocialSignalCollector

        social_enabled = settings.social_signals_enabled
        if social_enabled is None:
            social_enabled = settings.environment != "test"
        self.social = SocialSignalCollector(
            x_bearer_token=settings.x_bearer_token.get_secret_value(),
            timeout_seconds=settings.social_signals_timeout_seconds,
            enabled=bool(social_enabled),
        )
        self.competitors = CompetitorService(
            database,
            self.connectors.youtube,
            retention_days=settings.youtube_data_retention_days,
        )
        from app.intelligence.research_service import ResearchService
        from app.intelligence.workflow import DiscoveryWorkflow
        from app.storytelling.service import DocumentaryScriptService

        self.workflow = DiscoveryWorkflow(self, llm_router=llm_router)
        self.research = ResearchService(self, llm_router)
        self.storytelling = DocumentaryScriptService(self, llm_router)

    async def bootstrap(self) -> None:
        if self._bootstrapped:
            return
        async with self.database.session_factory() as session:
            await seed_defaults(session)
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                async with self.database.session_factory() as retry_session:
                    await seed_defaults(retry_session)
                    await retry_session.commit()
        self._bootstrapped = True

    async def close(self) -> None:
        await self.research.close()
        await self.connectors.close()

    async def get_categories(self) -> TaxonomyCategoryList:
        await self.bootstrap()
        async with self.database.session_factory() as session:
            rows = list(
                (await session.scalars(select(NicheCategory).order_by(NicheCategory.name))).all()
            )
            parents = {row.id: row.slug for row in rows}
            items = [
                TaxonomyCategoryOut(
                    **taxonomy_payload(
                        row,
                        parents.get(row.parent_id) if row.parent_id is not None else None,
                    )
                )
                for row in rows
            ]
        return TaxonomyCategoryList(items=items, count=len(items))

    async def create_category(self, payload: TaxonomyCategoryIn) -> TaxonomyCategoryOut:
        await self.bootstrap()
        async with self.database.session_factory() as session:
            parent = None
            if payload.parent_slug:
                parent = await session.scalar(
                    select(NicheCategory).where(NicheCategory.slug == payload.parent_slug)
                )
                if parent is None:
                    raise ValueError("The parent category does not exist.")
                if payload.category_type == "main":
                    raise ValueError("A main category cannot have a parent.")
            elif payload.category_type == "subcategory":
                raise ValueError("A subcategory requires a parent category.")
            row = NicheCategory(
                slug=payload.slug,
                name=payload.name,
                category_type=payload.category_type,
                parent_id=parent.id if parent else None,
                description=payload.description,
                keywords=payload.keywords,
                evergreen_potential=payload.evergreen_potential,
                emerging=payload.emerging,
                enabled=payload.enabled,
            )
            session.add(row)
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                raise ValueError("A category with this slug already exists.") from None
            await session.refresh(row)
            return TaxonomyCategoryOut(**taxonomy_payload(row, parent.slug if parent else None))

    async def update_category(
        self, slug: str, payload: TaxonomyCategoryIn
    ) -> TaxonomyCategoryOut | None:
        await self.bootstrap()
        async with self.database.session_factory() as session:
            row = await session.scalar(select(NicheCategory).where(NicheCategory.slug == slug))
            if row is None:
                return None
            parent = None
            if payload.parent_slug:
                parent = await session.scalar(
                    select(NicheCategory).where(NicheCategory.slug == payload.parent_slug)
                )
                if parent is None:
                    raise ValueError("The parent category does not exist.")
                if parent.id == row.id:
                    raise ValueError("A category cannot be its own parent.")
            elif payload.category_type == "subcategory":
                raise ValueError("A subcategory requires a parent category.")
            row.slug = payload.slug
            row.name = payload.name
            row.category_type = payload.category_type
            row.parent_id = parent.id if parent else None
            row.description = payload.description
            row.keywords = payload.keywords
            row.evergreen_potential = payload.evergreen_potential
            row.emerging = payload.emerging
            row.enabled = payload.enabled
            row.updated_at = datetime.now(UTC)
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                raise ValueError("A category with this slug already exists.") from None
            return TaxonomyCategoryOut(**taxonomy_payload(row, parent.slug if parent else None))

    async def delete_category(self, slug: str) -> bool:
        await self.bootstrap()
        async with self.database.session_factory() as session:
            row = await session.scalar(select(NicheCategory).where(NicheCategory.slug == slug))
            if row is None:
                return False
            has_children = await session.scalar(
                select(NicheCategory.id).where(NicheCategory.parent_id == row.id).limit(1)
            )
            has_candidates = await session.scalar(
                select(TopicCandidate.id).where(TopicCandidate.category_slug == slug).limit(1)
            )
            if has_children or has_candidates:
                row.enabled = False
                row.updated_at = datetime.now(UTC)
            else:
                await session.delete(row)
            await session.commit()
            return True

    async def get_niche_configuration(self) -> NicheConfigurationOut:
        await self.bootstrap()
        async with self.database.session_factory() as session:
            config = await session.get(NicheConfiguration, "default")
            rows = list(
                (await session.scalars(select(NicheCategory).order_by(NicheCategory.name))).all()
            )
            parent_slugs = {row.id: row.slug for row in rows}
            categories = [
                TaxonomyCategoryOut(
                    **taxonomy_payload(
                        row,
                        parent_slugs.get(row.parent_id) if row.parent_id is not None else None,
                    )
                )
                for row in rows
            ]
            assert config is not None
            preset = preset_for_active(config.active_niche, config.niche_label)
            return NicheConfigurationOut(
                active_niche=config.active_niche,
                niche_label=config.niche_label,
                editing_style=preset.editing_style,
                target_audience=config.target_audience,
                target_regions=list(config.target_regions or []),
                discovery_windows_days=list(config.discovery_windows_days or [7, 14, 30, 90]),
                discovery_batch_size=config.discovery_batch_size,
                min_data_completeness=config.min_data_completeness,
                source_retention_days=config.source_retention_days,
                youtube_retention_days=config.youtube_retention_days,
                categories=categories,
                updated_at=_aware(config.updated_at) or datetime.now(UTC),
            )

    async def list_niche_presets(self) -> NichePresetList:
        await self.bootstrap()
        async with self.database.session_factory() as session:
            config = await session.get(NicheConfiguration, "default")
            active = config.active_niche if config else DEFAULT_PRESET_SLUG
        items = [
            NichePresetOut(
                slug=preset.slug,
                name=preset.name,
                emoji=preset.emoji,
                tagline=preset.tagline,
                audience=preset.audience,
                focus_areas=[name for name, _ in preset.subcategories][:6],
                editing_style=preset.editing_style,
                active=preset.slug == active,
            )
            for preset in PRESETS
        ]
        return NichePresetList(items=items, active_niche=active)

    async def switch_niche(self, payload: NicheSwitchRequest) -> NicheConfigurationOut:
        """Point the whole pipeline at another niche.

        Categories of other niches are disabled (not deleted), so switching back
        restores them. The narrator voice is untouched.
        """
        await self.bootstrap()
        preset = resolve_preset(payload.preset_slug, payload.custom_label)
        if preset is None:
            raise ValueError("Unknown niche preset.")
        async with self.database.session_factory() as session:
            config = await session.get(NicheConfiguration, "default")
            assert config is not None
            rows = list((await session.scalars(select(NicheCategory))).all())
            by_slug = {row.slug: row for row in rows}
            wanted = await _apply_preset_taxonomy(session, preset, by_slug)
            for row in rows:
                row.enabled = row.slug in wanted
            config.active_niche = preset.slug
            config.niche_label = preset.name
            config.target_audience = preset.audience
            config.updated_at = datetime.now(UTC)
            await session.commit()
        # Research the new niche straight away so its sections fill with its
        # own opportunities and proposals instead of staying empty.
        await self.refresh_discovery(triggered_by="niche_switch")
        return await self.get_niche_configuration()

    async def update_niche_configuration(
        self, payload: NicheConfigurationUpdate
    ) -> NicheConfigurationOut:
        await self.bootstrap()
        async with self.database.session_factory() as session:
            config = await session.get(NicheConfiguration, "default")
            assert config is not None
            for key, value in payload.model_dump().items():
                setattr(config, key, value)
            config.updated_at = datetime.now(UTC)
            await session.commit()
        return await self.get_niche_configuration()

    async def get_scoring_configuration(self) -> ScoringConfigurationOut:
        await self.bootstrap()
        async with self.database.session_factory() as session:
            config = await session.get(ScoringConfiguration, "default")
            assert config is not None
            return ScoringConfigurationOut(
                weights=dict(config.weights),
                min_data_completeness=config.min_data_completeness,
                version=config.version,
                methodology_version="phase2-v1",
                updated_at=_aware(config.updated_at) or datetime.now(UTC),
                default_weights=DEFAULT_WEIGHTS,
            )

    async def update_scoring_configuration(
        self, payload: ScoringConfigurationUpdate
    ) -> ScoringConfigurationOut:
        await self.bootstrap()
        async with self.database.session_factory() as session:
            config = await session.get(ScoringConfiguration, "default")
            assert config is not None
            config.weights = payload.weights
            config.min_data_completeness = payload.min_data_completeness
            config.version += 1
            config.updated_at = datetime.now(UTC)
            await session.commit()
        await self.rescore_existing_candidates()
        return await self.get_scoring_configuration()

    async def rescore_existing_candidates(self) -> None:
        from app.intelligence.scoring import DimensionAssessment, calculate_opportunity_score

        await self.bootstrap()
        async with self.database.session_factory() as session:
            config = await session.get(ScoringConfiguration, "default")
            if config is None:
                return
            candidates = list((await session.scalars(select(TopicCandidate))).all())
            for candidate in candidates:
                latest = await session.scalar(
                    select(OpportunityScore)
                    .where(OpportunityScore.candidate_id == candidate.id)
                    .order_by(OpportunityScore.created_at.desc())
                    .limit(1)
                )
                if latest is None:
                    continue
                parsed = {
                    key: DimensionAssessment(
                        value=value.get("value"),
                        basis=value.get("basis", "unknown"),
                        reason=value.get("reason", "No explanation was stored."),
                        evidence_ids=value.get("evidence_ids", []),
                        data_points=value.get("data_points", 0),
                    )
                    for key, value in latest.dimensions.items()
                    if isinstance(value, dict) and key in config.weights
                }
                source_types = set()
                source_count = int(
                    await session.scalar(
                        select(func.count())
                        .select_from(CandidateSource)
                        .where(CandidateSource.candidate_id == candidate.id)
                    )
                    or 0
                )
                if source_count:
                    types = await session.scalars(
                        select(SourceRegistry.source_type)
                        .join(CandidateSource, CandidateSource.source_id == SourceRegistry.id)
                        .where(CandidateSource.candidate_id == candidate.id)
                    )
                    source_types = set(types.all())
                result = calculate_opportunity_score(
                    parsed,
                    dict(config.weights),
                    min_data_completeness=config.min_data_completeness,
                    evidence_source_count=source_count,
                    distinct_source_types=len(source_types),
                    methodology_version="phase2-v1",
                )
                version = str(config.version)
                existing = await session.scalar(
                    select(OpportunityScore).where(
                        OpportunityScore.candidate_id == candidate.id,
                        OpportunityScore.scoring_version == version,
                    )
                )
                if existing is None:
                    session.add(
                        OpportunityScore(
                            candidate_id=candidate.id,
                            scoring_version=version,
                            dimensions=result.dimensions,
                            total_score=result.total_score,
                            data_completeness=result.data_completeness,
                            confidence=result.confidence,
                            ranking_eligible=result.ranking_eligible,
                            missing_data=list(result.missing_data),
                            methodology_version=result.methodology_version,
                        )
                    )
            await session.commit()

    async def create_manual_lead(self, payload: ManualLeadCreate) -> ManualLeadOut:
        await self.bootstrap()
        async with self.database.session_factory() as session:
            lead_niche = await active_niche_slug(session)
        source = await self._store_source(
            title=payload.title,
            url=str(payload.source_url) if payload.source_url else None,
            publisher=payload.publisher or "User-provided lead",
            author=None,
            publication_date=payload.publication_date,
            event_date=payload.event_date,
            source_type="manual_lead",
            platform="manual",
            provider="manual",
            excerpt=payload.excerpt,
            external_metadata={
                "category_slug": payload.category_slug,
                "subcategory": payload.subcategory,
                "angle": payload.angle,
                "niche_slug": lead_niche,
            },
            is_manual=True,
        )
        return ManualLeadOut(**source.model_dump())

    async def get_manual_leads(self, *, limit: int = 50, offset: int = 0) -> SourceList:
        await self.bootstrap()
        async with self.database.session_factory() as session:
            rows = list(
                (
                    await session.scalars(
                        select(SourceRegistry)
                        .where(SourceRegistry.is_manual.is_(True))
                        .order_by(SourceRegistry.retrieved_at.desc())
                        .limit(limit)
                        .offset(offset)
                    )
                ).all()
            )
            total = int(
                await session.scalar(
                    select(func.count())
                    .select_from(SourceRegistry)
                    .where(SourceRegistry.is_manual.is_(True))
                )
                or 0
            )
        return SourceList(items=[_source_out(row) for row in rows], count=total)

    async def _store_source(
        self,
        *,
        title: str,
        url: str | None,
        publisher: str,
        author: str | None,
        publication_date: datetime | None,
        event_date: datetime | None,
        source_type: str,
        platform: str,
        provider: str,
        excerpt: str,
        external_metadata: dict[str, Any] | None = None,
        content_identifier: str | None = None,
        is_manual: bool = False,
    ) -> SourceOut:
        now = datetime.now(UTC)
        url_hash = None
        canonical_url = None
        if url:
            canonical_url, url_hash = _canonical_url(url)
        async with self.database.session_factory() as session:
            row = None
            if url_hash:
                row = await session.scalar(
                    select(SourceRegistry).where(SourceRegistry.url_hash == url_hash)
                )
            if row is None:
                row = SourceRegistry(
                    url_hash=url_hash,
                    title=title.strip()[:1000] or "Untitled source",
                    original_url=canonical_url,
                    publisher=(publisher or "Unknown")[:300],
                    author=author[:300] if author else None,
                    publication_date=_aware(publication_date),
                    event_date=_aware(event_date),
                    retrieved_at=now,
                    source_type=source_type[:48],
                    platform=platform[:80],
                    provider=provider[:100],
                    excerpt=excerpt[:500] or None,
                    content_identifier=content_identifier[:300] if content_identifier else None,
                    reliability_assessment="unassessed",
                    availability_status="available",
                    is_manual=is_manual,
                    external_metadata=self._safe_metadata(external_metadata or {}),
                    retention_expires_at=now + timedelta(days=self.settings.source_retention_days),
                )
                session.add(row)
            else:
                row.retrieved_at = now
                row.availability_status = "available"
                row.retention_expires_at = now + timedelta(days=self.settings.source_retention_days)
                if excerpt:
                    row.excerpt = excerpt[:500]
                if publication_date and row.publication_date is None:
                    row.publication_date = _aware(publication_date)
                if event_date and row.event_date is None:
                    row.event_date = _aware(event_date)
                if external_metadata:
                    row.external_metadata = self._safe_metadata(external_metadata)
            await session.commit()
            await session.refresh(row)
            return _source_out(row)

    @staticmethod
    def _safe_metadata(value: dict[str, Any]) -> dict[str, Any]:
        allowed: dict[str, Any] = {}
        for key, item in value.items():
            if key.casefold() in {
                "api_key",
                "token",
                "secret",
                "authorization",
                "raw_content",
                "content",
                "description",
            }:
                continue
            if isinstance(item, (str, int, float, bool)) or item is None:
                allowed[key[:80]] = item if not isinstance(item, str) else item[:500]
        return allowed

    async def record_usage(
        self,
        *,
        provider: str,
        operation: str,
        outcome: str,
        quota_units: int | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        usage_metadata: dict[str, Any] | None = None,
    ) -> None:
        try:
            async with self.database.session_factory() as session:
                session.add(
                    ApiUsageEvent(
                        provider=provider[:100],
                        operation=operation[:160],
                        outcome=outcome[:32],
                        request_count=1,
                        quota_units=quota_units,
                        input_tokens=input_tokens,
                        output_tokens=output_tokens,
                        usage_metadata=self._safe_metadata(usage_metadata or {}),
                        occurred_at=datetime.now(UTC),
                    )
                )
                await session.commit()
        except Exception as exc:
            logger.warning(
                "intelligence_usage_persistence_failed",
                extra={"exception_type": type(exc).__name__, "provider": provider},
            )

    async def youtube_quota_allowed(self, operation: str, quota_units: int) -> bool:
        if self.settings.youtube_daily_quota_limit is None:
            return True
        since = datetime.combine(datetime.now(UTC).date(), time.min, tzinfo=UTC)
        async with self.database.session_factory() as session:
            used = int(
                await session.scalar(
                    select(func.coalesce(func.sum(ApiUsageEvent.quota_units), 0)).where(
                        ApiUsageEvent.provider == "youtube_data_api_v3",
                        ApiUsageEvent.occurred_at >= since,
                    )
                )
                or 0
            )
        return used + quota_units <= self.settings.youtube_daily_quota_limit

    async def connector_status(self) -> ConnectorStatusResponse:
        await self.bootstrap()
        redis_available = (
            await redis_is_ready(self.redis_client, self.settings.redis_connect_timeout_seconds)
            if self.redis_client is not None
            else False
        )
        items = [
            ConnectorStatusItem(
                name=str(item["name"]),
                platform=str(item["platform"]),
                status=str(item["status"]),
                configured=bool(item["configured"]),
                available_data=list(item.get("available_data", [])),
                details=dict(item.get("details", {})),
            )
            for item in self.connectors.status()
        ]
        usage = await self.get_usage_summary()
        return ConnectorStatusResponse(
            items=items,
            cache={**self.connectors.cache.snapshot(), "redis_ready": redis_available},
            usage=usage,
            checked_at=datetime.now(UTC),
        )

    async def get_usage_summary(self, *, days: int = 30) -> dict[str, Any]:
        since = datetime.now(UTC) - timedelta(days=days)
        async with self.database.session_factory() as session:
            rows = list(
                (
                    await session.execute(
                        select(
                            ApiUsageEvent.provider,
                            func.count(ApiUsageEvent.id),
                            func.coalesce(func.sum(ApiUsageEvent.request_count), 0),
                            func.coalesce(func.sum(ApiUsageEvent.quota_units), 0),
                            func.coalesce(func.sum(ApiUsageEvent.input_tokens), 0),
                            func.coalesce(func.sum(ApiUsageEvent.output_tokens), 0),
                        )
                        .where(ApiUsageEvent.occurred_at >= since)
                        .group_by(ApiUsageEvent.provider)
                    )
                ).all()
            )
        per_provider = {
            provider: {
                "events": int(events),
                "requests": int(requests),
                "quota_units_observed_or_configured": int(units) if units is not None else None,
                "input_tokens_observed": int(input_tokens),
                "output_tokens_observed": int(output_tokens),
                "cost": "unknown unless provider pricing is configured",
            }
            for provider, events, requests, units, input_tokens, output_tokens in rows
        }
        return {
            "window_days": days,
            "providers": per_provider,
            "cost_status": "unknown_without_pricing_configuration",
        }

    async def get_schedules(self) -> list[ScheduleOut]:
        await self.bootstrap()
        async with self.database.session_factory() as session:
            rows = list(
                (
                    await session.scalars(
                        select(IntelligenceSchedule).order_by(IntelligenceSchedule.schedule_type)
                    )
                ).all()
            )
        return [self._schedule_out(row) for row in rows]

    async def update_schedule(self, schedule_type: str, payload: ScheduleUpdate) -> ScheduleOut:
        await self.bootstrap()
        if schedule_type not in {"discovery", "competitor_refresh"}:
            raise ValueError("Unsupported schedule type.")
        async with self.database.session_factory() as session:
            row = await session.scalar(
                select(IntelligenceSchedule).where(
                    IntelligenceSchedule.schedule_type == schedule_type
                )
            )
            if row is None:
                row = IntelligenceSchedule(schedule_type=schedule_type, interval_seconds=86400)
                session.add(row)
                await session.flush()
            if payload.interval_seconds < row.min_interval_seconds:
                raise ValueError(
                    f"This schedule requires at least {row.min_interval_seconds} "
                    "seconds between runs."
                )
            row.enabled = payload.enabled
            row.paused = payload.paused
            row.interval_seconds = payload.interval_seconds
            row.config = self._safe_metadata(payload.config)
            row.next_run_at = (
                datetime.now(UTC) + timedelta(seconds=payload.interval_seconds)
                if payload.enabled and not payload.paused
                else None
            )
            row.updated_at = datetime.now(UTC)
            await session.commit()
            await session.refresh(row)
            return self._schedule_out(row)

    @staticmethod
    def _schedule_out(row: IntelligenceSchedule) -> ScheduleOut:
        return ScheduleOut(
            id=row.id,
            schedule_type=row.schedule_type,
            enabled=row.enabled,
            paused=row.paused,
            interval_seconds=row.interval_seconds,
            min_interval_seconds=row.min_interval_seconds,
            next_run_at=_aware(row.next_run_at),
            last_run_at=_aware(row.last_run_at),
            last_run_id=row.last_run_id,
            config=dict(row.config or {}),
            updated_at=_aware(row.updated_at) or datetime.now(UTC),
        )

    async def _configuration_snapshot(self, session: Any) -> dict[str, Any]:
        niche = await session.get(NicheConfiguration, "default")
        scoring = await session.get(ScoringConfiguration, "default")
        categories = list(
            (await session.scalars(select(NicheCategory).order_by(NicheCategory.slug))).all()
        )
        parent_slugs = {row.id: row.slug for row in categories}
        return {
            "niche": {
                "active_niche": niche.active_niche if niche else DEFAULT_PRESET_SLUG,
                "niche_label": niche.niche_label if niche else "History & Documentaries",
                "target_audience": niche.target_audience
                if niche
                else "Curious documentary viewers",
                "target_regions": list(niche.target_regions or []) if niche else [],
                "discovery_windows_days": list(niche.discovery_windows_days or [7, 14, 30, 90])
                if niche
                else [7, 14, 30, 90],
                "discovery_batch_size": niche.discovery_batch_size if niche else 8,
                "min_data_completeness": niche.min_data_completeness if niche else 0.4,
            },
            "scoring": {
                "weights": dict(scoring.weights) if scoring else DEFAULT_WEIGHTS.copy(),
                "min_data_completeness": scoring.min_data_completeness if scoring else 0.4,
                "version": scoring.version if scoring else 1,
                "methodology_version": "phase2-v1",
            },
            "taxonomy": [
                {
                    "slug": row.slug,
                    "name": row.name,
                    "category_type": row.category_type,
                    "parent_slug": parent_slugs.get(row.parent_id) if row.parent_id else None,
                    "description": row.description,
                    "keywords": list(row.keywords or []),
                    "evergreen_potential": row.evergreen_potential,
                    "emerging": row.emerging,
                    "enabled": row.enabled,
                }
                for row in categories
            ],
            "connector_configuration": {
                "web_search_provider": self.settings.web_search_provider,
                "youtube_configured": self.connectors.youtube.configured,
                "search_configured": bool(
                    self.connectors.search and self.connectors.search.configured
                ),
            },
            "captured_at": datetime.now(UTC).isoformat(),
        }

    async def enqueue_discovery(
        self,
        request_data: dict[str, Any],
        *,
        idempotency_key: str | None = None,
        triggered_by: str = "manual",
        scheduled_key: str | None = None,
    ) -> DiscoveryRunOut:
        await self.bootstrap()
        hashed_key = (
            hashlib.sha256(idempotency_key.strip().encode("utf-8")).hexdigest()
            if idempotency_key
            else None
        )
        async with self.database.session_factory() as session:
            if hashed_key:
                existing = await session.scalar(
                    select(DiscoveryRun).where(DiscoveryRun.idempotency_key == hashed_key)
                )
                if existing is not None:
                    return _run_out(existing)
            if scheduled_key:
                existing = await session.scalar(
                    select(DiscoveryRun).where(DiscoveryRun.scheduled_key == scheduled_key)
                )
                if existing is not None:
                    return _run_out(existing)
            config_snapshot = await self._configuration_snapshot(session)
            run = DiscoveryRun(
                status="queued",
                niche_slug=str(config_snapshot["niche"]["active_niche"]),
                triggered_by=triggered_by,
                request_data=self._safe_request_data(request_data),
                config_snapshot=config_snapshot,
                stage_status={},
                state_json={},
                max_attempts=self.settings.intelligence_max_attempts,
                idempotency_key=hashed_key,
                scheduled_key=scheduled_key,
            )
            session.add(run)
            await session.flush()
            session.add(
                IntelligenceJob(
                    job_type="discovery",
                    status="queued",
                    run_id=run.id,
                    payload={"run_id": str(run.id)},
                    max_attempts=self.settings.intelligence_max_attempts,
                    idempotency_key=f"discovery:{run.id}",
                    available_at=datetime.now(UTC),
                )
            )
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                if hashed_key:
                    async with self.database.session_factory() as retry_session:
                        existing = await retry_session.scalar(
                            select(DiscoveryRun).where(DiscoveryRun.idempotency_key == hashed_key)
                        )
                        if existing:
                            return _run_out(existing)
                raise
            await session.refresh(run)
            return _run_out(run)

    async def refresh_discovery(
        self,
        *,
        triggered_by: str = "refresh",
        force: bool = True,
        min_interval_seconds: int = 21600,
    ) -> DiscoveryRunOut:
        """Start a fresh discovery run for the active niche.

        Reuses a run that is already queued or running for the same niche, so
        repeated refreshes never stack duplicate work. Without ``force`` (page
        loads), a run that started within ``min_interval_seconds`` is returned
        instead of starting another, which keeps search and model costs bounded.
        """
        await self.bootstrap()
        async with self.database.session_factory() as session:
            slug = await active_niche_slug(session)
            active = await session.scalar(
                select(DiscoveryRun)
                .where(
                    DiscoveryRun.niche_slug == slug,
                    DiscoveryRun.status.in_(("queued", "running")),
                )
                .order_by(DiscoveryRun.created_at.desc())
                .limit(1)
            )
            if active is not None:
                return _run_out(active)
            if not force:
                latest = await session.scalar(
                    select(DiscoveryRun)
                    .where(DiscoveryRun.niche_slug == slug)
                    .order_by(DiscoveryRun.created_at.desc())
                    .limit(1)
                )
                created = _aware(latest.created_at) if latest is not None else None
                if (
                    created is not None
                    and (datetime.now(UTC) - created).total_seconds() < min_interval_seconds
                ):
                    return _run_out(latest)
        return await self.enqueue_discovery(
            {
                "include_youtube_signals": True,
                "include_competitor_analysis": True,
                "include_proposals": True,
            },
            triggered_by=triggered_by,
        )

    @staticmethod
    def _safe_request_data(value: dict[str, Any]) -> dict[str, Any]:
        sanitized: dict[str, Any] = {}
        for key in (
            "manual_topics",
            "explicit_queries",
            "include_youtube_signals",
            "include_competitor_analysis",
            "include_proposals",
            "max_results_per_query",
        ):
            if key in value:
                sanitized[key] = value[key]
        return sanitized

    async def list_runs(self, *, limit: int = 20, offset: int = 0) -> DiscoveryRunList:
        await self.bootstrap()
        async with self.database.session_factory() as session:
            active = await active_niche_slug(session)
            total = int(
                await session.scalar(
                    select(func.count())
                    .select_from(DiscoveryRun)
                    .where(DiscoveryRun.niche_slug == active)
                )
                or 0
            )
            rows = list(
                (
                    await session.scalars(
                        select(DiscoveryRun)
                        .where(DiscoveryRun.niche_slug == active)
                        .order_by(DiscoveryRun.created_at.desc())
                        .limit(limit)
                        .offset(offset)
                    )
                ).all()
            )
        return DiscoveryRunList(
            items=[_run_out(row) for row in rows], count=total, limit=limit, offset=offset
        )

    async def get_run(
        self, run_id: uuid.UUID
    ) -> tuple[DiscoveryRunOut | None, dict[str, Any] | None]:
        async with self.database.session_factory() as session:
            row = await session.get(DiscoveryRun, run_id)
            if row is None:
                return None, None
            return _run_out(row), dict(row.state_json or {})

    async def cancel_run(self, run_id: uuid.UUID) -> bool:
        now = datetime.now(UTC)
        async with self.database.session_factory() as session:
            run = await session.get(DiscoveryRun, run_id)
            if run is None or run.status not in {"queued", "retrying", "running"}:
                return False
            if run.status == "running":
                run.status = "cancelling"
                run.current_node = "cancelling"
            else:
                run.status = "cancelled"
                run.completed_at = now
                run.lease_until = None
            jobs = list(
                (
                    await session.scalars(
                        select(IntelligenceJob).where(
                            IntelligenceJob.run_id == run_id,
                            IntelligenceJob.status == "queued",
                        )
                    )
                ).all()
            )
            for job in jobs:
                job.status = "cancelled"
                job.completed_at = now
            await session.commit()
            return True

    async def schedule_due_jobs(self) -> int:
        if not self.settings.intelligence_schedule_enabled:
            return 0
        await self.bootstrap()
        now = datetime.now(UTC)
        queued = 0
        async with self.database.session_factory() as session:
            config_snapshot = await self._configuration_snapshot(session)
            schedules = list(
                (
                    await session.scalars(
                        select(IntelligenceSchedule).where(
                            IntelligenceSchedule.enabled.is_(True),
                            IntelligenceSchedule.paused.is_(False),
                            IntelligenceSchedule.next_run_at.is_not(None),
                            IntelligenceSchedule.next_run_at <= now,
                        )
                    )
                ).all()
            )
            for schedule in schedules:
                due_at = _aware(schedule.next_run_at) or now
                claimed_schedule = await session.execute(
                    update(IntelligenceSchedule)
                    .where(
                        IntelligenceSchedule.id == schedule.id,
                        IntelligenceSchedule.next_run_at == schedule.next_run_at,
                        IntelligenceSchedule.next_run_at <= now,
                        IntelligenceSchedule.enabled.is_(True),
                        IntelligenceSchedule.paused.is_(False),
                    )
                    .values(
                        next_run_at=due_at + timedelta(seconds=schedule.interval_seconds),
                        last_run_at=now,
                        updated_at=now,
                    )
                    .returning(IntelligenceSchedule.id)
                )
                if claimed_schedule.scalar_one_or_none() is None:
                    continue
                if schedule.schedule_type == "discovery":
                    key = f"schedule:{schedule.id}:{due_at.isoformat()}"
                    run = DiscoveryRun(
                        status="queued",
                        niche_slug=str(config_snapshot["niche"]["active_niche"]),
                        triggered_by="schedule",
                        request_data=self._safe_request_data(schedule.config or {}),
                        config_snapshot=config_snapshot,
                        max_attempts=self.settings.intelligence_max_attempts,
                        scheduled_key=key,
                    )
                    session.add(run)
                    await session.flush()
                    schedule.last_run_id = run.id
                    session.add(
                        IntelligenceJob(
                            job_type="discovery",
                            status="queued",
                            run_id=run.id,
                            payload={"run_id": str(run.id)},
                            max_attempts=self.settings.intelligence_max_attempts,
                            idempotency_key=key,
                            available_at=now,
                        )
                    )
                    queued += 1
                elif schedule.schedule_type == "competitor_refresh":
                    channel_ids = list(
                        (
                            await session.scalars(
                                select(CompetitorChannel.id).where(
                                    CompetitorChannel.enabled.is_(True),
                                    CompetitorChannel.platform == "youtube",
                                    CompetitorChannel.niche_slug
                                    == str(config_snapshot["niche"]["active_niche"]),
                                )
                            )
                        ).all()
                    )
                    for channel_id in channel_ids[:200]:
                        key = f"schedule:{schedule.id}:{due_at.isoformat()}:{channel_id}"
                        session.add(
                            IntelligenceJob(
                                job_type="competitor_refresh",
                                status="queued",
                                payload={"competitor_id": str(channel_id)},
                                max_attempts=self.settings.intelligence_max_attempts,
                                idempotency_key=key,
                                available_at=now,
                            )
                        )
                        queued += 1
            await session.commit()
        return queued

    async def list_sources_for_candidate(self, candidate_id: uuid.UUID) -> list[SourceOut]:
        async with self.database.session_factory() as session:
            rows = list(
                (
                    await session.scalars(
                        select(SourceRegistry)
                        .join(CandidateSource, CandidateSource.source_id == SourceRegistry.id)
                        .where(CandidateSource.candidate_id == candidate_id)
                        .order_by(SourceRegistry.publication_date.desc().nullslast())
                    )
                ).all()
            )
        return [_source_out(row) for row in rows]

    async def list_sources_for_opportunity(self, candidate_id: uuid.UUID) -> SourceList:
        sources = await self.list_sources_for_candidate(candidate_id)
        return SourceList(items=sources, count=len(sources))

    async def get_source(self, source_id: uuid.UUID) -> SourceOut | None:
        async with self.database.session_factory() as session:
            row = await session.get(SourceRegistry, source_id)
        return _source_out(row) if row else None

    async def sweep_retention(self) -> dict[str, int]:
        now = datetime.now(UTC)
        async with self.database.session_factory() as session:
            sources = list(
                (
                    await session.scalars(
                        select(SourceRegistry).where(
                            SourceRegistry.retention_expires_at.is_not(None),
                            SourceRegistry.retention_expires_at <= now,
                            SourceRegistry.availability_status != "expired",
                        )
                    )
                ).all()
            )
            for row in sources:
                row.excerpt = None
                row.external_metadata = {}
                row.availability_status = "expired"
            videos = list(
                (
                    await session.scalars(
                        select(CompetitorVideo).where(CompetitorVideo.expires_at <= now)
                    )
                ).all()
            )
            for video in videos:
                await session.delete(video)
            await session.commit()
        return {
            "source_excerpts_expired": len(sources),
            "platform_video_snapshots_deleted": len(videos),
        }

    async def list_sources(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        manual_only: bool = False,
        candidate_id: uuid.UUID | None = None,
        run_id: uuid.UUID | None = None,
    ) -> SourceList:
        await self.bootstrap()
        statement = select(SourceRegistry)
        count_statement = select(func.count()).select_from(SourceRegistry)
        if candidate_id is not None:
            statement = statement.join(
                CandidateSource, CandidateSource.source_id == SourceRegistry.id
            ).where(CandidateSource.candidate_id == candidate_id)
            count_statement = count_statement.join(
                CandidateSource, CandidateSource.source_id == SourceRegistry.id
            ).where(CandidateSource.candidate_id == candidate_id)
        if run_id is not None:
            statement = statement.join(RunSource, RunSource.source_id == SourceRegistry.id).where(
                RunSource.run_id == run_id
            )
            count_statement = count_statement.join(
                RunSource, RunSource.source_id == SourceRegistry.id
            ).where(RunSource.run_id == run_id)
        if manual_only:
            statement = statement.where(SourceRegistry.is_manual.is_(True))
            count_statement = count_statement.where(SourceRegistry.is_manual.is_(True))
        async with self.database.session_factory() as session:
            total = int(await session.scalar(count_statement) or 0)
            rows = list(
                (
                    await session.scalars(
                        statement.order_by(SourceRegistry.retrieved_at.desc())
                        .limit(limit)
                        .offset(offset)
                    )
                ).all()
            )
        return SourceList(items=[_source_out(row) for row in rows], count=total)

    async def _own_topics(self, session: Any) -> Any:
        """Ids of the opportunities that came from what the user typed into a discovery.

        A queued run also looks around the niche, so the run alone says nothing about
        whose idea a topic was. A topic is the user's when one of its sources was found
        by the lead or the search they entered.
        """
        runs = (
            await session.execute(
                select(DiscoveryRun.id, DiscoveryRun.request_data)
                .where(DiscoveryRun.triggered_by.in_(QUEUED_TRIGGERS))
                .order_by(DiscoveryRun.created_at.desc())
                .limit(300)
            )
        ).all()
        asked: set[str] = set()
        for _, data in runs:
            data = data or {}
            for topic in data.get("manual_topics") or []:
                if isinstance(topic, dict) and str(topic.get("title") or "").strip():
                    asked.add(" ".join(str(topic["title"]).split()).casefold()[:240])
            for query in data.get("explicit_queries") or []:
                if str(query).strip():
                    asked.add(" ".join(str(query).split()).casefold()[:240])
        run_ids = [run_id for run_id, _ in runs]
        theirs = ResearchQuery.provider == "manual"
        if asked:
            theirs = theirs | func.lower(ResearchQuery.query).in_(asked)
        return (
            select(CandidateSource.candidate_id)
            .join(DiscoverySignal, DiscoverySignal.source_id == CandidateSource.source_id)
            .join(ResearchQuery, ResearchQuery.id == DiscoverySignal.query_id)
            .where(ResearchQuery.run_id.in_(run_ids), theirs)
        )

    async def list_opportunities(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        run_id: uuid.UUID | None = None,
        category_slug: str | None = None,
        ranking_eligible_only: bool = False,
        origin: str | None = None,
    ) -> OpportunityList:
        await self.bootstrap()
        filters = []
        async with self.database.session_factory() as session:
            active = await active_niche_slug(session)
        filters.append(TopicCandidate.run_id.in_(_niche_run_ids(active)))
        async with self.database.session_factory() as session:
            own = await self._own_topics(session)
        if origin == "queued":
            # Only the topics the user typed in themselves, never what else a run turned up.
            filters.append(TopicCandidate.id.in_(own))
        elif origin == "discovered":
            # The radar proper: what the system found. The user's own topics live apart.
            filters.append(TopicCandidate.id.not_in(own))
        if run_id is not None:
            filters.append(TopicCandidate.run_id == run_id)
        if category_slug:
            filters.append(
                (TopicCandidate.category_slug == category_slug)
                | (TopicCandidate.subcategory == category_slug)
            )
        latest_scores = (
            select(
                OpportunityScore.candidate_id.label("candidate_id"),
                func.max(OpportunityScore.created_at).label("created_at"),
            )
            .group_by(OpportunityScore.candidate_id)
            .subquery()
        )
        async with self.database.session_factory() as session:
            count_statement = select(func.count()).select_from(TopicCandidate)
            if filters:
                count_statement = count_statement.where(*filters)
            if ranking_eligible_only:
                count_statement = count_statement.where(
                    TopicCandidate.id.in_(
                        select(OpportunityScore.candidate_id).where(
                            OpportunityScore.ranking_eligible.is_(True)
                        )
                    )
                )
            total = int(await session.scalar(count_statement) or 0)
            statement = (
                select(TopicCandidate, OpportunityScore)
                .outerjoin(
                    latest_scores,
                    latest_scores.c.candidate_id == TopicCandidate.id,
                )
                .outerjoin(
                    OpportunityScore,
                    and_(
                        OpportunityScore.candidate_id == TopicCandidate.id,
                        OpportunityScore.created_at == latest_scores.c.created_at,
                    ),
                )
            )
            if filters:
                statement = statement.where(*filters)
            if ranking_eligible_only:
                statement = statement.where(OpportunityScore.ranking_eligible.is_(True))
            rows = list(
                (
                    await session.execute(
                        statement.order_by(
                            *(
                                [TopicCandidate.discovered_at.desc()]
                                if origin == "queued"
                                else [
                                    OpportunityScore.ranking_eligible.desc().nullslast(),
                                    OpportunityScore.total_score.desc().nullslast(),
                                    TopicCandidate.discovered_at.desc(),
                                ]
                            )
                        )
                        .limit(limit)
                        .offset(offset)
                    )
                ).all()
            )
            candidate_ids = [candidate.id for candidate, _ in rows]
            queued_ids = (
                set(
                    (
                        await session.scalars(
                            select(TopicCandidate.id).where(
                                TopicCandidate.id.in_(candidate_ids), TopicCandidate.id.in_(own)
                            )
                        )
                    ).all()
                )
                if candidate_ids
                else set()
            )
            proposals: dict[uuid.UUID, DocumentaryProposal] = {}
            if candidate_ids:
                for proposal in (
                    await session.scalars(
                        select(DocumentaryProposal)
                        .where(DocumentaryProposal.candidate_id.in_(candidate_ids))
                        .order_by(DocumentaryProposal.updated_at)
                    )
                ).all():
                    proposals[proposal.candidate_id] = proposal
        return OpportunityList(
            items=[
                _opportunity_out(
                    candidate,
                    score,
                    origin="queued" if candidate.id in queued_ids else "auto",
                    proposal=proposals.get(candidate.id),
                )
                for candidate, score in rows
            ],
            count=total,
            limit=limit,
            offset=offset,
        )

    async def get_opportunity(self, candidate_id: uuid.UUID) -> OpportunityDetail | None:
        await self.bootstrap()
        async with self.database.session_factory() as session:
            candidate = await session.get(TopicCandidate, candidate_id)
            if candidate is None:
                return None
            score = await session.scalar(
                select(OpportunityScore)
                .where(OpportunityScore.candidate_id == candidate_id)
                .order_by(OpportunityScore.created_at.desc())
                .limit(1)
            )
            cluster = await session.get(TopicCluster, candidate.cluster_id)
            run = await session.get(DiscoveryRun, candidate.run_id)
            sources = list(
                (
                    await session.scalars(
                        select(SourceRegistry)
                        .join(CandidateSource, CandidateSource.source_id == SourceRegistry.id)
                        .where(CandidateSource.candidate_id == candidate_id)
                        .order_by(SourceRegistry.publication_date.desc().nullslast())
                    )
                ).all()
            )
            duplicate_count = int(
                await session.scalar(
                    select(func.count())
                    .select_from(TopicCandidate)
                    .where(TopicCandidate.cluster_id == candidate.cluster_id)
                )
                or 0
            )
            duplicate_cluster = {
                "id": str(cluster.id) if cluster else str(candidate.cluster_id),
                "label": cluster.label if cluster else candidate.working_title,
                "related_subjects": list(cluster.related_subjects or []) if cluster else [],
                "candidate_count": duplicate_count,
            }
            return OpportunityDetail(
                **_opportunity_out(candidate, score).model_dump(),
                sources=[_source_out(row) for row in sources],
                duplicate_cluster=duplicate_cluster,
                run_status=run.status if run else "unknown",
            )

    async def list_trends(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        category_slug: str | None = None,
    ) -> TrendList:
        opportunities = await self.list_opportunities(
            limit=min(max(limit + offset, 1), 500),
            offset=0,
            category_slug=category_slug,
        )
        trend_items = [
            item
            for item in opportunities.items
            if item.trend_types or item.momentum_status != "insufficient_history"
        ]
        selected = trend_items[offset : offset + limit]
        items = [
            TrendOut(
                topic=item,
                sources=(await self.list_sources_for_candidate(item.id)),
            )
            for item in selected
        ]
        return TrendList(items=items, count=len(trend_items), limit=limit, offset=offset)

    async def social_trending(self, *, query: str | None = None) -> SocialTrendList:
        """What the active niche is talking about on social platforms right now."""
        from app.intelligence.social_signals import keyword_query

        await self.bootstrap()
        async with self.database.session_factory() as session:
            config = await session.get(NicheConfiguration, "default")
            slug = await active_niche_slug(session)
        label = (config.niche_label if config else None) or "General"
        search = " ".join((query or "").split())[:120] or keyword_query(label, limit=3) or label
        posts = await self.social.trending(search, per_platform=6)
        counts: dict[str, int] = {}
        for post in posts:
            counts[post.platform] = counts.get(post.platform, 0) + 1
        return SocialTrendList(
            niche_slug=slug,
            niche_label=label,
            query=search,
            platforms=[
                SocialPlatformStatus(**item, posts=counts.get(str(item["platform"]), 0))
                for item in self.social.platforms()
            ],
            items=[SocialTrendPost(**post.as_dict()) for post in posts],
            fetched_at=datetime.now(UTC),
        )

    async def _proposal_out(
        self,
        proposal: DocumentaryProposal,
        session: Any,
    ) -> ProposalOut:
        sources = list(
            (
                await session.scalars(
                    select(SourceRegistry)
                    .join(ProposalSource, ProposalSource.source_id == SourceRegistry.id)
                    .where(ProposalSource.proposal_id == proposal.id)
                    .order_by(SourceRegistry.publication_date.desc().nullslast())
                )
            ).all()
        )
        return ProposalOut(
            id=proposal.id,
            candidate_id=proposal.candidate_id,
            run_id=proposal.run_id,
            working_title=proposal.working_title,
            status=proposal.status,
            content=dict(proposal.content or {}),
            generation_method=proposal.generation_method,
            opportunity_score=proposal.opportunity_score,
            confidence=proposal.confidence,
            notes=proposal.notes,
            sources=[_source_out(source) for source in sources],
            created_at=_aware(proposal.created_at) or datetime.now(UTC),
            updated_at=_aware(proposal.updated_at) or datetime.now(UTC),
        )

    async def list_proposals(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        status: str | None = None,
        candidate_id: uuid.UUID | None = None,
    ) -> ProposalList:
        await self.bootstrap()
        async with self.database.session_factory() as session:
            active = await active_niche_slug(session)
        niche_filter = DocumentaryProposal.run_id.in_(_niche_run_ids(active))
        statement = select(DocumentaryProposal).where(niche_filter)
        count_statement = select(func.count()).select_from(DocumentaryProposal).where(niche_filter)
        if status:
            statement = statement.where(DocumentaryProposal.status == status)
            count_statement = count_statement.where(DocumentaryProposal.status == status)
        if candidate_id:
            statement = statement.where(DocumentaryProposal.candidate_id == candidate_id)
            count_statement = count_statement.where(
                DocumentaryProposal.candidate_id == candidate_id
            )
        async with self.database.session_factory() as session:
            total = int(await session.scalar(count_statement) or 0)
            proposals = list(
                (
                    await session.scalars(
                        statement.order_by(DocumentaryProposal.updated_at.desc())
                        .limit(limit)
                        .offset(offset)
                    )
                ).all()
            )
            items = [await self._proposal_out(proposal, session) for proposal in proposals]
        return ProposalList(items=items, count=total, limit=limit, offset=offset)

    async def get_proposal(self, proposal_id: uuid.UUID) -> ProposalOut | None:
        await self.bootstrap()
        async with self.database.session_factory() as session:
            proposal = await session.get(DocumentaryProposal, proposal_id)
            return await self._proposal_out(proposal, session) if proposal else None

    async def update_proposal(
        self,
        proposal_id: uuid.UUID,
        payload: ProposalUpdate,
    ) -> ProposalOut | None:
        await self.bootstrap()
        async with self.database.session_factory() as session:
            proposal = await session.get(DocumentaryProposal, proposal_id)
            if proposal is None:
                return None
            if "status" in payload.model_fields_set and payload.status is not None:
                proposal.status = payload.status
            if "notes" in payload.model_fields_set:
                proposal.notes = payload.notes
            if payload.revised_angle:
                content = dict(proposal.content or {})
                content["recommended_angle"] = payload.revised_angle
                proposal.content = content
            proposal.updated_at = datetime.now(UTC)
            await session.commit()
            await session.refresh(proposal)
            return await self._proposal_out(proposal, session)

    async def decide_opportunity(
        self, candidate_id: uuid.UUID, decision: str
    ) -> ProposalOut | None:
        """Approve or reject an opportunity straight from the radar.

        The research plan (the "proposal") is written behind the scenes when it does not
        exist yet, so there is no separate review screen between the radar and research.
        """
        await self.bootstrap()
        status = "approved" if decision == "approved" else "rejected"

        async def latest(session: Any) -> DocumentaryProposal | None:
            return await session.scalar(
                select(DocumentaryProposal)
                .where(DocumentaryProposal.candidate_id == candidate_id)
                .order_by(DocumentaryProposal.updated_at.desc())
                .limit(1)
            )

        async with self.database.session_factory() as session:
            candidate = await session.get(TopicCandidate, candidate_id)
            if candidate is None:
                return None
            proposal = await latest(session)
        if proposal is None and status == "approved":
            await self.generate_proposals(
                candidate_id=candidate_id, limit=1, require_eligible=False
            )
        async with self.database.session_factory() as session:
            proposal = await latest(session)
            if proposal is None:
                proposal = DocumentaryProposal(
                    run_id=candidate.run_id,
                    candidate_id=candidate.id,
                    working_title=candidate.working_title,
                    status=status,
                    content={
                        "working_title": candidate.working_title,
                        "central_question": candidate.story_angle or candidate.working_title,
                        "recommended_angle": candidate.story_angle or "",
                        "category": candidate.category_slug,
                    },
                    generation_method="template",
                    confidence="low",
                )
                session.add(proposal)
            proposal.status = status
            proposal.updated_at = datetime.now(UTC)
            await session.commit()
            await session.refresh(proposal)
            return await self._proposal_out(proposal, session)

    async def generate_proposals(
        self,
        *,
        candidate_id: uuid.UUID | None = None,
        limit: int = 5,
        require_eligible: bool = True,
    ) -> ProposalList:
        await self.bootstrap()
        from types import SimpleNamespace

        from app.intelligence.agents import ContentStrategistAgent
        from app.intelligence.types import AgentEvidence

        async with self.database.session_factory() as session:
            scoring = await session.get(ScoringConfiguration, "default")
            version = str(scoring.version if scoring else 1)
            active = await active_niche_slug(session)
            statement = select(TopicCandidate).where(
                TopicCandidate.run_id.in_(_niche_run_ids(active))
            )
            if candidate_id is not None:
                statement = statement.where(TopicCandidate.id == candidate_id)
            candidates = list(
                (
                    await session.scalars(
                        statement.order_by(TopicCandidate.discovered_at.desc()).limit(500)
                    )
                ).all()
            )
            pairs: list[tuple[TopicCandidate, OpportunityScore]] = []
            for candidate in candidates:
                score = await session.scalar(
                    select(OpportunityScore).where(
                        OpportunityScore.candidate_id == candidate.id,
                        OpportunityScore.scoring_version == version,
                        OpportunityScore.ranking_eligible.is_(True),
                    )
                )
                if score is None and not require_eligible:
                    # The user picked this opportunity by hand: use whatever score it has.
                    score = await session.scalar(
                        select(OpportunityScore)
                        .where(OpportunityScore.candidate_id == candidate.id)
                        .order_by(OpportunityScore.created_at.desc())
                        .limit(1)
                    ) or SimpleNamespace(total_score=None, confidence="low")
                if score is not None:
                    pairs.append((candidate, score))
            pairs.sort(key=lambda pair: pair[1].total_score or 0, reverse=True)
            config = await session.get(NicheConfiguration, "default")
            categories = {
                item.slug: item.name
                for item in (await session.scalars(select(NicheCategory))).all()
            }
            audience = config.target_audience if config else "Curious documentary viewers"
        agent = ContentStrategistAgent(self.llm_router)
        generated_ids: list[uuid.UUID] = []
        for candidate, score in pairs[:limit]:
            async with self.database.session_factory() as session:
                source_rows = list(
                    (
                        await session.scalars(
                            select(SourceRegistry)
                            .join(CandidateSource, CandidateSource.source_id == SourceRegistry.id)
                            .where(CandidateSource.candidate_id == candidate.id)
                        )
                    ).all()
                )
                evidence = [
                    AgentEvidence(
                        source_id=str(source.id),
                        title=source.title,
                        publisher=source.publisher,
                        source_type=(
                            source.source_type
                            if source.source_type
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
                            else "unverified"
                        ),
                        excerpt=(source.excerpt or "")[:700],
                        url=source.original_url,
                        publication_date=_aware_iso(source.publication_date),
                        event_date=_aware_iso(source.event_date),
                    )
                    for source in source_rows
                ]
            content, generation_method, _warnings = await agent.run(
                topic=candidate.working_title,
                category=categories.get(candidate.category_slug or "", "Documentary research"),
                subcategory=candidate.subcategory,
                story_angle=candidate.story_angle or candidate.working_title,
                rationale=candidate.rationale
                or "Evidence remains incomplete; validate before production.",
                target_audience=audience,
                score=score.total_score or 0.0,
                confidence=score.confidence,
                trend_types=list(candidate.trend_types or []),
                competitor_observations=[],
                content_gaps=[],
                sources=evidence,
            )
            async with self.database.session_factory() as session:
                proposal = await session.scalar(
                    select(DocumentaryProposal).where(
                        DocumentaryProposal.run_id == candidate.run_id,
                        DocumentaryProposal.candidate_id == candidate.id,
                    )
                )
                if proposal is not None and proposal.status != "draft":
                    generated_ids.append(proposal.id)
                    continue
                if proposal is None:
                    proposal = DocumentaryProposal(
                        run_id=candidate.run_id,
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
                else:
                    proposal.working_title = content.working_title
                    proposal.content = content.model_dump(mode="json")
                    proposal.generation_method = generation_method
                    proposal.opportunity_score = score.total_score
                    proposal.confidence = score.confidence
                    proposal.updated_at = datetime.now(UTC)
                for source in evidence:
                    source_uuid = uuid.UUID(source.source_id)
                    if await session.get(ProposalSource, (proposal.id, source_uuid)) is None:
                        session.add(ProposalSource(proposal_id=proposal.id, source_id=source_uuid))
                await session.commit()
                generated_ids.append(proposal.id)
        items: list[ProposalOut] = []
        for proposal_id in generated_ids:
            proposal_out = await self.get_proposal(proposal_id)
            if proposal_out is not None:
                items.append(proposal_out)
        return ProposalList(items=items, count=len(items), limit=limit, offset=0)


async def _apply_preset_taxonomy(
    session: Any, preset: NichePreset, by_slug: dict[str, Any]
) -> set[str]:
    """Create (once) and return the slugs belonging to the preset."""
    if preset.slug == DEFAULT_PRESET_SLUG:
        from app.intelligence.taxonomy import TAXONOMY

        return {item.slug for item in TAXONOMY}
    wanted = {preset.main_slug}
    main = by_slug.get(preset.main_slug)
    if main is None:
        main = NicheCategory(
            id=uuid.uuid4(),
            slug=preset.main_slug,
            name=preset.name,
            category_type="main",
            description=preset.tagline,
            keywords=[preset.name.casefold()],
            evergreen_potential=70,
            emerging=True,
            enabled=True,
        )
        session.add(main)
        await session.flush()
    for name, keywords in preset.subcategories:
        slug = f"{preset.slug}-{slugify(name)}"[:100]
        wanted.add(slug)
        if slug in by_slug:
            continue
        session.add(
            NicheCategory(
                id=uuid.uuid4(),
                slug=slug,
                name=name,
                category_type="subcategory",
                parent_id=main.id,
                description=f"{name} within {preset.name}.",
                keywords=list(keywords),
                evergreen_potential=65,
                emerging=True,
                enabled=True,
            )
        )
    return wanted

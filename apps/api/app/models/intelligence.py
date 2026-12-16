from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.foundation import Base


def utc_now() -> datetime:
    return datetime.now(UTC)


class NicheCategory(Base):
    __tablename__ = "niche_categories"
    __table_args__ = (
        Index("ix_niche_categories_parent", "parent_id"),
        Index("ix_niche_categories_enabled", "enabled"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    slug: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    category_type: Mapped[str] = mapped_column(String(48), nullable=False)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("niche_categories.id", ondelete="SET NULL"), nullable=True
    )
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    keywords: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    evergreen_potential: Mapped[float | None] = mapped_column(Float, nullable=True)
    emerging: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class NicheConfiguration(Base):
    __tablename__ = "niche_configurations"

    config_key: Mapped[str] = mapped_column(String(40), primary_key=True, default="default")
    target_audience: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="Curious adults interested in history, geopolitics and world affairs",
    )
    active_niche: Mapped[str] = mapped_column(
        String(80),
        nullable=False,
        default="history-documentaries",
        server_default="history-documentaries",
    )
    niche_label: Mapped[str] = mapped_column(
        String(80),
        nullable=False,
        default="History & Documentaries",
        server_default="History & Documentaries",
    )
    target_regions: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    discovery_windows_days: Mapped[list[int]] = mapped_column(
        JSON, nullable=False, default=lambda: [7, 14, 30, 90]
    )
    discovery_batch_size: Mapped[int] = mapped_column(Integer, nullable=False, default=8)
    min_data_completeness: Mapped[float] = mapped_column(Float, nullable=False, default=0.4)
    source_retention_days: Mapped[int] = mapped_column(Integer, nullable=False, default=29)
    youtube_retention_days: Mapped[int] = mapped_column(Integer, nullable=False, default=29)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class ScoringConfiguration(Base):
    __tablename__ = "scoring_configurations"

    config_key: Mapped[str] = mapped_column(String(40), primary_key=True, default="default")
    weights: Mapped[dict[str, float]] = mapped_column(
        JSON,
        nullable=False,
        default=lambda: {
            "audience_demand": 20.0,
            "niche_relevance": 20.0,
            "competitive_opportunity": 20.0,
            "timeliness": 10.0,
            "evergreen_value": 10.0,
            "originality": 10.0,
            "feasibility": 10.0,
        },
    )
    min_data_completeness: Mapped[float] = mapped_column(Float, nullable=False, default=0.4)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class CompetitorChannel(Base):
    __tablename__ = "competitor_channels"
    __table_args__ = (
        UniqueConstraint("platform", "channel_url", name="uq_competitor_platform_url"),
        Index("ix_competitor_channels_priority", "priority"),
        Index("ix_competitor_channels_status", "connector_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    platform: Mapped[str] = mapped_column(String(32), nullable=False, default="youtube")
    niche_slug: Mapped[str] = mapped_column(
        String(80),
        nullable=False,
        default="history-documentaries",
        server_default="history-documentaries",
        index=True,
    )
    external_id: Mapped[str | None] = mapped_column(String(160), nullable=True, index=True)
    channel_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    handle: Mapped[str | None] = mapped_column(String(160), nullable=True)
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    thumbnail_url: Mapped[str | None] = mapped_column(String(1500), nullable=True)
    category: Mapped[str] = mapped_column(String(120), nullable=False, default="Uncategorised")
    category_slugs: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    priority: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    connector_status: Mapped[str] = mapped_column(String(40), nullable=False, default="not_tested")
    public_subscriber_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    public_view_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    public_video_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_refreshed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_refresh_error: Mapped[str | None] = mapped_column(String(120), nullable=True)
    api_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class CompetitorVideo(Base):
    __tablename__ = "competitor_videos"
    __table_args__ = (
        UniqueConstraint("platform", "external_video_id", name="uq_competitor_video_external_id"),
        Index("ix_competitor_videos_competitor_published", "competitor_id", "published_at"),
        Index("ix_competitor_videos_expires_at", "expires_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    competitor_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("competitor_channels.id", ondelete="CASCADE"), nullable=False
    )
    platform: Mapped[str] = mapped_column(String(32), nullable=False, default="youtube")
    external_video_id: Mapped[str] = mapped_column(String(160), nullable=False)
    title: Mapped[str] = mapped_column(String(1000), nullable=False)
    description_excerpt: Mapped[str | None] = mapped_column(Text, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    view_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    like_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    comment_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    thumbnail_url: Mapped[str | None] = mapped_column(String(1500), nullable=True)
    category_id: Mapped[str | None] = mapped_column(String(60), nullable=True)
    video_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    public_metrics_available: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    retrieved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    external_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)


class DiscoveryRun(Base):
    __tablename__ = "discovery_runs"
    __table_args__ = (
        Index("ix_discovery_runs_status_created", "status", "created_at"),
        Index("ix_discovery_runs_lease", "status", "lease_until"),
        UniqueConstraint("idempotency_key", name="uq_discovery_run_idempotency"),
        UniqueConstraint("scheduled_key", name="uq_discovery_run_schedule_key"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued")
    triggered_by: Mapped[str] = mapped_column(String(32), nullable=False, default="manual")
    niche_slug: Mapped[str] = mapped_column(
        String(80),
        nullable=False,
        default="history-documentaries",
        server_default="history-documentaries",
        index=True,
    )
    request_data: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    config_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    current_node: Mapped[str | None] = mapped_column(String(100), nullable=True)
    progress: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    stage_status: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    state_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    sources_collected: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    opportunities_found: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_summary: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=2)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    scheduled_key: Mapped[str | None] = mapped_column(String(200), nullable=True)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ResearchQuery(Base):
    __tablename__ = "research_queries"
    __table_args__ = (Index("ix_research_queries_run", "run_id"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("discovery_runs.id", ondelete="CASCADE"), nullable=False
    )
    query: Mapped[str] = mapped_column(String(500), nullable=False)
    provider: Mapped[str] = mapped_column(String(80), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued")
    result_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_category: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class SourceRegistry(Base):
    __tablename__ = "source_registry"
    __table_args__ = (
        Index("ix_source_registry_published", "publication_date"),
        Index("ix_source_registry_retention", "retention_expires_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    url_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True)
    title: Mapped[str] = mapped_column(String(1000), nullable=False)
    original_url: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    publisher: Mapped[str] = mapped_column(String(300), nullable=False, default="Unknown")
    author: Mapped[str | None] = mapped_column(String(300), nullable=True)
    publication_date: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    event_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    retrieved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    source_type: Mapped[str] = mapped_column(String(48), nullable=False, default="unverified")
    platform: Mapped[str] = mapped_column(String(80), nullable=False, default="manual")
    provider: Mapped[str] = mapped_column(String(100), nullable=False, default="manual")
    excerpt: Mapped[str | None] = mapped_column(Text, nullable=True)
    content_identifier: Mapped[str | None] = mapped_column(String(300), nullable=True)
    reliability_assessment: Mapped[str] = mapped_column(
        String(32), nullable=False, default="unassessed"
    )
    availability_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="available"
    )
    is_manual: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    external_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    retention_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class DiscoverySignal(Base):
    __tablename__ = "discovery_signals"
    __table_args__ = (
        Index("ix_discovery_signals_topic_observed", "normalized_key", "observed_at"),
        Index("ix_discovery_signals_published", "published_at"),
        UniqueConstraint(
            "run_id", "source_id", "normalized_key", name="uq_discovery_signal_run_source_topic"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("discovery_runs.id", ondelete="CASCADE"), nullable=False
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("source_registry.id", ondelete="RESTRICT"), nullable=False
    )
    query_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("research_queries.id", ondelete="SET NULL"), nullable=True
    )
    topic_text: Mapped[str] = mapped_column(String(500), nullable=False)
    normalized_key: Mapped[str] = mapped_column(String(240), nullable=False)
    signal_kind: Mapped[str] = mapped_column(String(48), nullable=False)
    event_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    signal_data: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)


class RunSource(Base):
    __tablename__ = "discovery_run_sources"
    run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("discovery_runs.id", ondelete="CASCADE"), primary_key=True
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("source_registry.id", ondelete="CASCADE"), primary_key=True
    )


class TopicCluster(Base):
    __tablename__ = "topic_clusters"
    __table_args__ = (Index("ix_topic_clusters_category", "category_slug"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    normalized_key: Mapped[str] = mapped_column(String(240), nullable=False, unique=True)
    label: Mapped[str] = mapped_column(String(500), nullable=False)
    category_slug: Mapped[str | None] = mapped_column(String(100), nullable=True)
    related_subjects: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    embedding: Mapped[list[float] | None] = mapped_column(JSON, nullable=True)
    embedding_model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class TopicCandidate(Base):
    __tablename__ = "topic_candidates"
    __table_args__ = (
        UniqueConstraint("run_id", "normalized_key", name="uq_topic_candidate_run_key"),
        Index("ix_topic_candidates_run", "run_id"),
        Index("ix_topic_candidates_category", "category_slug"),
        Index("ix_topic_candidates_created", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("discovery_runs.id", ondelete="CASCADE"), nullable=False
    )
    cluster_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("topic_clusters.id", ondelete="RESTRICT"), nullable=False
    )
    normalized_key: Mapped[str] = mapped_column(String(240), nullable=False)
    working_title: Mapped[str] = mapped_column(String(1000), nullable=False)
    category_slug: Mapped[str | None] = mapped_column(String(100), nullable=True)
    subcategory: Mapped[str | None] = mapped_column(String(160), nullable=True)
    related_subjects: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    trend_types: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    story_angle: Mapped[str | None] = mapped_column(Text, nullable=True)
    rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    evergreen_potential: Mapped[float | None] = mapped_column(Float, nullable=True)
    timeliness: Mapped[str] = mapped_column(String(32), nullable=False, default="unknown")
    qualitative_interest: Mapped[str] = mapped_column(String(32), nullable=False, default="unknown")
    momentum_status: Mapped[str] = mapped_column(
        String(40), nullable=False, default="insufficient_history"
    )
    event_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    trend_metrics: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    evidence_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    discovered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class CandidateSource(Base):
    __tablename__ = "candidate_sources"
    candidate_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("topic_candidates.id", ondelete="CASCADE"), primary_key=True
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("source_registry.id", ondelete="CASCADE"), primary_key=True
    )


class OpportunityScore(Base):
    __tablename__ = "opportunity_scores"
    __table_args__ = (
        UniqueConstraint(
            "candidate_id", "scoring_version", name="uq_opportunity_score_candidate_version"
        ),
        Index("ix_opportunity_scores_ranking", "ranking_eligible", "total_score"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    candidate_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("topic_candidates.id", ondelete="CASCADE"), nullable=False
    )
    scoring_version: Mapped[str] = mapped_column(String(80), nullable=False)
    dimensions: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    total_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    data_completeness: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    confidence: Mapped[str] = mapped_column(String(24), nullable=False, default="low")
    ranking_eligible: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    missing_data: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    methodology_version: Mapped[str] = mapped_column(
        String(80), nullable=False, default="phase2-v1"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class DocumentaryProposal(Base):
    __tablename__ = "documentary_proposals"
    __table_args__ = (
        Index("ix_documentary_proposals_status_created", "status", "created_at"),
        Index("ix_documentary_proposals_candidate", "candidate_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    candidate_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("topic_candidates.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("discovery_runs.id", ondelete="CASCADE"), nullable=False
    )
    working_title: Mapped[str] = mapped_column(String(1000), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="draft")
    content: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    generation_method: Mapped[str] = mapped_column(String(32), nullable=False, default="template")
    opportunity_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    confidence: Mapped[str] = mapped_column(String(24), nullable=False, default="low")
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class ProposalSource(Base):
    __tablename__ = "proposal_sources"
    proposal_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("documentary_proposals.id", ondelete="CASCADE"),
        primary_key=True,
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("source_registry.id", ondelete="CASCADE"), primary_key=True
    )


class IntelligenceSchedule(Base):
    __tablename__ = "intelligence_schedules"
    __table_args__ = (UniqueConstraint("schedule_type", name="uq_intelligence_schedule_type"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    schedule_type: Mapped[str] = mapped_column(String(40), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    paused: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    interval_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    min_interval_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=3600)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("discovery_runs.id", ondelete="SET NULL"), nullable=True
    )
    config: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class ApiUsageEvent(Base):
    __tablename__ = "api_usage_events"
    __table_args__ = (
        Index("ix_api_usage_provider_time", "provider", "occurred_at"),
        Index("ix_api_usage_operation", "operation"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    provider: Mapped[str] = mapped_column(String(100), nullable=False)
    operation: Mapped[str] = mapped_column(String(160), nullable=False)
    outcome: Mapped[str] = mapped_column(String(32), nullable=False, default="success")
    request_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    quota_units: Mapped[int | None] = mapped_column(Integer, nullable=True)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    usage_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

"""Phase 10 — analytics & growth-intelligence persistence.

Conventions (matching Phase 9 publishing models):
- UUID string primary keys;
- naive-UTC datetimes (``_utcnow()`` helper);
- JSON payload columns are NEVER named ``metadata`` (``platform_metadata``
  pattern) — use ``payload`` / ``provenance`` / ``constraints`` / ``details``;
- every observation carries provenance (endpoint, sync run, payload hash) and
  normalisation rows carry ``normalisation_version`` for reversibility;
- raw observations are immutable: validation issues are recorded as data
  quality warnings, never by deleting raw rows.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import Boolean, Date, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import JSON

from app.models.foundation import Base


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


# Metric governance categories (Phase 10 spec):
METRIC_CATEGORIES = (
    "observed",  # direct counter from the platform API
    "estimate",  # platform-labelled estimate (e.g. IG reach)
    "derived",  # computed by NEURO from other metrics (formula stored)
    "statistical",  # baseline/CI/p-value style outputs
    "ai_assessment",  # qualitative judgement produced by an agent
    "unavailable",  # metric exists in our model but the platform cannot supply it
)

AVAILABILITY_STATES = ("available", "limited", "unavailable", "deprecated")

SNAPSHOT_WINDOWS = ("24h", "48h", "7d", "28d", "90d", "lifetime")


class AnalyticsSyncRun(Base):
    """One collection run (manual, worker-triggered, or backfill)."""

    __tablename__ = "analytics_sync_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    platform: Mapped[str] = mapped_column(String(24), index=True)
    account_ref: Mapped[str | None] = mapped_column(String(120), index=True, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="running")
    # running|succeeded|partial|failed
    trigger: Mapped[str] = mapped_column(String(24), default="manual")  # manual|worker|backfill
    window_start: Mapped[datetime | None] = mapped_column(nullable=True)
    window_end: Mapped[datetime | None] = mapped_column(nullable=True)
    started_at: Mapped[datetime] = mapped_column(default=_utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(nullable=True)
    items_collected: Mapped[int] = mapped_column(Integer, default=0)
    items_normalised: Mapped[int] = mapped_column(Integer, default=0)
    items_skipped: Mapped[int] = mapped_column(Integer, default=0)
    warnings: Mapped[list[Any]] = mapped_column(JSON, default=list)
    error_summary: Mapped[str | None] = mapped_column(Text, nullable=True)


class AnalyticsMetricDefinition(Base):
    """Governed metric registry entry with provenance."""

    __tablename__ = "analytics_metric_definitions"

    id: Mapped[str] = mapped_column(String(150), primary_key=True)
    metric_key: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    platform: Mapped[str] = mapped_column(String(24), index=True)  # "all" for shared metrics
    category: Mapped[str] = mapped_column(String(24))  # METRIC_CATEGORIES
    unit: Mapped[str] = mapped_column(String(24), default="count")
    display_name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text, default="")
    source_url: Mapped[str] = mapped_column(String(400), default="")
    last_verified: Mapped[date | None] = mapped_column(Date, nullable=True)
    availability: Mapped[str] = mapped_column(String(24), default="available")
    # AVAILABILITY_STATES
    reporting_delay_hours: Mapped[int | None] = mapped_column(Integer, nullable=True)
    derivation: Mapped[str | None] = mapped_column(Text, nullable=True)  # formula for derived
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=_utcnow)


class AnalyticsPlatformCapability(Base):
    """Per-platform endpoint/metric capability with documentation provenance."""

    __tablename__ = "analytics_platform_capabilities"

    id: Mapped[str] = mapped_column(String(150), primary_key=True)
    platform: Mapped[str] = mapped_column(String(24), index=True)
    capability_key: Mapped[str] = mapped_column(String(80))
    supported: Mapped[bool] = mapped_column(Boolean, default=False)
    detail: Mapped[str] = mapped_column(Text, default="")
    source_url: Mapped[str] = mapped_column(String(400), default="")
    last_verified: Mapped[date | None] = mapped_column(Date, nullable=True)
    constraints: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    checked_at: Mapped[datetime] = mapped_column(default=_utcnow)

    __table_args__ = (Index("ux_analytics_capability", "platform", "capability_key", unique=True),)


class AnalyticsRawObservation(Base):
    """Immutable raw metric row exactly as collected (never deleted)."""

    __tablename__ = "analytics_raw_observations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    sync_run_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("analytics_sync_runs.id"), index=True, nullable=True
    )
    platform: Mapped[str] = mapped_column(String(24), index=True)
    account_ref: Mapped[str | None] = mapped_column(String(120), index=True, nullable=True)
    content_ref: Mapped[str | None] = mapped_column(String(120), index=True, nullable=True)
    metric_key: Mapped[str] = mapped_column(String(80), index=True)
    dimensions: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    value_num: Mapped[float | None] = mapped_column(Float, nullable=True)
    value_str: Mapped[str | None] = mapped_column(String(400), nullable=True)
    window_start: Mapped[datetime | None] = mapped_column(nullable=True)
    window_end: Mapped[datetime | None] = mapped_column(nullable=True)
    collected_at: Mapped[datetime] = mapped_column(default=_utcnow, index=True)
    source_endpoint: Mapped[str] = mapped_column(String(300), default="")
    payload_hash: Mapped[str] = mapped_column(String(64), default="")
    provenance: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    __table_args__ = (Index("ix_analytics_raw_lookup", "platform", "metric_key", "content_ref"),)


class AnalyticsNormalisedObservation(Base):
    """Validated + normalised observation (missing ≠ zero is enforced here)."""

    __tablename__ = "analytics_normalised_observations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    raw_observation_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("analytics_raw_observations.id"), nullable=True
    )
    sync_run_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    platform: Mapped[str] = mapped_column(String(24), index=True)
    account_ref: Mapped[str | None] = mapped_column(String(120), index=True, nullable=True)
    content_ref: Mapped[str | None] = mapped_column(String(120), index=True, nullable=True)
    metric_key: Mapped[str] = mapped_column(String(80), index=True)
    value: Mapped[float] = mapped_column(Float)
    unit: Mapped[str] = mapped_column(String(24), default="count")
    window_start: Mapped[datetime | None] = mapped_column(nullable=True)
    window_end: Mapped[datetime | None] = mapped_column(nullable=True)
    normalisation_version: Mapped[str] = mapped_column(String(24), index=True)
    quality: Mapped[str] = mapped_column(String(16), default="ok")  # ok|warn|suspect
    warnings: Mapped[list[Any]] = mapped_column(JSON, default=list)
    comparability_group: Mapped[str | None] = mapped_column(String(40), nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=_utcnow, index=True)

    __table_args__ = (
        Index(
            "ux_analytics_norm_dedupe",
            "platform",
            "account_ref",
            "content_ref",
            "metric_key",
            "window_start",
            "normalisation_version",
            unique=True,
        ),
    )


class AnalyticsSnapshot(Base):
    """Windowed account snapshot (24h/48h/7d/28d/90d/lifetime)."""

    __tablename__ = "analytics_snapshots"

    id: Mapped[str] = mapped_column(String(150), primary_key=True)
    platform: Mapped[str] = mapped_column(String(24), index=True)
    account_ref: Mapped[str] = mapped_column(String(120), index=True)
    window_label: Mapped[str] = mapped_column(String(16))  # SNAPSHOT_WINDOWS
    window_start: Mapped[datetime | None] = mapped_column(nullable=True)
    window_end: Mapped[datetime | None] = mapped_column(nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    collected_at: Mapped[datetime] = mapped_column(default=_utcnow, index=True)
    freshness_hours: Mapped[float | None] = mapped_column(Float, nullable=True)
    quality_warnings: Mapped[list[Any]] = mapped_column(JSON, default=list)
    sync_run_id: Mapped[str | None] = mapped_column(String(36), nullable=True)

    __table_args__ = (
        Index(
            "ux_analytics_snapshot",
            "platform",
            "account_ref",
            "window_label",
            "collected_at",
            unique=True,
        ),
    )


class AnalyticsContentPerformance(Base):
    """Aggregated per-content performance for one reporting window."""

    __tablename__ = "analytics_content_performance"

    id: Mapped[str] = mapped_column(String(150), primary_key=True)
    platform: Mapped[str] = mapped_column(String(24), index=True)
    account_ref: Mapped[str | None] = mapped_column(String(120), index=True, nullable=True)
    content_ref: Mapped[str] = mapped_column(String(120), index=True)
    window_label: Mapped[str] = mapped_column(String(16))
    window_start: Mapped[datetime | None] = mapped_column(nullable=True)
    window_end: Mapped[datetime | None] = mapped_column(nullable=True)
    views: Mapped[float | None] = mapped_column(Float, nullable=True, index=True)
    engagement: Mapped[float | None] = mapped_column(Float, nullable=True)
    engagement_rate: Mapped[float | None] = mapped_column(Float, nullable=True, index=True)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    quality_warnings: Mapped[list[Any]] = mapped_column(JSON, default=list)
    updated_at: Mapped[datetime] = mapped_column(default=_utcnow)

    __table_args__ = (
        Index(
            "ux_analytics_content_perf",
            "platform",
            "content_ref",
            "window_label",
            unique=True,
        ),
    )


class AnalyticsAccountPerformance(Base):
    """Aggregated per-account performance for one reporting window."""

    __tablename__ = "analytics_account_performance"

    id: Mapped[str] = mapped_column(String(150), primary_key=True)
    platform: Mapped[str] = mapped_column(String(24), index=True)
    account_ref: Mapped[str] = mapped_column(String(120), index=True)
    window_label: Mapped[str] = mapped_column(String(16))
    window_start: Mapped[datetime | None] = mapped_column(nullable=True)
    window_end: Mapped[datetime | None] = mapped_column(nullable=True)
    followers: Mapped[float | None] = mapped_column(Float, nullable=True)
    views: Mapped[float | None] = mapped_column(Float, nullable=True)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    quality_warnings: Mapped[list[Any]] = mapped_column(JSON, default=list)
    updated_at: Mapped[datetime] = mapped_column(default=_utcnow)

    __table_args__ = (
        Index(
            "ux_analytics_account_perf",
            "platform",
            "account_ref",
            "window_label",
            unique=True,
        ),
    )


class AnalyticsRetentionPoint(Base):
    """One point of a platform retention curve (kept structurally intact)."""

    __tablename__ = "analytics_retention_points"

    id: Mapped[str] = mapped_column(String(150), primary_key=True)
    platform: Mapped[str] = mapped_column(String(24), index=True)
    content_ref: Mapped[str] = mapped_column(String(120), index=True)
    ratio: Mapped[float] = mapped_column(Float)  # elapsed video ratio 0..1
    segment_index: Mapped[int] = mapped_column(Integer, default=0)
    audience_watch_ratio: Mapped[float | None] = mapped_column(Float, nullable=True)
    relative_retention_performance: Mapped[float | None] = mapped_column(Float, nullable=True)
    started_watching: Mapped[float | None] = mapped_column(Float, nullable=True)
    stopped_watching: Mapped[float | None] = mapped_column(Float, nullable=True)
    total_segment_impressions: Mapped[float | None] = mapped_column(Float, nullable=True)
    collected_at: Mapped[datetime] = mapped_column(default=_utcnow, index=True)
    sync_run_id: Mapped[str | None] = mapped_column(String(36), nullable=True)

    __table_args__ = (
        Index(
            "ux_analytics_retention",
            "platform",
            "content_ref",
            "ratio",
            "collected_at",
            unique=True,
        ),
    )


class AnalyticsBaseline(Base):
    """Statistical baseline computed from normalised observations."""

    __tablename__ = "analytics_baselines"

    id: Mapped[str] = mapped_column(String(150), primary_key=True)
    scope: Mapped[str] = mapped_column(String(24))
    # channel|platform|format|category|duration|age|campaign
    scope_value: Mapped[str] = mapped_column(String(120), default="")
    platform: Mapped[str] = mapped_column(String(24), index=True)
    metric_key: Mapped[str] = mapped_column(String(80), index=True)
    window_label: Mapped[str] = mapped_column(String(16), default="7d")
    sample_size: Mapped[int] = mapped_column(Integer, default=0)
    min_sample: Mapped[int] = mapped_column(Integer, default=5)
    min_sample_met: Mapped[bool] = mapped_column(Boolean, default=False)
    median: Mapped[float | None] = mapped_column(Float, nullable=True)
    p25: Mapped[float | None] = mapped_column(Float, nullable=True)
    p75: Mapped[float | None] = mapped_column(Float, nullable=True)
    mean: Mapped[float | None] = mapped_column(Float, nullable=True)
    stddev: Mapped[float | None] = mapped_column(Float, nullable=True)
    age_window_hours: Mapped[int] = mapped_column(Integer, default=24)
    method: Mapped[str] = mapped_column(String(40), default="percentile")
    normalisation_version: Mapped[str] = mapped_column(String(24), default="1.0.0")
    computed_at: Mapped[datetime] = mapped_column(default=_utcnow, index=True)

    __table_args__ = (
        Index(
            "ux_analytics_baseline",
            "scope",
            "scope_value",
            "platform",
            "metric_key",
            "window_label",
            unique=True,
        ),
    )


class AnalyticsDiagnostic(Base):
    """Evidence-backed performance diagnosis with hypotheses."""

    __tablename__ = "analytics_diagnostics"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    target_type: Mapped[str] = mapped_column(String(16))  # content|account
    target_ref: Mapped[str] = mapped_column(String(120), index=True)
    platform: Mapped[str] = mapped_column(String(24), index=True)
    metric_key: Mapped[str] = mapped_column(String(80), index=True)
    observed_value: Mapped[float] = mapped_column(Float)
    baseline_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("analytics_baselines.id"), nullable=True
    )
    baseline_median: Mapped[float | None] = mapped_column(Float, nullable=True)
    delta_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    classification: Mapped[str] = mapped_column(String(32), default="within_range")
    confidence: Mapped[float] = mapped_column(Float, default=0.5)
    hypotheses: Mapped[list[Any]] = mapped_column(JSON, default=list)
    evidence: Mapped[list[Any]] = mapped_column(JSON, default=list)
    agent_version: Mapped[str] = mapped_column(String(24), default="1.0.0")
    created_at: Mapped[datetime] = mapped_column(default=_utcnow, index=True)


class AnalyticsCreativeFeature(Base):
    """Feature store row for published creative metadata."""

    __tablename__ = "analytics_creative_features"

    id: Mapped[str] = mapped_column(String(150), primary_key=True)
    platform: Mapped[str] = mapped_column(String(24), index=True)
    content_ref: Mapped[str] = mapped_column(String(120), index=True)
    feature_key: Mapped[str] = mapped_column(String(80), index=True)
    feature_value: Mapped[Any] = mapped_column(JSON, nullable=True)
    source: Mapped[str] = mapped_column(String(24), default="observed")  # observed|declared
    captured_at: Mapped[datetime] = mapped_column(default=_utcnow)

    __table_args__ = (
        Index(
            "ux_analytics_feature",
            "platform",
            "content_ref",
            "feature_key",
            unique=True,
        ),
    )


class AnalyticsCreativePattern(Base):
    """Observed association pattern — association-only, never causal."""

    __tablename__ = "analytics_creative_patterns"

    id: Mapped[str] = mapped_column(String(150), primary_key=True)
    platform: Mapped[str] = mapped_column(String(24), index=True)
    pattern_key: Mapped[str] = mapped_column(String(120))
    feature_key: Mapped[str] = mapped_column(String(80))
    feature_value: Mapped[Any] = mapped_column(JSON, nullable=True)
    direction: Mapped[str] = mapped_column(String(16), default="above")  # above|below
    metric_key: Mapped[str] = mapped_column(String(80))
    delta_pct: Mapped[float] = mapped_column(Float, default=0.0)
    sample_size: Mapped[int] = mapped_column(Integer, default=0)
    min_sample: Mapped[int] = mapped_column(Integer, default=5)
    min_sample_met: Mapped[bool] = mapped_column(Boolean, default=False)
    association_only: Mapped[bool] = mapped_column(Boolean, default=True)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    computed_at: Mapped[datetime] = mapped_column(default=_utcnow, index=True)


class AnalyticsExperiment(Base):
    """Experiment or observational study with human-approval gate."""

    __tablename__ = "analytics_experiments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(160))
    hypothesis: Mapped[str] = mapped_column(Text, default="")
    platform: Mapped[str | None] = mapped_column(String(24), index=True, nullable=True)
    objective: Mapped[str] = mapped_column(String(120), default="")
    design: Mapped[str] = mapped_column(String(24), default="observational")
    # controlled|observational
    status: Mapped[str] = mapped_column(String(24), default="draft", index=True)
    # draft|awaiting_approval|approved|running|paused|completed|rejected
    variant_a: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    variant_b: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    measurement_plan: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    approval_actor: Mapped[str | None] = mapped_column(String(120), nullable=True)
    approval_at: Mapped[datetime | None] = mapped_column(nullable=True)
    created_by: Mapped[str] = mapped_column(String(120), default="system")
    created_at: Mapped[datetime] = mapped_column(default=_utcnow, index=True)
    started_at: Mapped[datetime | None] = mapped_column(nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class AnalyticsExperimentResult(Base):
    """Statistical evaluation output for one experiment metric."""

    __tablename__ = "analytics_experiment_results"

    id: Mapped[str] = mapped_column(String(150), primary_key=True)
    experiment_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("analytics_experiments.id"), index=True
    )
    metric_key: Mapped[str] = mapped_column(String(80))
    variant: Mapped[str] = mapped_column(String(16), default="a")  # a|b
    value: Mapped[float] = mapped_column(Float)
    sample_size: Mapped[int] = mapped_column(Integer, default=0)
    ci_low: Mapped[float | None] = mapped_column(Float, nullable=True)
    ci_high: Mapped[float | None] = mapped_column(Float, nullable=True)
    p_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    significant: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    method: Mapped[str] = mapped_column(String(40), default="mean_ci")
    evaluated_at: Mapped[datetime] = mapped_column(default=_utcnow)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class AnalyticsRecommendation(Base):
    """Growth strategy recommendation — evidence-based, no guarantees."""

    __tablename__ = "analytics_recommendations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    objective: Mapped[str] = mapped_column(String(120))
    platform: Mapped[str | None] = mapped_column(String(24), index=True, nullable=True)
    recommendation: Mapped[str] = mapped_column(Text)
    rationale: Mapped[list[Any]] = mapped_column(JSON, default=list)
    risks: Mapped[str] = mapped_column(Text, default="")
    confidence: Mapped[float] = mapped_column(Float, default=0.5)
    measurement_plan: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(24), default="proposed", index=True)
    source_agent: Mapped[str] = mapped_column(String(40), default="growth_strategy")
    created_at: Mapped[datetime] = mapped_column(default=_utcnow, index=True)
    decided_at: Mapped[datetime | None] = mapped_column(nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String(120), nullable=True)


class AnalyticsLearning(Base):
    """Versioned content learning with an 8-state lifecycle."""

    __tablename__ = "analytics_learnings"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    learning_key: Mapped[str] = mapped_column(String(160), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    title: Mapped[str] = mapped_column(String(200))
    statement: Mapped[str] = mapped_column(Text)
    lifecycle_state: Mapped[str] = mapped_column(String(24), default="draft", index=True)
    # draft|proposed|under_review|approved|active|superseded|deprecated|reversed
    evidence: Mapped[list[Any]] = mapped_column(JSON, default=list)
    applies_to: Mapped[list[Any]] = mapped_column(JSON, default=list)  # phases 2/4/5/6/8/9
    parent_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    superseded_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=_utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(default=_utcnow)

    __table_args__ = (
        Index("ux_analytics_learning_version", "learning_key", "version", unique=True),
    )


class AnalyticsLearningApproval(Base):
    """Append-only approval/transition log (reversibility audit trail)."""

    __tablename__ = "analytics_learning_approvals"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    learning_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("analytics_learnings.id"), index=True
    )
    version: Mapped[int] = mapped_column(Integer, default=1)
    action: Mapped[str] = mapped_column(String(24))
    # propose|approve|reject|activate|supersede|deprecate|revert
    actor: Mapped[str] = mapped_column(String(120), default="system")
    reason: Mapped[str] = mapped_column(Text, default="")
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(default=_utcnow, index=True)


class AnalyticsReport(Base):
    """Generated 8-section report with provenance."""

    __tablename__ = "analytics_reports"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    window_label: Mapped[str] = mapped_column(String(16), default="7d")
    window_start: Mapped[datetime | None] = mapped_column(nullable=True)
    window_end: Mapped[datetime | None] = mapped_column(nullable=True)
    sections: Mapped[list[Any]] = mapped_column(JSON, default=list)  # exactly 8
    provenance: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    generated_at: Mapped[datetime] = mapped_column(default=_utcnow, index=True)
    generated_by: Mapped[str] = mapped_column(String(80), default="reporting_agent")


class AnalyticsAlertConfig(Base):
    """Threshold alert definition with cooldown."""

    __tablename__ = "analytics_alert_configs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(160))
    metric_key: Mapped[str] = mapped_column(String(80), index=True)
    platform: Mapped[str | None] = mapped_column(String(24), index=True, nullable=True)
    account_ref: Mapped[str | None] = mapped_column(String(120), nullable=True)
    direction: Mapped[str] = mapped_column(String(4), default="below")  # above|below
    threshold: Mapped[float] = mapped_column(Float)
    window_label: Mapped[str] = mapped_column(String(16), default="7d")
    cooldown_minutes: Mapped[int] = mapped_column(Integer, default=360)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    created_at: Mapped[datetime] = mapped_column(default=_utcnow)
    last_fired_at: Mapped[datetime | None] = mapped_column(nullable=True)


class AnalyticsAlertHistory(Base):
    """Firing log with unique dedupe key (never duplicate alerts)."""

    __tablename__ = "analytics_alert_history"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    config_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("analytics_alert_configs.id"), index=True
    )
    dedupe_key: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    fired_at: Mapped[datetime] = mapped_column(default=_utcnow, index=True)
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    message: Mapped[str] = mapped_column(Text, default="")
    resolved_at: Mapped[datetime | None] = mapped_column(nullable=True)


class AnalyticsApiError(Base):
    """Captured platform API error (auth/quota/rate/unsupported...)."""

    __tablename__ = "analytics_api_errors"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    platform: Mapped[str] = mapped_column(String(24), index=True)
    endpoint: Mapped[str] = mapped_column(String(300), default="")
    status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_class: Mapped[str] = mapped_column(String(32), index=True)
    # auth|quota|rate_limit|unsupported|network|other
    detail: Mapped[str] = mapped_column(Text, default="")
    occurred_at: Mapped[datetime] = mapped_column(default=_utcnow, index=True)
    sync_run_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    content_ref: Mapped[str | None] = mapped_column(String(120), nullable=True)


class AnalyticsDataQuality(Base):
    """Data-quality warning registry (missing≠zero, delays, small samples)."""

    __tablename__ = "analytics_data_quality"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    scope_type: Mapped[str] = mapped_column(String(24), index=True)  # metric|content|account|run
    scope_ref: Mapped[str] = mapped_column(String(160), index=True)
    issue_type: Mapped[str] = mapped_column(String(48), index=True)
    severity: Mapped[str] = mapped_column(String(16), default="warning")  # info|warning|error
    detail: Mapped[str] = mapped_column(Text, default="")
    raised_at: Mapped[datetime] = mapped_column(default=_utcnow, index=True)
    resolved_at: Mapped[datetime | None] = mapped_column(nullable=True)
    sync_run_id: Mapped[str | None] = mapped_column(String(36), nullable=True)


__all__ = [
    "AnalyticsAccountPerformance",
    "AnalyticsAlertConfig",
    "AnalyticsAlertHistory",
    "AnalyticsApiError",
    "AnalyticsBaseline",
    "AnalyticsContentPerformance",
    "AnalyticsCreativeFeature",
    "AnalyticsCreativePattern",
    "AnalyticsDataQuality",
    "AnalyticsDiagnostic",
    "AnalyticsExperiment",
    "AnalyticsExperimentResult",
    "AnalyticsLearning",
    "AnalyticsLearningApproval",
    "AnalyticsMetricDefinition",
    "AnalyticsNormalisedObservation",
    "AnalyticsPlatformCapability",
    "AnalyticsRawObservation",
    "AnalyticsRecommendation",
    "AnalyticsReport",
    "AnalyticsRetentionPoint",
    "AnalyticsSnapshot",
    "AnalyticsSyncRun",
    "METRIC_CATEGORIES",
    "AVAILABILITY_STATES",
    "SNAPSHOT_WINDOWS",
    "_utcnow",
]

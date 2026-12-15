"""Typed state schemas for the nine Phase 10 agents (one per role)."""

from __future__ import annotations

from typing import Any, NotRequired, TypedDict


class CollectionState(TypedDict, total=False):
    """Analytics Collection agent — YouTube/IG/TikTok read-only sync."""

    platform: str
    account_ref: str | None
    trigger: str
    backfill: bool
    content_refs: list[str]
    sync_run_id: str
    sync_status: str
    items_collected: int
    items_normalised: int
    collection_warnings: list[Any]
    error_class: str | None


class NormalisationState(TypedDict, total=False):
    """Metrics Normalisation & Integrity agent."""

    sync_run_id: str
    normalised_count: int
    raw_count: int
    missing_not_zero: int
    unknown_metric_rejections: int
    integrity_ok: bool
    integrity_notes: list[str]


class DiagnosticsState(TypedDict, total=False):
    """Performance Intelligence & Diagnostics agent."""

    platform: str
    account_ref: str | None
    diagnostic_metric_keys: list[str]
    diagnostic_content_refs: list[str]
    window_label: str
    diagnostic_ids: list[str]
    classifications: dict[str, str]


class AudienceState(TypedDict, total=False):
    """Audience & Retention agent."""

    platform: str
    retention_content_refs: list[str]
    retention_mappings: list[dict[str, Any]]
    unmapped_content: list[str]


class CreativeState(TypedDict, total=False):
    """Creative & Packaging Intelligence agent."""

    platform: str
    creative_metric_key: str
    pattern_ids: list[str]
    feature_rows_captured: int
    association_only: bool


class ExperimentationState(TypedDict, total=False):
    """Experimentation agent."""

    experiment_id: NotRequired[str]
    experiment_metric: NotRequired[str]
    experiment_values_a: NotRequired[list[float]]
    experiment_values_b: NotRequired[list[float]]
    experiment_proportion: NotRequired[bool]
    experiment_result_ids: NotRequired[list[str]]
    experiment_gate_enforced: NotRequired[bool]
    experiment_note: NotRequired[str]


class StrategyState(TypedDict, total=False):
    """Growth Strategy agent."""

    objective: NotRequired[str]
    recommendation_ids: NotRequired[list[str]]
    recommendations_generated: NotRequired[int]


class LearningState(TypedDict, total=False):
    """Content Learning agent."""

    propose_key: NotRequired[str]
    propose_title: NotRequired[str]
    propose_statement: NotRequired[str]
    propose_evidence: NotRequired[list[Any]]
    propose_applies_to: NotRequired[list[int]]
    learning_id: NotRequired[str]
    learning_state: NotRequired[str]
    active_learning_count: NotRequired[int]
    feedback_patches: NotRequired[list[dict[str, Any]]]


class ReportingState(TypedDict, total=False):
    """Reporting & Alerts agent."""

    window_label: str
    report_id: str
    report_sections_valid: bool
    alerts_fired: list[str]
    digest_alert_count: int


class AnalyticsWorkflowState(
    CollectionState,
    NormalisationState,
    DiagnosticsState,
    AudienceState,
    CreativeState,
    ExperimentationState,
    StrategyState,
    LearningState,
    ReportingState,
    total=False,
):
    """Shared state flowing through the nine-node graph."""

    final_status: str
    stage_log: list[str]

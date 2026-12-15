"""The nine Phase 10 agent nodes (deterministic math + data wiring).

Each node has a distinct role and only touches its own state slice. Where
interpretation text is needed it restates computed numbers; no node invents
metrics, guarantees outcomes, or claims causation. LLM assistance (when
enabled) happens inside diagnostics only, after the numbers exist.
"""

from __future__ import annotations

from typing import Any

from app.models.analytics import (
    AnalyticsLearning,
    AnalyticsNormalisedObservation,
    AnalyticsRawObservation,
)
from app.services.analytics.agents.schemas import AnalyticsWorkflowState
from app.services.analytics.workflow import GraphContext
from sqlalchemy import func, select


def _log(state: AnalyticsWorkflowState, entry: str) -> None:
    state["stage_log"] = list(state.get("stage_log", [])) + [entry]


# ── 1. Analytics Collection ──────────────────────────────────────────────
async def node_analytics_collection(
    state: AnalyticsWorkflowState, *, ctx: GraphContext
) -> AnalyticsWorkflowState:
    platform = state.get("platform", "")
    if not platform:
        state["sync_status"] = "skipped"
        state["error_class"] = None
        _log(state, "analytics_collection:skipped_no_platform")
        return state
    from app.services.analytics.collectors.sync import AnalyticsCollector

    collector = AnalyticsCollector(
        ctx.session,
        ctx.settings,
        token_resolver=ctx.token_resolver,
        provider_overrides=ctx.provider_overrides,
    )
    run = await collector.run_sync(
        platform,
        account_ref=state.get("account_ref"),
        trigger=state.get("trigger", "worker"),
        backfill=bool(state.get("backfill")),
        content_refs=state.get("content_refs"),
    )
    state["sync_run_id"] = run.id
    state["sync_status"] = run.status
    state["items_collected"] = run.items_collected
    state["items_normalised"] = run.items_normalised
    state["collection_warnings"] = list(run.warnings or [])
    state["error_class"] = "classified" if run.status == "failed" else None
    _log(state, f"analytics_collection:{run.status}:{run.items_collected}")
    return state


# ── 2. Metrics Normalisation & Integrity ─────────────────────────────────
async def node_metrics_normalisation(
    state: AnalyticsWorkflowState, *, ctx: GraphContext
) -> AnalyticsWorkflowState:
    """Post-hoc integrity audit of what normalisation produced."""
    run_id = state.get("sync_run_id")
    raw_stmt = select(func.count()).select_from(AnalyticsRawObservation)
    norm_stmt = select(func.count()).select_from(AnalyticsNormalisedObservation)
    if run_id:
        raw_stmt = raw_stmt.where(AnalyticsRawObservation.sync_run_id == run_id)
        norm_stmt = norm_stmt.where(AnalyticsNormalisedObservation.sync_run_id == run_id)
    raw_count = (await ctx.session.execute(raw_stmt)).scalar() or 0
    norm_count = (await ctx.session.execute(norm_stmt)).scalar() or 0

    # Missing ≠ zero audit: raw rows with no numeric value must not have
    # produced normalised rows.
    missing_rows = (
        (
            await ctx.session.execute(
                select(AnalyticsRawObservation).where(AnalyticsRawObservation.value_num.is_(None))
            )
        )
        .scalars()
        .all()
    )
    missing_keys = {r.metric_key for r in missing_rows}
    leaked = 0
    if missing_keys and run_id:
        leaked = (
            await ctx.session.execute(
                select(func.count())
                .select_from(AnalyticsNormalisedObservation)
                .where(
                    AnalyticsNormalisedObservation.sync_run_id == run_id,
                    AnalyticsNormalisedObservation.metric_key.in_(missing_keys),
                    AnalyticsNormalisedObservation.value == 0,
                )
            )
        ).scalar() or 0
    notes: list[str] = []
    if leaked:
        notes.append(f"{leaked} missing observations appear as zeros — integrity breach")
    state["raw_count"] = raw_count
    state["normalised_count"] = norm_count
    state["missing_not_zero"] = len(missing_rows)
    state["integrity_ok"] = leaked == 0
    state["integrity_notes"] = notes
    _log(
        state,
        f"metrics_normalisation:raw={raw_count}:norm={norm_count}:"
        f"missing={len(missing_rows)}:ok={leaked == 0}",
    )
    return state


# ── 3. Performance Intelligence & Diagnostics ────────────────────────────
async def node_performance_diagnostics(
    state: AnalyticsWorkflowState, *, ctx: GraphContext
) -> AnalyticsWorkflowState:
    from app.services.analytics.diagnostics.engine import (
        diagnose_content_batch,
    )

    platform = state.get("platform", "")
    content_refs = state.get("diagnostic_content_refs") or []
    metric_keys = state.get("diagnostic_metric_keys") or []
    window_label = state.get("window_label", "7d")
    if not (platform and content_refs and metric_keys):
        _log(state, "performance_diagnostics:skipped")
        state.setdefault("diagnostic_ids", [])
        state.setdefault("classifications", {})
        return state
    diagnostics = await diagnose_content_batch(
        ctx.session,
        settings=ctx.settings,
        platform=platform,
        content_refs=content_refs,
        metric_keys=metric_keys,
        account_ref=state.get("account_ref"),
        window_label=window_label,
    )
    state["diagnostic_ids"] = [d.id for d in diagnostics]
    state["classifications"] = {
        f"{d.target_ref}:{d.metric_key}": d.classification for d in diagnostics
    }
    _log(state, f"performance_diagnostics:{len(diagnostics)}")
    return state


# ── 4. Audience & Retention ─────────────────────────────────────────────
async def node_audience_retention(
    state: AnalyticsWorkflowState, *, ctx: GraphContext
) -> AnalyticsWorkflowState:
    from app.services.analytics.audience.retention import (
        map_retention_to_scenes,
    )

    platform = state.get("platform", "")
    content_refs = state.get("retention_content_refs") or []
    mappings: list[dict[str, Any]] = []
    unmapped: list[str] = []
    for ref in content_refs:
        mapping = await map_retention_to_scenes(ctx.session, platform=platform, content_ref=ref)
        if mapping.get("status") == "ok":
            mappings.append(mapping)
        else:
            unmapped.append(ref)
    state["retention_mappings"] = mappings
    state["unmapped_content"] = unmapped
    _log(state, f"audience_retention:mapped={len(mappings)}:unmapped={len(unmapped)}")
    return state


# ── 5. Creative & Packaging Intelligence ─────────────────────────────────
async def node_creative_intelligence(
    state: AnalyticsWorkflowState, *, ctx: GraphContext
) -> AnalyticsWorkflowState:
    from app.services.analytics.creative.features import compute_patterns

    platform = state.get("platform", "")
    metric_key = state.get("creative_metric_key", "engagement_rate_percent")
    if not platform:
        _log(state, "creative_intelligence:skipped")
        state.setdefault("pattern_ids", [])
        state["association_only"] = True
        return state
    patterns = await compute_patterns(
        ctx.session,
        platform=platform,
        metric_key=metric_key,
        settings=ctx.settings,
    )
    state["pattern_ids"] = [p.id for p in patterns]
    state["association_only"] = True  # structural guarantee
    _log(state, f"creative_intelligence:patterns={len(patterns)}:association_only")
    return state


# ── 6. Experimentation ───────────────────────────────────────────────────
async def node_experimentation(
    state: AnalyticsWorkflowState, *, ctx: GraphContext
) -> AnalyticsWorkflowState:
    from app.services.analytics.experiments.service import (
        evaluate,
        interpretation_constraints,
    )

    state["experiment_gate_enforced"] = True
    exp_id = state.get("experiment_id")
    if not exp_id:
        state["experiment_note"] = "no_experiment_to_evaluate"
        _log(state, "experimentation:idle")
        return state
    from app.models.analytics import AnalyticsExperiment

    experiment = (
        (
            await ctx.session.execute(
                select(AnalyticsExperiment).where(AnalyticsExperiment.id == exp_id)
            )
        )
        .scalars()
        .first()
    )
    if experiment is None:
        state["experiment_note"] = "experiment_not_found"
        _log(state, "experimentation:not_found")
        return state
    rows = await evaluate(
        ctx.session,
        experiment,
        metric_key=state.get("experiment_metric", "value"),
        values_a=list(state.get("experiment_values_a", [])),
        values_b=list(state.get("experiment_values_b", [])),
        proportion=bool(state.get("experiment_proportion")),
    )
    state["experiment_result_ids"] = [r.id for r in rows]
    state["experiment_note"] = interpretation_constraints(experiment)["design"]
    _log(state, f"experimentation:evaluated:{len(rows)}")
    return state


# ── 7. Growth Strategy ───────────────────────────────────────────────────
async def node_growth_strategy(
    state: AnalyticsWorkflowState, *, ctx: GraphContext
) -> AnalyticsWorkflowState:
    from app.services.analytics.strategy.service import (
        generate_recommendations,
    )

    recommendations = await generate_recommendations(ctx.session, objective=state.get("objective"))
    state["recommendation_ids"] = [r.id for r in recommendations]
    state["recommendations_generated"] = len(recommendations)
    _log(state, f"growth_strategy:recommendations={len(recommendations)}")
    return state


# ── 8. Content Learning ──────────────────────────────────────────────────
async def node_content_learning(
    state: AnalyticsWorkflowState, *, ctx: GraphContext
) -> AnalyticsWorkflowState:
    from app.services.analytics.learning.service import (
        active_learnings_for_phase,
        propose,
    )

    if state.get("propose_key") and state.get("propose_statement"):
        learning = await propose(
            ctx.session,
            learning_key=state["propose_key"],
            title=state.get("propose_title", state["propose_key"]),
            statement=state["propose_statement"],
            evidence=list(state.get("propose_evidence", [])),
            applies_to=list(state.get("propose_applies_to", [])),
            actor="analytics_workflow",
        )
        state["learning_id"] = learning.id
        state["learning_state"] = learning.lifecycle_state
    active = (
        (
            await ctx.session.execute(
                select(AnalyticsLearning).where(AnalyticsLearning.lifecycle_state == "active")
            )
        )
        .scalars()
        .all()
    )
    state["active_learning_count"] = len(active)
    patches: list[dict[str, Any]] = []
    for phase in (2, 4, 5, 6, 8, 9):
        patches.extend(await active_learnings_for_phase(ctx.session, phase))
    state["feedback_patches"] = patches
    _log(
        state,
        f"content_learning:active={len(active)}:patches={len(patches)}:gated",
    )
    return state


# ── 9. Reporting & Alerts ────────────────────────────────────────────────
async def node_reporting_alerts(
    state: AnalyticsWorkflowState, *, ctx: GraphContext
) -> AnalyticsWorkflowState:
    from app.services.analytics.alerts.service import (
        build_digest,
        evaluate_alerts,
    )
    from app.services.analytics.reporting.service import (
        generate_report,
        validate_report_sections,
    )

    window_label = state.get("window_label", "7d")
    report = await generate_report(ctx.session, settings=ctx.settings, window_label=window_label)
    state["report_id"] = report.id
    state["report_sections_valid"] = validate_report_sections(report)
    fired = await evaluate_alerts(ctx.session, settings=ctx.settings)
    state["alerts_fired"] = [h.id for h in fired]
    digest = await build_digest(ctx.session)
    state["digest_alert_count"] = len(digest["alerts"])
    _log(
        state,
        f"reporting_alerts:report={report.id}:alerts={len(fired)}:"
        f"sections_ok={state['report_sections_valid']}",
    )
    return state


NINE_NODES = [
    ("analytics_collection", node_analytics_collection),
    ("metrics_normalisation", node_metrics_normalisation),
    ("performance_diagnostics", node_performance_diagnostics),
    ("audience_retention", node_audience_retention),
    ("creative_intelligence", node_creative_intelligence),
    ("experimentation", node_experimentation),
    ("growth_strategy", node_growth_strategy),
    ("content_learning", node_content_learning),
    ("reporting_alerts", node_reporting_alerts),
]

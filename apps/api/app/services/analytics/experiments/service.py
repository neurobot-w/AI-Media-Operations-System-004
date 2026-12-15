"""Experimentation service (Phase 10).

Design labelling (controlled vs observational), a hard human-approval gate
before any experiment can run, and deterministic statistical evaluation
(two-proportion z-test for rate metrics, Welch-style mean comparison with
95% CIs otherwise — see ``baselines/stats``). Observational studies record
that associations are not causal effects; no result text may claim a
guaranteed lift.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.models.analytics import (
    AnalyticsExperiment,
    AnalyticsExperimentResult,
    _utcnow,
)
from app.services.analytics.baselines import stats
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

LEGAL_TRANSITIONS: dict[str, set[str]] = {
    "draft": {"awaiting_approval", "rejected"},
    "awaiting_approval": {"approved", "rejected", "draft"},
    "approved": {"running", "rejected"},
    "running": {"paused", "completed"},
    "paused": {"running", "completed"},
    "completed": set(),
    "rejected": {"draft"},
}

DESIGNS = ("controlled", "observational")
ALPHA_DEFAULT = 0.05


class ExperimentTransitionError(ValueError):
    """Illegal lifecycle move — surfaced as a 409-style message."""


def can_transition(current: str, target: str) -> bool:
    return target in LEGAL_TRANSITIONS.get(current, set())


def transition(experiment: AnalyticsExperiment, target: str) -> None:
    if not can_transition(experiment.status, target):
        raise ExperimentTransitionError(
            f"illegal experiment transition {experiment.status} → {target}"
        )
    experiment.status = target
    now = _utcnow()
    if target == "running" and experiment.started_at is None:
        experiment.started_at = now
    if target in ("completed", "rejected"):
        experiment.ended_at = now


def create_experiment(
    *,
    name: str,
    hypothesis: str,
    objective: str,
    design: str = "observational",
    platform: str | None = None,
    variant_a: dict[str, Any] | None = None,
    variant_b: dict[str, Any] | None = None,
    measurement_plan: dict[str, Any] | None = None,
    created_by: str = "system",
) -> AnalyticsExperiment:
    if design not in DESIGNS:
        raise ValueError(f"design must be one of {DESIGNS}")
    experiment = AnalyticsExperiment(
        id=f"exp-{datetime.now(UTC).strftime('%Y%m%d%H%M%S%f')}",
        name=name,
        hypothesis=hypothesis,
        objective=objective,
        design=design,
        platform=platform,
        variant_a=variant_a or {},
        variant_b=variant_b,
        measurement_plan=measurement_plan or {},
        created_by=created_by,
        status="draft",
    )
    return experiment


def submit_for_approval(experiment: AnalyticsExperiment) -> None:
    transition(experiment, "awaiting_approval")


def approve(experiment: AnalyticsExperiment, *, actor: str) -> None:
    """Human-approval gate: a named actor must approve before running."""
    if not actor.strip():
        raise ValueError("approval requires a named human actor")
    transition(experiment, "approved")
    experiment.approval_actor = actor
    experiment.approval_at = _utcnow()


def reject(experiment: AnalyticsExperiment, *, actor: str, reason: str = "") -> None:
    if not actor.strip():
        raise ValueError("rejection requires a named human actor")
    transition(experiment, "rejected")
    experiment.approval_actor = actor
    experiment.approval_at = _utcnow()
    experiment.notes = reason or experiment.notes


def start(experiment: AnalyticsExperiment) -> None:
    """Starting requires prior human approval (the gate)."""
    if experiment.status != "approved" or not experiment.approval_actor:
        raise ExperimentTransitionError(
            "experiment must be approved by a human actor before starting"
        )
    transition(experiment, "running")


async def evaluate(
    session: AsyncSession,
    experiment: AnalyticsExperiment,
    *,
    metric_key: str,
    values_a: list[float],
    values_b: list[float],
    proportion: bool = False,
    alpha: float = ALPHA_DEFAULT,
) -> list[AnalyticsExperimentResult]:
    """Statistical evaluation → persisted results (deterministic)."""
    if experiment.status not in ("running", "paused", "completed"):
        raise ExperimentTransitionError(f"cannot evaluate experiment in status {experiment.status}")
    summary_a = stats.summary(values_a)
    summary_b = stats.summary(values_b)
    p_value: float | None
    significant: bool | None
    if proportion:
        # Treat values as 0/1 flags.
        x_a = sum(1 for v in values_a if v > 0)
        x_b = sum(1 for v in values_b if v > 0)
        test = stats.two_proportion_z_test(x_a, len(values_a), x_b, len(values_b))
        p_value = test["p_value"]
    else:
        test = stats.mean_difference_test(values_a, values_b)
        p_value = test.get("p_value")
    significant = None if p_value is None else bool(p_value < alpha)
    design_note = (
        "observational study: differences are associations, not causal effects"
        if experiment.design == "observational"
        else "controlled design; still no guarantee of future results"
    )

    # Replace previous results for the same metric (idempotent re-runs).
    existing = (
        (
            await session.execute(
                select(AnalyticsExperimentResult).where(
                    AnalyticsExperimentResult.experiment_id == experiment.id,
                    AnalyticsExperimentResult.metric_key == metric_key,
                )
            )
        )
        .scalars()
        .all()
    )
    for row in existing:
        await session.delete(row)

    now = _utcnow()
    rows = [
        AnalyticsExperimentResult(
            id=f"expr-{experiment.id}-a-{metric_key}"[:150],
            experiment_id=experiment.id,
            metric_key=metric_key,
            variant="a",
            value=summary_a["mean"] or 0.0,
            sample_size=len(values_a),
            ci_low=summary_a["ci95_low"],
            ci_high=summary_a["ci95_high"],
            p_value=p_value,
            significant=significant,
            method="two_proportion_z" if proportion else "welch_mean_ci",
            evaluated_at=now,
            notes=design_note,
        ),
        AnalyticsExperimentResult(
            id=f"expr-{experiment.id}-b-{metric_key}"[:150],
            experiment_id=experiment.id,
            metric_key=metric_key,
            variant="b",
            value=summary_b["mean"] or 0.0,
            sample_size=len(values_b),
            ci_low=summary_b["ci95_low"],
            ci_high=summary_b["ci95_high"],
            p_value=p_value,
            significant=significant,
            method="two_proportion_z" if proportion else "welch_mean_ci",
            evaluated_at=now,
            notes=design_note,
        ),
    ]
    for row in rows:
        session.add(row)
    await session.commit()
    return rows


def interpretation_constraints(experiment: AnalyticsExperiment) -> dict[str, Any]:
    return {
        "design": experiment.design,
        "causal_claims_allowed": experiment.design == "controlled",
        "guarantees_allowed": False,
        "requires_approval_to_start": True,
        "human_approval_actor": experiment.approval_actor,
        "alpha_default": ALPHA_DEFAULT,
    }

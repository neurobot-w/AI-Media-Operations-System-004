"""Content learning system (Phase 10).

8-state lifecycle: draft → proposed → under_review → approved → active →
(superseded | deprecated | reversed), with rejected reviews returning to
draft. Every transition is append-only logged on ``AnalyticsLearningApproval``
so approvals are versioned and reversible. Revisions create new versions of
the same ``learning_key`` (parent linkage); activating a new version
supersedes the old one.

Controlled feedback to Phases 2/4/5/6/8/9 is emitted as *approval-gated
patches* — this service never writes into another phase's prompts or configs
(no silent prompt rewrites). Humans apply or discard the patch; discarding or
reversing an active learning is a first-class action.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.models.analytics import (
    AnalyticsLearning,
    AnalyticsLearningApproval,
    _utcnow,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

LIFECYCLE_STATES = (
    "draft",
    "proposed",
    "under_review",
    "approved",
    "active",
    "superseded",
    "deprecated",
    "reversed",
)

TRANSITIONS: dict[str, set[str]] = {
    "draft": {"proposed"},
    "proposed": {"under_review", "draft"},
    "under_review": {"approved", "draft"},
    "approved": {"active", "draft"},
    "active": {"superseded", "deprecated", "reversed"},
    "superseded": set(),
    "deprecated": {"active", "draft"},
    "reversed": {"draft"},
}

# action → (target_state, source_states allowed)
ACTIONS: dict[str, tuple[str, set[str]]] = {
    "propose": ("proposed", {"draft"}),
    "start_review": ("under_review", {"proposed"}),
    "approve": ("approved", {"under_review"}),
    "reject": ("draft", {"proposed", "under_review"}),
    "activate": ("active", {"approved"}),
    "supersede": ("superseded", {"active"}),
    "deprecate": ("deprecated", {"active"}),
    "reverse": ("reversed", {"active"}),
    "revive": ("active", {"deprecated"}),
    "reopen": ("draft", {"deprecated", "reversed"}),
}

# Phase → the surface a learning may propose changes to (approval-gated).
FEEDBACK_TARGETS: dict[int, str] = {
    2: "research_pipeline",
    4: "script_generation",
    5: "visual_production",
    6: "audio_production",
    8: "quality_assurance",
    9: "publishing_distribution",
}


class LearningTransitionError(ValueError):
    """Illegal lifecycle move."""


def apply_action(
    learning: AnalyticsLearning,
    action: str,
    *,
    actor: str,
    reason: str = "",
    payload: dict[str, Any] | None = None,
) -> AnalyticsLearningApproval:
    """Validate + perform one lifecycle action; returns the audit row."""
    if action not in ACTIONS:
        raise LearningTransitionError(f"unknown learning action: {action}")
    target, sources = ACTIONS[action]
    if learning.lifecycle_state not in sources:
        raise LearningTransitionError(
            f"action {action} not legal from state {learning.lifecycle_state}"
        )
    if not actor.strip():
        raise LearningTransitionError("a named actor is required")
    learning.lifecycle_state = target
    learning.updated_at = _utcnow()
    approval = AnalyticsLearningApproval(
        id=f"lap-{datetime.now(UTC).strftime('%Y%m%d%H%M%S%f')}",
        learning_id=learning.id,
        version=learning.version,
        action=action,
        actor=actor,
        reason=reason,
        payload=payload or {},
        created_at=_utcnow(),
    )
    return approval


async def propose(
    session: AsyncSession,
    *,
    learning_key: str,
    title: str,
    statement: str,
    evidence: list[Any],
    applies_to: list[int],
    actor: str,
) -> AnalyticsLearning:
    """Create a new draft version for a learning key (v1 or next version)."""
    existing = (
        (
            await session.execute(
                select(AnalyticsLearning)
                .where(AnalyticsLearning.learning_key == learning_key)
                .order_by(AnalyticsLearning.version.desc())
            )
        )
        .scalars()
        .first()
    )
    version = (existing.version + 1) if existing else 1
    learning = AnalyticsLearning(
        id=f"lrn-{datetime.now(UTC).strftime('%Y%m%d%H%M%S%f')}",
        learning_key=learning_key,
        version=version,
        title=title,
        statement=statement,
        lifecycle_state="draft",
        evidence=evidence,
        applies_to=applies_to,
        parent_id=existing.id if existing and version > 1 else None,
    )
    session.add(learning)
    session.add(
        AnalyticsLearningApproval(
            id=f"lap-{datetime.now(UTC).strftime('%Y%m%d%H%M%S%f')}",
            learning_id=learning.id,
            version=version,
            action="create_version",
            actor=actor,
            reason=f"created version {version}",
            payload={"parent_id": learning.parent_id},
        )
    )
    await session.commit()
    return learning


async def act(
    session: AsyncSession,
    learning: AnalyticsLearning,
    action: str,
    *,
    actor: str,
    reason: str = "",
    payload: dict[str, Any] | None = None,
) -> AnalyticsLearning:
    """Apply a lifecycle action (with audit + supersede side-effects)."""
    approval = apply_action(learning, action, actor=actor, reason=reason, payload=payload)
    session.add(approval)

    if action == "activate":
        # Supersede any other active/approved version of the same key.
        siblings = (
            (
                await session.execute(
                    select(AnalyticsLearning).where(
                        AnalyticsLearning.learning_key == learning.learning_key,
                        AnalyticsLearning.id != learning.id,
                        AnalyticsLearning.lifecycle_state.in_(("active", "approved")),
                    )
                )
            )
            .scalars()
            .all()
        )
        for sibling in siblings:
            sibling.lifecycle_state = "superseded"
            sibling.superseded_by = learning.id
            sibling.updated_at = _utcnow()
            session.add(
                AnalyticsLearningApproval(
                    id=f"lap-{datetime.now(UTC).strftime('%Y%m%d%H%M%S%f')}",
                    learning_id=sibling.id,
                    version=sibling.version,
                    action="auto_supersede",
                    actor=actor,
                    reason=f"superseded by version {learning.version}",
                    payload={"superseded_by": learning.id},
                )
            )
    await session.commit()
    return learning


def build_feedback_patch(learning: AnalyticsLearning, phase: int) -> dict[str, Any] | None:
    """Approval-gated, reversible patch proposal for a target phase.

    Returns None when the phase is outside the controlled-feedback set or the
    learning is not active. The patch is a *proposal* — applying it into the
    target phase is a human action; nothing is written silently.
    """
    if learning.lifecycle_state != "active":
        return None
    if phase not in FEEDBACK_TARGETS:
        return None
    if learning.applies_to and phase not in learning.applies_to:
        return None
    return {
        "phase": phase,
        "target": FEEDBACK_TARGETS[phase],
        "learning_id": learning.id,
        "learning_key": learning.learning_key,
        "version": learning.version,
        "proposal": {
            "statement": learning.statement,
            "title": learning.title,
            "evidence": learning.evidence,
        },
        "requires_approval": True,
        "reversible": True,
        "revert_action": "reverse",
        "applied": False,
        "note": (
            "NEURO never rewrites prompts/configs automatically; a human "
            "applies this patch or discards it."
        ),
    }


async def active_learnings_for_phase(session: AsyncSession, phase: int) -> list[dict[str, Any]]:
    rows = (
        (
            await session.execute(
                select(AnalyticsLearning).where(AnalyticsLearning.lifecycle_state == "active")
            )
        )
        .scalars()
        .all()
    )
    out: list[dict[str, Any]] = []
    for row in rows:
        patch = build_feedback_patch(row, phase)
        if patch is not None:
            out.append(patch)
    return out


async def record_patch_decision(
    session: AsyncSession,
    learning: AnalyticsLearning,
    *,
    phase: int,
    actor: str,
    applied: bool,
    reason: str = "",
) -> AnalyticsLearningApproval:
    """Human decision on a feedback patch (apply or discard) — audited."""
    approval = AnalyticsLearningApproval(
        id=f"lap-{datetime.now(UTC).strftime('%Y%m%d%H%M%S%f')}",
        learning_id=learning.id,
        version=learning.version,
        action="apply_patch" if applied else "discard_patch",
        actor=actor,
        reason=reason,
        payload={"phase": phase, "target": FEEDBACK_TARGETS.get(phase)},
        created_at=_utcnow(),
    )
    session.add(approval)
    await session.commit()
    return approval


async def versions_for(session: AsyncSession, learning_key: str) -> list[AnalyticsLearning]:
    return list(
        (
            await session.execute(
                select(AnalyticsLearning)
                .where(AnalyticsLearning.learning_key == learning_key)
                .order_by(AnalyticsLearning.version)
            )
        ).scalars()
    )


async def approvals_for(session: AsyncSession, learning_id: str) -> list[AnalyticsLearningApproval]:
    return list(
        (
            await session.execute(
                select(AnalyticsLearningApproval)
                .where(AnalyticsLearningApproval.learning_id == learning_id)
                .order_by(AnalyticsLearningApproval.created_at)
            )
        ).scalars()
    )

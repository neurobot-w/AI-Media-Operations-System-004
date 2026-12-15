"""Growth strategy agent (Phase 10).

Turns persisted diagnostics into evidence-based recommendations with an
objective, rationale (the actual numbers), risks, confidence and a
measurement plan. Guarantees are structurally impossible: every
recommendation carries ``no_guarantee`` in its measurement plan and the
text templates never promise outcomes.
"""

from __future__ import annotations

from datetime import UTC, datetime

from app.models.analytics import AnalyticsDiagnostic, AnalyticsRecommendation, _utcnow
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

NO_GUARANTEE = "No outcome is guaranteed; the plan measures whether the change helps."

_TEMPLATES: dict[str, dict[str, str]] = {
    "views_below": {
        "objective": "Improve distribution of underperforming content",
        "recommendation": (
            "Run a packaging test on {target}: keep the topic constant and "
            "vary one element (thumbnail or title) for {metric}."
        ),
        "risks": (
            "Thumbnail/title changes can affect brand consistency; tests "
            "on small samples may not generalise."
        ),
    },
    "views_above": {
        "objective": "Learn from above-baseline distribution",
        "recommendation": (
            "Document the traffic sources behind {target}'s {delta} lift vs "
            "baseline and replicate the *conditions* (topic + timing), not "
            "the exact packaging."
        ),
        "risks": ("One-off spikes may not repeat; treating an outlier as a pattern wastes effort."),
    },
    "engagement_below": {
        "objective": "Strengthen audience interaction",
        "recommendation": (
            "Review the call-to-action placement in {target} against "
            "higher-engagement content in the same format."
        ),
        "risks": "CTA changes can feel intrusive; monitor comment sentiment.",
    },
    "retention_below": {
        "objective": "Reduce early audience drop-off",
        "recommendation": (
            "Inspect the biggest-drop scene mapped for {target} and test a "
            "tighter opening in the next script revision (human-approved)."
        ),
        "risks": (
            "Aggressive openings can clash with documentary tone; changes "
            "must pass editorial review."
        ),
    },
    "generic": {
        "objective": "Close the gap to baseline",
        "recommendation": (
            "Investigate {metric} for {target} using the diagnostics evidence "
            "before changing the process."
        ),
        "risks": "Acting on small samples can overfit to noise.",
    },
}


def _template_for(classification: str, metric_key: str) -> tuple[str, dict[str, str]]:
    if "views" in metric_key or metric_key in ("yt_views", "ig_views", "tt_views"):
        key = "views_below" if "below" in classification else "views_above"
    elif "engagement" in metric_key:
        key = "engagement_below" if "below" in classification else "generic"
    elif "retention" in metric_key:
        key = "retention_below" if "below" in classification else "generic"
    else:
        key = "generic"
    return key, _TEMPLATES[key]


async def generate_recommendations(
    session: AsyncSession,
    *,
    objective: str | None = None,
    min_abs_delta: float = 15.0,
    limit: int = 20,
) -> list[AnalyticsRecommendation]:
    """Create recommendations from recent significant diagnostics (idempotent
    per target+metric while one is still open)."""
    diagnostics = (
        (
            await session.execute(
                select(AnalyticsDiagnostic)
                .order_by(AnalyticsDiagnostic.created_at.desc())
                .limit(200)
            )
        )
        .scalars()
        .all()
    )
    existing = (
        (
            await session.execute(
                select(AnalyticsRecommendation).where(
                    AnalyticsRecommendation.status.in_(("proposed", "accepted"))
                )
            )
        )
        .scalars()
        .all()
    )
    open_keys = {(r.platform, _target_of(r), r.objective) for r in existing}

    out: list[AnalyticsRecommendation] = []
    for diagnostic in diagnostics:
        if diagnostic.delta_pct is None:
            continue
        if abs(diagnostic.delta_pct) < min_abs_delta:
            continue
        if "within" in diagnostic.classification:
            continue
        target = diagnostic.target_ref
        key = (diagnostic.platform, target, diagnostic.metric_key)
        if any(
            (platform, tgt, metric) == key
            for platform, tgt, metric in ((p, t, m) for p, t, m in open_keys)
        ) or any(
            r.platform == diagnostic.platform
            and r.recommendation.__contains__(target)
            and r.status in ("proposed", "accepted")
            for r in existing
        ):
            continue
        _, template = _template_for(diagnostic.classification, diagnostic.metric_key)
        delta_text = f"{diagnostic.delta_pct:+.1f}%" if diagnostic.delta_pct is not None else "n/a"
        text = template["recommendation"].format(
            target=target,
            metric=diagnostic.metric_key,
            delta=delta_text,
        )
        rec = AnalyticsRecommendation(
            id=f"rec-{datetime.now(UTC).strftime('%Y%m%d%H%M%S%f')}",
            objective=objective or template["objective"],
            platform=diagnostic.platform,
            recommendation=text,
            rationale=[
                {
                    "diagnostic_id": diagnostic.id,
                    "metric": diagnostic.metric_key,
                    "observed": diagnostic.observed_value,
                    "baseline_median": diagnostic.baseline_median,
                    "delta_pct": diagnostic.delta_pct,
                    "classification": diagnostic.classification,
                    "confidence": diagnostic.confidence,
                }
            ],
            risks=template["risks"],
            confidence=round(min(max(diagnostic.confidence, 0.1), 0.9), 2),
            measurement_plan={
                "metric": diagnostic.metric_key,
                "baseline_median": diagnostic.baseline_median,
                "review_window_days": 14,
                "comparison": "same-scope baseline after review window",
                "no_guarantee": NO_GUARANTEE,
            },
            status="proposed",
            source_agent="growth_strategy",
        )
        session.add(rec)
        out.append(rec)
        if len(out) >= limit:
            break
    await session.commit()
    return out


def _target_of(recommendation: AnalyticsRecommendation) -> str:
    for entry in recommendation.rationale or []:
        if isinstance(entry, dict) and "diagnostic_id" in entry:
            return str(entry.get("diagnostic_id", ""))
    return ""


def decide(
    recommendation: AnalyticsRecommendation,
    *,
    action: str,
    actor: str,
) -> None:
    if action not in ("accepted", "rejected"):
        raise ValueError("action must be accepted or rejected")
    if not actor.strip():
        raise ValueError("decision requires a named actor")
    if recommendation.status != "proposed":
        raise ValueError(f"recommendation already decided: {recommendation.status}")
    recommendation.status = action
    recommendation.decided_at = _utcnow()
    recommendation.decided_by = actor

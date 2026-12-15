"""Reporting agent (Phase 10) — exactly 8 sections + provenance."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from app.core.config import Settings
from app.models.analytics import (
    AnalyticsAccountPerformance,
    AnalyticsContentPerformance,
    AnalyticsDataQuality,
    AnalyticsDiagnostic,
    AnalyticsExperiment,
    AnalyticsLearning,
    AnalyticsMetricDefinition,
    AnalyticsRecommendation,
    AnalyticsReport,
    AnalyticsRetentionPoint,
    _utcnow,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

SECTION_KEYS = [
    "executive_summary",
    "reach_and_views",
    "engagement",
    "audience_and_retention",
    "content_and_creative",
    "experiments",
    "strategy_and_learning",
    "data_quality_and_provenance",
]


def _section(key: str, title: str, body: dict[str, Any]) -> dict[str, Any]:
    return {"key": key, "title": title, "body": body}


async def generate_report(
    session: AsyncSession,
    *,
    settings: Settings,
    window_label: str = "7d",
    title: str | None = None,
    generated_by: str = "reporting_agent",
) -> AnalyticsReport:
    from app.services.analytics.metrics.registry import seed_metric_definitions

    await seed_metric_definitions(session)
    now = datetime.now(UTC).replace(tzinfo=None)
    days = {"24h": 1, "48h": 2, "7d": 7, "28d": 28, "90d": 90}.get(window_label, 7)
    since = now - timedelta(days=days)

    # ── gather data ──────────────────────────────────────────────────────
    content_rows = (
        (
            await session.execute(
                select(AnalyticsContentPerformance).where(
                    AnalyticsContentPerformance.updated_at >= since
                )
            )
        )
        .scalars()
        .all()
    )
    account_rows = (
        (
            await session.execute(
                select(AnalyticsAccountPerformance).where(
                    AnalyticsAccountPerformance.updated_at >= since
                )
            )
        )
        .scalars()
        .all()
    )
    diagnostics = (
        (
            await session.execute(
                select(AnalyticsDiagnostic)
                .where(AnalyticsDiagnostic.created_at >= since)
                .order_by(AnalyticsDiagnostic.created_at.desc())
                .limit(50)
            )
        )
        .scalars()
        .all()
    )
    retention_count = (
        (
            await session.execute(
                select(AnalyticsRetentionPoint).where(AnalyticsRetentionPoint.collected_at >= since)
            )
        )
        .scalars()
        .all()
    )
    experiments = (
        (
            await session.execute(
                select(AnalyticsExperiment).where(AnalyticsExperiment.created_at >= since)
            )
        )
        .scalars()
        .all()
    )
    recommendations = (
        (
            await session.execute(
                select(AnalyticsRecommendation).where(AnalyticsRecommendation.created_at >= since)
            )
        )
        .scalars()
        .all()
    )
    learnings = (
        (
            await session.execute(
                select(AnalyticsLearning).where(AnalyticsLearning.updated_at >= since)
            )
        )
        .scalars()
        .all()
    )
    quality = (
        (
            await session.execute(
                select(AnalyticsDataQuality)
                .where(AnalyticsDataQuality.raised_at >= since)
                .order_by(AnalyticsDataQuality.raised_at.desc())
                .limit(50)
            )
        )
        .scalars()
        .all()
    )
    metric_defs = (await session.execute(select(AnalyticsMetricDefinition))).scalars().all()

    views_total = sum((row.views or 0.0) for row in content_rows if row.views is not None)
    engagement_total = sum(
        (row.engagement or 0.0) for row in content_rows if row.engagement is not None
    )
    below = [d for d in diagnostics if "below" in d.classification]
    above = [d for d in diagnostics if "above" in d.classification]

    # ── eight sections ───────────────────────────────────────────────────
    sections = [
        _section(
            "executive_summary",
            "Executive summary",
            {
                "window": window_label,
                "content_items_tracked": len(content_rows),
                "accounts_tracked": len({r.account_ref for r in account_rows}),
                "diagnostics_open": len(diagnostics),
                "diagnostics_below_baseline": len(below),
                "diagnostics_above_baseline": len(above),
                "recommendations_proposed": sum(
                    1 for r in recommendations if r.status == "proposed"
                ),
                "experiments_active": sum(1 for e in experiments if e.status == "running"),
                "note": "Counts are descriptive; no growth is promised.",
            },
        ),
        _section(
            "reach_and_views",
            "Reach & views",
            {
                "views_total_window": views_total,
                "by_platform": _aggregate_by(content_rows, "views"),
                "account_level": [
                    {
                        "platform": r.platform,
                        "account_ref": r.account_ref,
                        "window": r.window_label,
                        "views": r.views,
                        "followers": r.followers,
                    }
                    for r in account_rows[:20]
                ],
                "data_quality": [
                    "IG reach is a platform estimate",
                    "TikTok counters are point-in-time, not windowed",
                ],
            },
        ),
        _section(
            "engagement",
            "Engagement",
            {
                "engagements_total_window": engagement_total,
                "engagement_rate_by_content": [
                    {
                        "content_ref": r.content_ref,
                        "platform": r.platform,
                        "engagement_rate": r.engagement_rate,
                    }
                    for r in content_rows
                    if r.engagement_rate is not None
                ][:30],
                "by_platform": _aggregate_by(content_rows, "engagement"),
            },
        ),
        _section(
            "audience_and_retention",
            "Audience & retention",
            {
                "retention_points_captured": len(retention_count),
                "mapped_content": sorted({p.content_ref for p in retention_count}),
                "platforms_with_curves": sorted({p.platform for p in retention_count}),
                "platforms_without_curves": [
                    p
                    for p in ("youtube", "instagram", "tiktok")
                    if p not in {x.platform for x in retention_count}
                ],
                "note": (
                    "Instagram and TikTok expose no retention curve; we show "
                    "that honestly instead of estimating one."
                ),
            },
        ),
        _section(
            "content_and_creative",
            "Content & creative",
            {
                "top_by_views": [
                    {
                        "content_ref": r.content_ref,
                        "platform": r.platform,
                        "views": r.views,
                    }
                    for r in sorted(
                        [x for x in content_rows if x.views is not None],
                        key=lambda x: x.views or 0,
                        reverse=True,
                    )[:10]
                ],
                "diagnostics": [
                    {
                        "target": d.target_ref,
                        "metric": d.metric_key,
                        "classification": d.classification,
                        "delta_pct": d.delta_pct,
                        "confidence": d.confidence,
                    }
                    for d in diagnostics[:15]
                ],
                "causality_note": "All creative patterns are associations.",
            },
        ),
        _section(
            "experiments",
            "Experiments",
            {
                "total": len(experiments),
                "by_status": _count_by(experiments, "status"),
                "designs": _count_by(experiments, "design"),
                "human_approval_required_to_start": True,
            },
        ),
        _section(
            "strategy_and_learning",
            "Strategy & learning",
            {
                "recommendations": [
                    {
                        "objective": r.objective,
                        "status": r.status,
                        "confidence": r.confidence,
                        "has_measurement_plan": bool(r.measurement_plan),
                        "no_guarantee": bool((r.measurement_plan or {}).get("no_guarantee")),
                    }
                    for r in recommendations[:15]
                ],
                "learnings_active": sum(1 for x in learnings if x.lifecycle_state == "active"),
                "learnings_by_state": _count_by(learnings, "lifecycle_state"),
                "reversible": True,
            },
        ),
        _section(
            "data_quality_and_provenance",
            "Data quality & provenance",
            {
                "quality_events": len(quality),
                "issues_by_type": _count_by(quality, "issue_type"),
                "sample_issues": [
                    {
                        "issue_type": q.issue_type,
                        "scope": q.scope_ref,
                        "severity": q.severity,
                        "detail": q.detail[:160],
                    }
                    for q in quality[:10]
                ],
                "missing_means_unavailable_not_zero": True,
                "metrics_registered": len(metric_defs),
            },
        ),
    ]

    provenance = {
        "generated_at": now.isoformat(),
        "window_label": window_label,
        "window_start": since.isoformat(),
        "window_end": now.isoformat(),
        "normalisation_version": settings.analytics_normalisation_version,
        "sources": [
            "analytics_content_performance",
            "analytics_account_performance",
            "analytics_diagnostics",
            "analytics_retention_points",
            "analytics_experiments",
            "analytics_recommendations",
            "analytics_learnings",
            "analytics_data_quality",
            "analytics_metric_definitions",
        ],
        "metric_sources": {
            d.metric_key: {
                "source_url": d.source_url,
                "last_verified": (d.last_verified.isoformat() if d.last_verified else None),
                "category": d.category,
                "availability": d.availability,
            }
            for d in metric_defs
            if d.source_url
        },
        "section_keys": list(SECTION_KEYS),
    }

    report = AnalyticsReport(
        id=f"rep-{datetime.now(UTC).strftime('%Y%m%d%H%M%S%f')}",
        title=title or f"Growth report {window_label} ({now.date().isoformat()})",
        window_label=window_label,
        window_start=since,
        window_end=now,
        sections=sections,
        provenance=provenance,
        generated_at=_utcnow(),
        generated_by=generated_by,
    )
    session.add(report)
    await session.commit()
    return report


def _aggregate_by(rows: Sequence[Any], field: str) -> dict[str, float]:
    out: dict[str, float] = {}
    for row in rows:
        value = getattr(row, field, None)
        if value is None:
            continue
        out[row.platform] = out.get(row.platform, 0.0) + float(value)
    return out


def _count_by(rows: Sequence[Any], field: str) -> dict[str, int]:
    out: dict[str, int] = {}
    for row in rows:
        key = str(getattr(row, field, "unknown"))
        out[key] = out.get(key, 0) + 1
    return out


def validate_report_sections(report: AnalyticsReport) -> bool:
    """Exactly the 8 required sections, in order, no duplicates."""
    keys = [s.get("key") for s in report.sections or []]
    return keys == list(SECTION_KEYS)

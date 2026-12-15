"""Window aggregation (Phase 10): normalised rows → performance tables.

Deterministic rollup run at the end of every sync:
- ``AnalyticsContentPerformance`` per (platform, content, window) — views,
  engagement total, engagement rate via the documented derived formula;
- ``AnalyticsAccountPerformance`` per (platform, account, window);
- ``AnalyticsSnapshot`` payload per (platform, account, window) with
  freshness + quality warnings (reporting-delay aware).

Missing metrics are simply absent from the rollup (missing ≠ zero); a
``quality_warnings`` entry records which terms were unavailable.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from app.core.config import Settings
from app.models.analytics import (
    AnalyticsAccountPerformance,
    AnalyticsContentPerformance,
    AnalyticsNormalisedObservation,
    AnalyticsSnapshot,
    _utcnow,
)
from app.services.analytics.normalisation.engine import engagement_rate
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

_VIEW_METRIC = {
    "youtube": "yt_views",
    "instagram": "ig_views",
    "tiktok": "tt_views",
}
_ENGAGEMENT_TERMS = (
    ("yt_likes", "likes"),
    ("yt_comments", "comments"),
    ("yt_shares", "shares"),
    ("ig_likes", "likes"),
    ("ig_comments", "comments"),
    ("ig_shares", "shares"),
    ("ig_saved", "saves"),
    ("tt_likes", "likes"),
    ("tt_comments", "comments"),
    ("tt_shares", "shares"),
)


async def aggregate_window(
    session: AsyncSession,
    *,
    platform: str,
    window_label: str,
    window_start: datetime | None,
    window_end: datetime | None,
    settings: Settings,
    sync_run_id: str | None = None,
) -> dict[str, int]:
    """Roll up the newest normalised observations for one platform/window."""
    stmt = select(AnalyticsNormalisedObservation).where(
        AnalyticsNormalisedObservation.platform == platform
    )
    rows = (await session.execute(stmt)).scalars().all()
    if not rows:
        return {"content": 0, "accounts": 0, "snapshots": 0}

    # newest value per (content_ref, metric_key)
    newest: dict[tuple[str, str], AnalyticsNormalisedObservation] = {}
    for row in sorted(rows, key=lambda r: r.created_at, reverse=True):
        if not row.content_ref:
            continue
        key = (row.content_ref, row.metric_key)
        if key not in newest:
            newest[key] = row

    by_content: dict[str, dict[str, AnalyticsNormalisedObservation]] = {}
    for (content_ref, metric_key), row in newest.items():
        if content_ref:
            by_content.setdefault(content_ref, {})[metric_key] = row

    view_metric = _VIEW_METRIC.get(platform)
    content_count = 0
    for content_ref, metrics in by_content.items():
        views = metrics[view_metric].value if view_metric and view_metric in metrics else None
        terms: dict[str, float] = {}
        available_terms: list[str] = []
        for metric_key, friendly in _ENGAGEMENT_TERMS:
            if metric_key in metrics:
                terms[friendly] = metrics[metric_key].value
        engagements = sum(terms.values()) if terms else None
        rate, rate_reason = engagement_rate(
            likes=terms.get("likes"),
            comments=terms.get("comments"),
            shares=terms.get("shares"),
            saves=terms.get("saves"),
            views=views,
            available_terms=available_terms,
        )
        warnings: list[Any] = []
        if views is None and view_metric:
            warnings.append({"metric": view_metric, "state": "unavailable_not_zero"})
        if rate is None and rate_reason:
            warnings.append({"metric": "engagement_rate_percent", "state": rate_reason})
        if any(getattr(row, "quality", "ok") != "ok" for row in metrics.values()):
            warnings.append("normalisation_quality_flag_present")

        existing = (
            (
                await session.execute(
                    select(AnalyticsContentPerformance).where(
                        AnalyticsContentPerformance.platform == platform,
                        AnalyticsContentPerformance.content_ref == content_ref,
                        AnalyticsContentPerformance.window_label == window_label,
                    )
                )
            )
            .scalars()
            .first()
        )
        perf = existing or AnalyticsContentPerformance(
            id=(f"cp-{platform}-{content_ref}-{window_label}").replace(" ", "-")[:150],
            platform=platform,
            content_ref=content_ref,
            window_label=window_label,
        )
        perf.account_ref = next((r.account_ref for r in metrics.values() if r.account_ref), None)
        perf.window_start = window_start
        perf.window_end = window_end
        perf.views = views
        perf.engagement = engagements
        perf.engagement_rate = rate
        perf.metrics = {key: row.value for key, row in sorted(metrics.items())}
        perf.quality_warnings = warnings
        perf.updated_at = _utcnow()
        if existing is None:
            session.add(perf)
        content_count += 1

    # ── account rollup ───────────────────────────────────────────────────
    by_account: dict[str, dict[str, float]] = {}
    for row in newest.values():
        if not row.account_ref:
            continue
        by_account.setdefault(row.account_ref, {})
        by_account[row.account_ref][row.metric_key] = row.value
    follower_metrics = ("ig_follower_count", "yt_subscribers_gained")
    account_count = 0
    for account_ref, acct_metrics in by_account.items():
        acct_views = acct_metrics.get(view_metric) if view_metric else None
        followers = next(
            (acct_metrics[m] for m in follower_metrics if m in acct_metrics),
            None,
        )
        acct_existing = (
            (
                await session.execute(
                    select(AnalyticsAccountPerformance).where(
                        AnalyticsAccountPerformance.platform == platform,
                        AnalyticsAccountPerformance.account_ref == account_ref,
                        AnalyticsAccountPerformance.window_label == window_label,
                    )
                )
            )
            .scalars()
            .first()
        )
        acct_perf = acct_existing or AnalyticsAccountPerformance(
            id=(f"ap-{platform}-{account_ref}-{window_label}").replace(" ", "-")[:150],
            platform=platform,
            account_ref=account_ref,
            window_label=window_label,
        )
        acct_perf.window_start = window_start
        acct_perf.window_end = window_end
        acct_perf.views = acct_views
        acct_perf.followers = followers
        acct_perf.metrics = dict(sorted(acct_metrics.items()))
        acct_perf.quality_warnings = []
        acct_perf.updated_at = _utcnow()
        if acct_existing is None:
            session.add(acct_perf)
        account_count += 1

        # ── snapshot for this account+window ─────────────────────────────
        definition_delay = 48
        freshness: float | None = None
        if window_end is not None:
            delta = datetime.now(UTC).replace(tzinfo=None) - window_end
            freshness = round(delta.total_seconds() / 3600.0, 2)
        existing_snap = (
            (
                await session.execute(
                    select(AnalyticsSnapshot).where(
                        AnalyticsSnapshot.platform == platform,
                        AnalyticsSnapshot.account_ref == account_ref,
                        AnalyticsSnapshot.window_label == window_label,
                        AnalyticsSnapshot.collected_at >= (_utcnow() - timedelta(hours=1)),
                    )
                )
            )
            .scalars()
            .first()
        )
        if existing_snap is None:
            session.add(
                AnalyticsSnapshot(
                    id=(
                        f"snap-{platform}-{account_ref}-{window_label}-{int(_utcnow().timestamp())}"
                    )[:150],
                    platform=platform,
                    account_ref=account_ref,
                    window_label=window_label,
                    window_start=window_start,
                    window_end=window_end,
                    payload={
                        "metrics": dict(sorted(acct_metrics.items())),
                        "views": acct_views,
                        "followers": followers,
                        "content_items": content_count,
                        "generated_by": "aggregation",
                    },
                    collected_at=_utcnow(),
                    freshness_hours=freshness,
                    quality_warnings=(
                        [
                            {
                                "reporting_delay_hours": definition_delay,
                                "note": "recent values may still be settling",
                            }
                        ]
                        if freshness is not None and freshness < definition_delay
                        else []
                    ),
                    sync_run_id=sync_run_id,
                )
            )

    await session.commit()
    return {
        "content": content_count,
        "accounts": account_count,
        "snapshots": account_count,
    }

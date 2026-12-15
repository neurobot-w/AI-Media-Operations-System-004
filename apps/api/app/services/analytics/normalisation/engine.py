"""Metrics normalisation & integrity (Phase 10).

Rules enforced here (deterministic, no AI):
1. **Missing ≠ zero** — a sample with ``value is None`` (or an explicit
   ``unavailable_reason``) produces NO normalised row; it produces a data
   quality warning instead. Zeros are only written when the platform
   actually reported ``0``.
2. **Registry enforcement** — unknown metric keys are rejected with a
   quality warning (agents can never invent metrics).
3. **Validation** — negative counters, ratio ranges, and deprecated metrics
   are flagged (``quality=warn|suspect``) but the raw observation is NEVER
   deleted; normalisation is a reversible view over immutable raw rows.
4. **Comparability** — each metric gets a ``comparability_group`` so views
   from one platform are never silently compared against another platform's
   reach (cross-platform comparison requires an explicit derived metric).
5. **Versioning** — every row records ``normalisation_version`` from
   settings; bumping it creates a fresh set without touching old rows.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.core.config import Settings
from app.models.analytics import (
    AnalyticsDataQuality,
    AnalyticsMetricDefinition,
    AnalyticsNormalisedObservation,
    _utcnow,
)
from app.services.analytics.providers.base import MetricSample
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

# metric_key → comparability group (same group = same semantics/units).
COMPARABILITY_GROUPS: dict[str, str] = {
    "yt_views": "video_views",
    "ig_views": "video_views",
    "tt_views": "video_views",
    "yt_engaged_views": "engaged_views",
    "yt_estimated_minutes_watched": "watch_minutes",
    "yt_average_view_duration_seconds": "avg_view_duration",
    "yt_average_view_percentage": "avg_view_pct",
    "ig_reels_avg_watch_time_seconds": "avg_view_duration",
    "ig_reels_video_view_total_time_seconds": "watch_minutes",
    "yt_likes": "likes",
    "ig_likes": "likes",
    "tt_likes": "likes",
    "yt_comments": "comments",
    "ig_comments": "comments",
    "tt_comments": "comments",
    "yt_shares": "shares",
    "ig_shares": "shares",
    "tt_shares": "shares",
    "ig_saved": "saves",
    "ig_reach": "unique_reach",
    "ig_accounts_engaged": "accounts_engaged",
    "ig_follower_count": "followers",
    "yt_subscribers_gained": "net_subscribers",
    "yt_subscribers_lost": "net_subscribers",
    "engagement_rate_percent": "engagement_rate",
    "engagements_total": "engagements",
    "yt_audience_watch_ratio": "retention_ratio",
    "yt_relative_retention_performance": "retention_relative",
    "yt_thumbnail_impressions": "thumbnail_impressions",
    "yt_thumbnail_ctr_percent": "thumbnail_ctr",
    "ig_reels_skip_rate_percent": "skip_rate",
    "tt_duration_seconds": "duration",
}

_RATIO_METRICS = {
    "yt_audience_watch_ratio",
    "yt_relative_retention_performance",
}
# watch ratio may exceed 1.0 (re-watches); relative performance must be 0..1.
_RATIO_RANGE: dict[str, tuple[float, float]] = {
    "yt_audience_watch_ratio": (0.0, 3.0),
    "yt_relative_retention_performance": (0.0, 1.0),
    "engagement_rate_percent": (0.0, 100.0),
    "yt_average_view_percentage": (0.0, 100.0),
    "ig_reels_skip_rate_percent": (0.0, 100.0),
    "yt_thumbnail_ctr_percent": (0.0, 100.0),
}


def _quality_id(prefix: str) -> str:
    from datetime import UTC as _UTC

    return f"{prefix}-{datetime.now(_UTC).strftime('%Y%m%d%H%M%S%f')}"


async def normalise_samples(
    session: AsyncSession,
    samples: list[MetricSample],
    *,
    sync_run_id: str | None,
    settings: Settings,
    platform: str | None = None,
) -> int:
    """Validate + persist normalised rows. Returns rows written/updated."""
    version = settings.analytics_normalisation_version
    defs = {
        row.metric_key: row
        for row in (await session.execute(select(AnalyticsMetricDefinition))).scalars()
    }
    written = 0
    now = _utcnow()

    for sample in samples:
        plat = platform or _platform_from_sample(sample)
        # 1. Missing ≠ zero.
        if sample.value is None or sample.unavailable_reason:
            session.add(
                AnalyticsDataQuality(
                    id=_quality_id("dq"),
                    scope_type="metric",
                    scope_ref=(
                        f"{plat}:{sample.content_ref or sample.account_ref or '-'}"
                        f":{sample.metric_key}"
                    ),
                    issue_type="missing_value",
                    severity="info",
                    detail=(
                        f"platform reported no value for {sample.metric_key} "
                        f"({sample.unavailable_reason or 'unspecified'}); "
                        "recorded as unavailable, NOT zero"
                    ),
                    sync_run_id=sync_run_id,
                )
            )
            continue

        # 2. Registry enforcement — no invented metrics.
        definition = defs.get(sample.metric_key)
        if definition is None:
            session.add(
                AnalyticsDataQuality(
                    id=_quality_id("dq"),
                    scope_type="metric",
                    scope_ref=sample.metric_key,
                    issue_type="unknown_metric",
                    severity="error",
                    detail=(
                        f"metric {sample.metric_key} is not in the governed "
                        "registry — observation rejected (agents cannot "
                        "invent metrics)"
                    ),
                    sync_run_id=sync_run_id,
                )
            )
            continue
        if definition.availability == "unavailable":
            session.add(
                AnalyticsDataQuality(
                    id=_quality_id("dq"),
                    scope_type="metric",
                    scope_ref=sample.metric_key,
                    issue_type="unavailable_metric",
                    severity="warning",
                    detail=(
                        f"{sample.metric_key} is registered unavailable; "
                        "value dropped from normalised set"
                    ),
                    sync_run_id=sync_run_id,
                )
            )
            continue

        # 3. Validation → warnings (raw row untouched).
        warnings: list[Any] = []
        quality = "ok"
        if sample.value < 0:
            warnings.append("negative_value")
            quality = "suspect"
        rng = _RATIO_RANGE.get(sample.metric_key)
        if rng and not (rng[0] <= sample.value <= rng[1]):
            warnings.append(f"out_of_range:{rng[0]}..{rng[1]}")
            quality = "suspect"
        if definition.availability == "deprecated":
            warnings.append("deprecated_metric")
            quality = "warn" if quality == "ok" else quality
        if definition.category == "estimate":
            warnings.append("platform_estimate")
        delay = definition.reporting_delay_hours
        if (
            delay
            and sample.window_end is not None
            and (datetime.now(UTC).replace(tzinfo=None) - sample.window_end).total_seconds()
            < delay * 3600
        ):
            warnings.append(f"within_reporting_delay:{delay}h")
            quality = "warn" if quality == "ok" else quality

        # Upsert on the dedupe key (idempotent syncs).
        existing = (
            (
                await session.execute(
                    select(AnalyticsNormalisedObservation).where(
                        AnalyticsNormalisedObservation.platform == plat,
                        AnalyticsNormalisedObservation.account_ref == (sample.account_ref or ""),
                        AnalyticsNormalisedObservation.content_ref == (sample.content_ref or ""),
                        AnalyticsNormalisedObservation.metric_key == sample.metric_key,
                        AnalyticsNormalisedObservation.window_start == sample.window_start,
                        AnalyticsNormalisedObservation.normalisation_version == version,
                    )
                )
            )
            .scalars()
            .first()
        )
        if existing is not None:
            existing.value = sample.value
            existing.quality = quality
            existing.warnings = warnings
            written += 1
            continue

        session.add(
            AnalyticsNormalisedObservation(
                id=_quality_id("norm"),
                raw_observation_id=None,
                sync_run_id=sync_run_id,
                platform=plat,
                account_ref=sample.account_ref or "",
                content_ref=sample.content_ref or "",
                metric_key=sample.metric_key,
                value=sample.value,
                unit=definition.unit,
                window_start=sample.window_start,
                window_end=sample.window_end,
                normalisation_version=version,
                quality=quality,
                warnings=warnings,
                comparability_group=COMPARABILITY_GROUPS.get(sample.metric_key, sample.metric_key),
                created_at=now,
            )
        )
        written += 1

    await session.commit()
    return written


def _platform_from_sample(sample: MetricSample) -> str:
    key = sample.metric_key
    if key.startswith("yt_"):
        return "youtube"
    if key.startswith("ig_"):
        return "instagram"
    if key.startswith("tt_"):
        return "tiktok"
    provider = sample.provenance.get("provider")
    if isinstance(provider, str) and provider.startswith(("youtube", "instagram", "tiktok")):
        return {
            "youtube_analytics_v2": "youtube",
            "instagram_insights": "instagram",
            "tiktok_display": "tiktok",
        }.get(provider, "all")
    return "all"


def engagement_rate(
    *,
    likes: float | None,
    comments: float | None,
    shares: float | None,
    saves: float | None,
    views: float | None,
    available_terms: list[str],
) -> tuple[float | None, str | None]:
    """Documented derived formula (see registry).

    Returns (value, unavailable_reason). Missing denominator → unavailable,
    never 0. Terms the platform cannot supply are omitted and listed in
    ``available_terms``.
    """
    if views is None or views <= 0:
        return None, "denominator_unavailable"
    numerator = 0.0
    for term, value in (
        ("likes", likes),
        ("comments", comments),
        ("shares", shares),
        ("saves", saves),
    ):
        if value is not None:
            numerator += value
            available_terms.append(term)
    if not available_terms:
        return None, "no_engagement_terms_available"
    return numerator / views * 100.0, None

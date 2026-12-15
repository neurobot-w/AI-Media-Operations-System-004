"""Baseline computation from normalised observations (Phase 10).

A baseline is only published when:
- ``sample_size >= settings.analytics_min_sample_size`` (``min_sample_met``),
- observations are mature: ``window_end`` older than the metric's reporting
  delay (age window recorded on the row),
- values come from the same ``normalisation_version``.

Scopes: ``platform`` (all content on a platform), ``channel`` (one account),
and generic scopes (``format``/``category``/``duration``/``age``/``campaign``)
used by creative intelligence via ``compute_scope_baseline``. Baselines are
statistical rows — never AI text.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from app.core.config import Settings
from app.models.analytics import (
    AnalyticsBaseline,
    AnalyticsMetricDefinition,
    AnalyticsNormalisedObservation,
    _utcnow,
)
from app.services.analytics.baselines import stats
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

DEFAULT_AGE_WINDOW_HOURS = 24


def _maturity_cutoff(metric_delay_hours: int | None, default_hours: int) -> datetime:
    now = datetime.now(UTC).replace(tzinfo=None)
    delay = metric_delay_hours if metric_delay_hours is not None else default_hours
    return now - timedelta(hours=max(delay, 0))


def summarise_values(values: list[float]) -> dict[str, Any]:
    return stats.summary(values)


async def _metric_delays(session: AsyncSession) -> dict[str, int | None]:
    rows = (await session.execute(select(AnalyticsMetricDefinition))).scalars()
    return {row.metric_key: row.reporting_delay_hours for row in rows}


async def compute_baselines(
    session: AsyncSession,
    *,
    platform: str,
    settings: Settings,
    window_label: str = "7d",
    scope: str = "platform",
    scope_value: str = "",
    metric_keys: list[str] | None = None,
) -> list[AnalyticsBaseline]:
    """Compute (upsert) baselines for one platform/scope/window."""
    version = settings.analytics_normalisation_version
    min_sample = settings.analytics_min_sample_size
    age_hours = settings.analytics_baseline_min_age_hours
    delays = await _metric_delays(session)

    stmt = select(AnalyticsNormalisedObservation).where(
        AnalyticsNormalisedObservation.platform == platform,
        AnalyticsNormalisedObservation.normalisation_version == version,
    )
    if scope == "channel" and scope_value:
        stmt = stmt.where(AnalyticsNormalisedObservation.account_ref == scope_value)
    if metric_keys:
        stmt = stmt.where(AnalyticsNormalisedObservation.metric_key.in_(metric_keys))
    rows = (await session.execute(stmt)).scalars().all()

    by_metric: dict[str, list[AnalyticsNormalisedObservation]] = {}
    for row in rows:
        by_metric.setdefault(row.metric_key, []).append(row)

    out: list[AnalyticsBaseline] = []
    for metric_key, observations in sorted(by_metric.items()):
        delay = delays.get(metric_key)
        cutoff = _maturity_cutoff(delay, age_hours)
        mature = [o for o in observations if o.window_end is None or o.window_end <= cutoff]
        values = [o.value for o in mature]
        summary = summarise_values(values)
        sample_size = len(values)
        min_met = sample_size >= min_sample

        existing = (
            (
                await session.execute(
                    select(AnalyticsBaseline).where(
                        AnalyticsBaseline.scope == scope,
                        AnalyticsBaseline.scope_value == scope_value,
                        AnalyticsBaseline.platform == platform,
                        AnalyticsBaseline.metric_key == metric_key,
                        AnalyticsBaseline.window_label == window_label,
                    )
                )
            )
            .scalars()
            .first()
        )
        baseline = existing or AnalyticsBaseline(
            id=f"base-{platform}-{scope}-{scope_value}-{metric_key}-{window_label}".replace(
                " ", "-"
            )[:150],
            scope=scope,
            scope_value=scope_value,
            platform=platform,
            metric_key=metric_key,
            window_label=window_label,
        )
        baseline.sample_size = sample_size
        baseline.min_sample = min_sample
        baseline.min_sample_met = min_met
        baseline.median = summary["median"] if min_met else None
        baseline.p25 = summary["p25"] if min_met else None
        baseline.p75 = summary["p75"] if min_met else None
        baseline.mean = summary["mean"] if min_met else None
        baseline.stddev = summary["stddev"] if min_met else None
        baseline.age_window_hours = max(age_hours, delay or 0)
        baseline.method = "percentile"
        baseline.normalisation_version = version
        baseline.computed_at = _utcnow()
        if existing is None:
            session.add(baseline)
        out.append(baseline)

    await session.commit()
    return out


async def compute_scope_baseline(
    session: AsyncSession,
    *,
    scope: str,
    scope_value: str,
    platform: str,
    metric_key: str,
    values: list[float],
    settings: Settings,
    window_label: str = "7d",
) -> AnalyticsBaseline:
    """Direct baseline from a caller-provided value set (creative/experiments)."""
    min_sample = settings.analytics_min_sample_size
    summary = summarise_values(values)
    sample_size = len(values)
    min_met = sample_size >= min_sample
    existing = (
        (
            await session.execute(
                select(AnalyticsBaseline).where(
                    AnalyticsBaseline.scope == scope,
                    AnalyticsBaseline.scope_value == scope_value,
                    AnalyticsBaseline.platform == platform,
                    AnalyticsBaseline.metric_key == metric_key,
                    AnalyticsBaseline.window_label == window_label,
                )
            )
        )
        .scalars()
        .first()
    )
    baseline = existing or AnalyticsBaseline(
        id=f"base-{platform}-{scope}-{scope_value}-{metric_key}-{window_label}".replace(" ", "-")[
            :150
        ],
        scope=scope,
        scope_value=scope_value,
        platform=platform,
        metric_key=metric_key,
        window_label=window_label,
    )
    baseline.sample_size = sample_size
    baseline.min_sample = min_sample
    baseline.min_sample_met = min_met
    baseline.median = summary["median"] if min_met else None
    baseline.p25 = summary["p25"] if min_met else None
    baseline.p75 = summary["p75"] if min_met else None
    baseline.mean = summary["mean"] if min_met else None
    baseline.stddev = summary["stddev"] if min_met else None
    baseline.age_window_hours = settings.analytics_baseline_min_age_hours
    baseline.method = "percentile"
    baseline.normalisation_version = settings.analytics_normalisation_version
    baseline.computed_at = _utcnow()
    if existing is None:
        session.add(baseline)
    await session.commit()
    return baseline


async def best_baseline_for(
    session: AsyncSession,
    *,
    platform: str,
    metric_key: str,
    account_ref: str | None = None,
    window_label: str = "7d",
) -> AnalyticsBaseline | None:
    """Most specific available baseline: channel → platform."""
    for scope, value in (
        ("channel", account_ref or ""),
        ("platform", ""),
    ):
        if scope == "channel" and not value:
            continue
        row = (
            (
                await session.execute(
                    select(AnalyticsBaseline).where(
                        AnalyticsBaseline.scope == scope,
                        AnalyticsBaseline.scope_value == value,
                        AnalyticsBaseline.platform == platform,
                        AnalyticsBaseline.metric_key == metric_key,
                        AnalyticsBaseline.window_label == window_label,
                    )
                )
            )
            .scalars()
            .first()
        )
        if row is not None and row.min_sample_met and row.median is not None:
            return row
    return None

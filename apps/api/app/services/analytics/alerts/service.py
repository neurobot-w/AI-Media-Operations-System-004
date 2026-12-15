"""Alerting (Phase 10): thresholds + cooldown + dedupe + digests.

Alert semantics:
- evaluate the latest normalised value for the config's metric/scope;
- fire only when the value breaches ``direction`` vs ``threshold``;
- respect per-config cooldown (``cooldown_minutes``);
- ``dedupe_key`` = config + window + hour bucket with a UNIQUE constraint so
  an alert can never be recorded twice (race-safe via IntegrityError
  handling);
- digests group recent firings for delivery — they never re-fire anything.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from app.core.config import Settings
from app.models.analytics import (
    AnalyticsAlertConfig,
    AnalyticsAlertHistory,
)
from app.services.analytics.diagnostics.engine import latest_value
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession


def create_config(
    *,
    name: str,
    metric_key: str,
    threshold: float,
    direction: str = "below",
    platform: str | None = None,
    account_ref: str | None = None,
    window_label: str = "7d",
    cooldown_minutes: int | None = None,
    settings: Settings | None = None,
) -> AnalyticsAlertConfig:
    if direction not in ("above", "below"):
        raise ValueError("direction must be 'above' or 'below'")
    cooldown = (
        cooldown_minutes
        if cooldown_minutes is not None
        else (settings.analytics_alert_cooldown_minutes if settings else 360)
    )
    return AnalyticsAlertConfig(
        id=f"alc-{datetime.now(UTC).strftime('%Y%m%d%H%M%S%f')}",
        name=name,
        metric_key=metric_key,
        platform=platform,
        account_ref=account_ref,
        direction=direction,
        threshold=threshold,
        window_label=window_label,
        cooldown_minutes=cooldown,
        enabled=True,
    )


def breaches(value: float, *, direction: str, threshold: float) -> bool:
    if direction == "above":
        return value > threshold
    return value < threshold


def cooldown_active(config: AnalyticsAlertConfig, *, now: datetime | None = None) -> bool:
    if config.last_fired_at is None:
        return False
    current = now or datetime.now(UTC).replace(tzinfo=None)
    elapsed = (current - config.last_fired_at).total_seconds() / 60.0
    return elapsed < config.cooldown_minutes


def dedupe_key_for(config: AnalyticsAlertConfig, fired_at: datetime) -> str:
    """Hour-bucketed key: same config cannot fire twice in the same hour."""
    hour_bucket = fired_at.strftime("%Y%m%d%H")
    scope = config.account_ref or config.platform or "global"
    return f"{config.id}:{config.window_label}:{scope}:{hour_bucket}"[:200]


async def evaluate_alerts(
    session: AsyncSession,
    *,
    settings: Settings,
    now: datetime | None = None,
) -> list[AnalyticsAlertHistory]:
    current = now or datetime.now(UTC).replace(tzinfo=None)
    configs = (
        (
            await session.execute(
                select(AnalyticsAlertConfig).where(AnalyticsAlertConfig.enabled.is_(True))
            )
        )
        .scalars()
        .all()
    )
    fired: list[AnalyticsAlertHistory] = []
    for config in configs:
        if cooldown_active(config, now=current):
            continue
        value, _count = await latest_value(
            session,
            platform=config.platform or "",
            metric_key=config.metric_key,
            account_ref=config.account_ref,
        )
        if value is None:
            continue  # missing ≠ zero: no alert on absent data
        if not breaches(value, direction=config.direction, threshold=config.threshold):
            continue
        history = AnalyticsAlertConfig.__table__  # noqa: F841 — clarity anchor
        record = AnalyticsAlertHistory(
            id=f"alh-{datetime.now(UTC).strftime('%Y%m%d%H%M%S%f')}",
            config_id=config.id,
            dedupe_key=dedupe_key_for(config, current),
            fired_at=current,
            value=value,
            message=(
                f"{config.name}: {config.metric_key}={value} crossed "
                f"{config.direction} threshold {config.threshold} "
                f"({config.window_label} window)"
            ),
        )
        session.add(record)
        try:
            await session.commit()
        except IntegrityError:
            # Duplicate hour bucket — silently keep the first firing.
            await session.rollback()
            continue
        config.last_fired_at = current
        await session.commit()
        fired.append(record)
    return fired


async def build_digest(
    session: AsyncSession,
    *,
    since_hours: int = 24,
    now: datetime | None = None,
) -> dict[str, Any]:
    current = now or datetime.now(UTC).replace(tzinfo=None)
    since = current - timedelta(hours=since_hours)
    history = (
        (
            await session.execute(
                select(AnalyticsAlertHistory)
                .where(AnalyticsAlertHistory.fired_at >= since)
                .order_by(AnalyticsAlertHistory.fired_at.desc())
            )
        )
        .scalars()
        .all()
    )
    configs = (await session.execute(select(AnalyticsAlertConfig))).scalars().all()
    by_config = {c.id: c for c in configs}
    return {
        "generated_at": current.isoformat(),
        "window_hours": since_hours,
        "enabled_configs": sum(1 for c in configs if c.enabled),
        "alerts": [
            {
                "history_id": h.id,
                "config_name": by_config[h.config_id].name if h.config_id in by_config else None,
                "metric_key": by_config[h.config_id].metric_key
                if h.config_id in by_config
                else None,
                "value": h.value,
                "message": h.message,
                "fired_at": h.fired_at.isoformat(),
                "resolved": h.resolved_at is not None,
            }
            for h in history
        ],
        "note": "Digest groups existing firings; it never creates new alerts.",
    }


async def set_enabled(
    session: AsyncSession, config: AnalyticsAlertConfig, enabled: bool
) -> AnalyticsAlertConfig:
    config.enabled = enabled
    await session.commit()
    return config

"""Background analytics worker (Phase 10) — default-off, same interface as
the Phase 9 ``PublishingWorkerLoop`` (``run_forever`` / ``run_once`` /
``stop``), wired into the FastAPI lifespan only when
``ANALYTICS_WORKER_ENABLED=true``.

One iteration:
1. for each connected platform → collection sync (idempotent, per-platform);
2. recompute platform/channel baselines (min-sample + age windows);
3. evaluate alert thresholds (cooldown + unique dedupe inside);
4. at ``analytics_daily_digest_hour`` (UTC) build the digest snapshot.

Standalone entry point: ``python -m app.services.analytics.worker``.
"""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from datetime import UTC, datetime
from typing import Any

from app.core.config import Settings
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

logger = logging.getLogger("neuro.analytics.worker")

SessionFactory = async_sessionmaker[AsyncSession]


async def run_once(settings: Settings, session_factory: SessionFactory) -> dict[str, Any]:
    """One full iteration; returns a summary dict (also used by tests)."""
    from app.models.publishing import PublishingAccount
    from app.services.analytics.alerts.service import (
        build_digest,
        evaluate_alerts,
    )
    from app.services.analytics.baselines.compute import compute_baselines
    from app.services.analytics.collectors.sync import AnalyticsCollector

    summary: dict[str, Any] = {
        "platforms_synced": [],
        "runs_failed": [],
        "baselines": 0,
        "alerts_fired": 0,
        "digest": None,
    }
    async with session_factory() as session:
        accounts = (
            (await session.execute(select(PublishingAccount.platform).distinct())).scalars().all()
        )
        collector = AnalyticsCollector(session, settings)
        for platform in accounts:
            try:
                run = await collector.run_sync(str(platform), trigger="worker")
                if run.status == "failed":
                    summary["runs_failed"].append(run.id)
                else:
                    summary["platforms_synced"].append(str(platform))
            except Exception as exc:  # noqa: BLE001 — worker must survive
                logger.warning("analytics sync failed for %s: %s", platform, exc)
        for platform in accounts:
            try:
                baselines = await compute_baselines(
                    session, platform=str(platform), settings=settings
                )
                summary["baselines"] = len(baselines)
            except Exception as exc:  # noqa: BLE001
                logger.warning("baseline compute failed for %s: %s", platform, exc)
        fired = await evaluate_alerts(session, settings=settings)
        summary["alerts_fired"] = len(fired)
        if datetime.now(UTC).hour == settings.analytics_daily_digest_hour:
            summary["digest"] = await build_digest(session)
    return summary


class AnalyticsWorkerLoop:
    """Lifespan-compatible periodic runner."""

    def __init__(
        self,
        settings: Settings,
        session_factory: SessionFactory,
        *,
        worker_id: str | None = None,
        interval_seconds: int = 900,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.worker_id = worker_id or (f"analytics-{os.getpid()}-{uuid.uuid4().hex[:8]}")
        self.interval_seconds = interval_seconds
        self._stop = asyncio.Event()

    def stop(self) -> None:
        self._stop.set()

    async def run_once(self) -> dict[str, Any]:
        return await run_once(self.settings, self.session_factory)

    async def run_forever(self) -> None:
        if not self.settings.analytics_worker_enabled:
            logger.info("analytics worker disabled (default-off)")
            return
        logger.info(
            "Analytics worker %s started (interval=%ss)",
            self.worker_id,
            self.interval_seconds,
        )
        while not self._stop.is_set():
            try:
                await self.run_once()
            except Exception:  # noqa: BLE001 — worker never dies
                logger.exception("analytics worker iteration failed")
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=float(self.interval_seconds))
            except TimeoutError:
                continue
        logger.info("Analytics worker %s stopped", self.worker_id)


if __name__ == "__main__":  # pragma: no cover — manual entry point
    from app.core.database import AsyncSessionLocal

    async def _main() -> None:
        from app.core.config import get_settings

        cfg = get_settings()
        print(await run_once(cfg, AsyncSessionLocal))

    asyncio.run(_main())

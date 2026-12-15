"""Phase 8 render worker: lease-based loop over ``short_render_jobs``."""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from app.core.config import Settings
from app.models.shorts import ShortDiscoveryRun, ShortRenderJob
from app.shorts.errors import ShortsWorkflowError
from app.shorts.rendering import render_vertical  # noqa: F401 - re-export guard
from app.shorts.workflow import GraphContext, ShortsService
from app.video.processing import FFmpegVideoProcessor
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

logger = logging.getLogger(__name__)


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class ShortsRenderWorkerLoop:
    """Claims queued render jobs with a lease and executes them."""

    def __init__(
        self,
        settings: Settings,
        session_factory: async_sessionmaker[AsyncSession],
        processor: FFmpegVideoProcessor,
        *,
        worker_id: str | None = None,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.processor = processor
        self.worker_id = worker_id or f"shorts-{os.getpid()}-{uuid4().hex[:8]}"
        self.service = ShortsService(session_factory, settings, processor)
        self.cancellation_event = asyncio.Event()
        self._stop = asyncio.Event()

    def stop(self) -> None:
        self._stop.set()
        self.cancellation_event.set()

    async def run_forever(self) -> None:
        logger.info("Shorts render worker %s started", self.worker_id)
        while not self._stop.is_set():
            try:
                claimed = await self.run_once()
            except Exception:  # noqa: BLE001 - worker never dies on one failure
                logger.exception("shorts worker iteration failed")
                claimed = False
            if not claimed:
                try:
                    await asyncio.wait_for(
                        self._stop.wait(),
                        timeout=float(self.settings.shorts_worker_poll_seconds),
                    )
                except TimeoutError:
                    continue
        logger.info("Shorts render worker %s stopped", self.worker_id)

    async def run_once(self) -> bool:
        async with self.session_factory() as session:
            now = _utcnow()
            stmt = (
                select(ShortRenderJob)
                .where(
                    or_(
                        ShortRenderJob.status == "queued",
                        and_(
                            ShortRenderJob.status == "running",
                            ShortRenderJob.lease_until.is_not(None),
                            ShortRenderJob.lease_until < now,
                        ),
                    ),
                    ShortRenderJob.available_at <= now,
                    ShortRenderJob.cancel_requested.is_(False),
                )
                .order_by(ShortRenderJob.created_at)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            try:
                job = (await session.execute(stmt)).scalar_one_or_none()
            except Exception:  # noqa: BLE001 - SQLite has no SKIP LOCKED
                job = (
                    await session.execute(
                        select(ShortRenderJob)
                        .where(
                            ShortRenderJob.status == "queued",
                            ShortRenderJob.available_at <= now,
                            ShortRenderJob.cancel_requested.is_(False),
                        )
                        .order_by(ShortRenderJob.created_at)
                        .limit(1)
                    )
                ).scalar_one_or_none()
            if job is None:
                await session.rollback()
                return False

            job.status = "running"
            job.worker_id = self.worker_id
            job.heartbeat_at = now
            job.lease_until = now + timedelta(
                seconds=int(self.settings.shorts_worker_lease_seconds)
            )
            job.attempts = (job.attempts or 0) + 1
            await session.commit()

            try:
                await self._execute(session, job)
            except ShortsWorkflowError as exc:
                await self._fail(session, job, exc.code, str(exc))
            except Exception as exc:  # noqa: BLE001
                await self._fail(session, job, "render_error", str(exc)[:2000])
            return True

    async def _execute(self, session: AsyncSession, job: ShortRenderJob) -> None:
        run = (
            await session.execute(
                select(ShortDiscoveryRun)
                .where(ShortDiscoveryRun.short_project_id == job.short_project_id)
                .order_by(ShortDiscoveryRun.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        state: dict[str, Any] = {}
        if run is not None and (run.report or {}).get("node_states"):
            state = dict(run.report["node_states"])
        state.setdefault("project_id", str(job.short_project_id))
        state.setdefault("run_id", str(run.id) if run else "")
        state.setdefault("mode", str((job.config or {}).get("mode") or "clip"))
        context = GraphContext(
            session_factory=self.session_factory,
            settings=self.settings,
            processor=self.processor,
            actor=job.requested_by or "worker",
            mode=str(state.get("mode")),
            cancellation_event=self.cancellation_event,
        )
        outcome = await self.service.execute_render_job(
            session, job, state=context_state(state), context=context
        )
        job.result = {"outcome": outcome}
        job.progress = 1.0
        await session.commit()

    async def _fail(
        self, session: AsyncSession, job: ShortRenderJob, code: str, message: str
    ) -> None:
        max_attempts = int(job.max_attempts or self.settings.shorts_worker_max_attempts)
        job.error_code = code
        job.error_message = message[:2000]
        if job.attempts >= max_attempts or job.cancel_requested:
            job.status = "cancelled" if job.cancel_requested else "failed"
            job.completed_at = _utcnow()
        else:
            job.status = "queued"
            job.available_at = _utcnow() + timedelta(seconds=5 * job.attempts)
            job.worker_id = None
            job.lease_until = None
        await session.commit()


def context_state(state: dict[str, Any]) -> Any:

    return dict(state)  # typed at the boundary; state rows are plain dicts

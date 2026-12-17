from __future__ import annotations

import argparse
import asyncio
import logging
import os
import signal
import threading
import uuid
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, func, or_, select, update

from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.database.engine import Database
from app.models import VisualRenderJob
from app.orchestration import handoff
from app.visual.providers import ImageProviderError
from app.visual.renderers import RenderCancelled, RendererUnavailable, RenderFailed
from app.visual.service import VisualConflict, VisualNotFound, VisualProductionService

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class RenderJobClaim:
    job_id: uuid.UUID
    attempt_count: int
    max_attempts: int


class VisualRenderWorker:
    """DB-leased worker pool for costly visual generation and scene rendering."""

    def __init__(
        self,
        service: VisualProductionService,
        *,
        worker_id: str | None = None,
        concurrency: int | None = None,
    ) -> None:
        self.service = service
        self.database = service.database
        self.settings = service.settings
        self.worker_id = (worker_id or f"visual-{os.getpid()}-{uuid.uuid4().hex[:10]}")[:120]
        self.concurrency = concurrency or self.settings.visual_worker_concurrency
        self._stopping = asyncio.Event()
        self._active_count = 0
        self._heartbeat_lock = asyncio.Lock()

    def stop(self) -> None:
        self._stopping.set()

    async def run_once(self) -> bool:
        claim = await self._claim_job()
        if claim is None:
            await self._write_worker_heartbeat("idle")
            return False
        self._active_count += 1
        cancellation_event = threading.Event()
        cancellation_async_event = asyncio.Event()
        heartbeat = asyncio.create_task(
            self._heartbeat_job(claim.job_id), name=f"visual-lease-{claim.job_id}"
        )
        cancellation_watch = asyncio.create_task(
            self._watch_cancellation(claim.job_id, cancellation_event, cancellation_async_event),
            name=f"visual-cancel-watch-{claim.job_id}",
        )
        await self._write_worker_heartbeat("running")
        try:
            await self.service.process_render_job(
                claim.job_id,
                cancellation_event=cancellation_event,
                cancellation_async_event=cancellation_async_event,
            )
        except RenderCancelled:
            await self.service.mark_job_cancelled(claim.job_id)
            logger.info("visual_render_cancelled", extra={"job_id": str(claim.job_id)})
        except asyncio.CancelledError:
            if cancellation_event.is_set():
                await self.service.mark_job_cancelled(claim.job_id)
            else:
                await self.service.mark_job_failed(
                    claim.job_id,
                    category="worker_cancelled",
                    message="The render worker stopped while processing the job.",
                    retryable=True,
                )
            raise
        except RendererUnavailable as exc:
            await self.service.mark_job_failed(
                claim.job_id,
                category="renderer_unavailable",
                message=str(exc),
                retryable=False,
            )
            logger.warning(
                "visual_render_unavailable",
                extra={"job_id": str(claim.job_id), "exception_type": type(exc).__name__},
            )
        except (VisualConflict, VisualNotFound, ValueError) as exc:
            await self.service.mark_job_failed(
                claim.job_id,
                category="invalid_render_request",
                message=str(exc),
                retryable=False,
            )
            logger.warning(
                "visual_render_rejected",
                extra={"job_id": str(claim.job_id), "exception_type": type(exc).__name__},
            )
        except (ImageProviderError, RenderFailed) as exc:
            await self.service.mark_job_failed(
                claim.job_id,
                category="renderer_error",
                message=str(exc),
                retryable=True,
            )
            logger.warning(
                "visual_render_failed",
                extra={"job_id": str(claim.job_id), "exception_type": type(exc).__name__},
            )
        except Exception as exc:
            await self.service.mark_job_failed(
                claim.job_id,
                category="render_worker_error",
                message=f"The visual job failed ({type(exc).__name__}).",
                retryable=True,
            )
            logger.exception(
                "visual_render_unexpected_error",
                extra={"job_id": str(claim.job_id)},
            )
        else:
            logger.info("visual_render_completed", extra={"job_id": str(claim.job_id)})
        finally:
            heartbeat.cancel()
            cancellation_watch.cancel()
            with suppress(asyncio.CancelledError):
                await heartbeat
            with suppress(asyncio.CancelledError):
                await cancellation_watch
            self._active_count = max(0, self._active_count - 1)
            await self._write_worker_heartbeat("idle")
        await self._hand_off(claim.job_id)
        return True

    async def _hand_off(self, job_id: uuid.UUID) -> None:
        """Approve the visuals once the last scene is done and start video editing."""
        try:
            outcome = await handoff.after_visual_job(self.service, job_id)
        except Exception:
            logger.exception("visual_handoff_failed", extra={"job_id": str(job_id)})
            return
        if "skipped" not in outcome:
            logger.info("visual_handoff", extra={"job_id": str(job_id), "outcome": outcome})

    async def _watch_cancellation(
        self,
        job_id: uuid.UUID,
        cancellation_event: threading.Event,
        cancellation_async_event: asyncio.Event,
    ) -> None:
        while not cancellation_event.is_set():
            if await self.service.is_cancelled(job_id):
                cancellation_event.set()
                cancellation_async_event.set()
                return
            with suppress(TimeoutError):
                await asyncio.wait_for(cancellation_async_event.wait(), timeout=0.5)

    async def run_forever(self) -> None:
        if not self.settings.visual_worker_enabled:
            logger.warning("visual_worker_disabled")
            return
        await self._write_worker_heartbeat("idle")
        tasks = [
            asyncio.create_task(self._worker_loop(), name=f"visual-pool-{index + 1}")
            for index in range(self.concurrency)
        ]
        await self._stopping.wait()
        await asyncio.gather(*tasks, return_exceptions=True)
        await self._write_worker_heartbeat("stopped")

    async def _worker_loop(self) -> None:
        while not self._stopping.is_set():
            try:
                found = await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.error(
                    "visual_worker_iteration_failed",
                    extra={"exception_type": type(exc).__name__},
                )
                found = False
            if not found:
                with suppress(TimeoutError):
                    await asyncio.wait_for(
                        self._stopping.wait(),
                        timeout=self.settings.visual_worker_poll_seconds,
                    )

    async def _claim_job(self) -> RenderJobClaim | None:
        now = datetime.now(UTC)
        lease_until = now + timedelta(seconds=self.settings.visual_worker_lease_seconds)
        ready = or_(
            and_(
                VisualRenderJob.status.in_(["queued", "retrying"]),
                VisualRenderJob.available_at <= now,
            ),
            and_(
                VisualRenderJob.status.in_(["running", "cancel_requested"]),
                VisualRenderJob.lease_until.is_not(None),
                VisualRenderJob.lease_until <= now,
            ),
        )
        async with self.database.session_factory() as session:
            candidate_id = await session.scalar(
                select(VisualRenderJob.id)
                .where(ready)
                .order_by(VisualRenderJob.priority.desc(), VisualRenderJob.available_at)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if candidate_id is None:
                return None
            result = await session.execute(
                update(VisualRenderJob)
                .where(VisualRenderJob.id == candidate_id, ready)
                .values(
                    status="running",
                    attempt_count=VisualRenderJob.attempt_count + 1,
                    locked_by=self.worker_id,
                    lease_until=lease_until,
                    started_at=func.coalesce(VisualRenderJob.started_at, now),
                    updated_at=now,
                    error_category=None,
                    error_message=None,
                )
                .returning(VisualRenderJob.id)
            )
            claimed_id = result.scalar_one_or_none()
            if claimed_id is None:
                await session.rollback()
                return None
            row = await session.get(VisualRenderJob, claimed_id)
            if row is None:
                await session.rollback()
                return None
            if row.cancel_requested:
                row.status = "cancelled"
                row.completed_at = now
                row.lease_until = None
                row.locked_by = None
                await session.commit()
                return None
            claim = RenderJobClaim(
                job_id=row.id,
                attempt_count=row.attempt_count,
                max_attempts=row.max_attempts,
            )
            await session.commit()
            return claim

    async def _heartbeat_job(self, job_id: uuid.UUID) -> None:
        interval = max(5, self.settings.visual_worker_lease_seconds // 3)
        while True:
            await asyncio.sleep(interval)
            now = datetime.now(UTC)
            lease_until = now + timedelta(seconds=self.settings.visual_worker_lease_seconds)
            async with self.database.session_factory() as session:
                await session.execute(
                    update(VisualRenderJob)
                    .where(
                        VisualRenderJob.id == job_id,
                        VisualRenderJob.locked_by == self.worker_id,
                        VisualRenderJob.status.in_(["running", "cancel_requested"]),
                    )
                    .values(lease_until=lease_until, updated_at=now)
                )
                await session.commit()
            await self._write_worker_heartbeat("running")

    async def _write_worker_heartbeat(self, status: str) -> None:
        async with self._heartbeat_lock:
            await self.service.heartbeat_worker(
                self.worker_id,
                status=status,
                capabilities={
                    "render_2d_gif": True,
                    "image_generation": self.service.image_provider.configured,
                    "blender": self.service.blender_renderer.available(),
                    "manim": self.service.manim_renderer.available(),
                    "ffmpeg": self.service.settings.visual_ffmpeg_executable,
                },
                active_jobs=self._active_count,
            )


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Phase 5 visual renderer worker.")
    parser.add_argument(
        "--once", action="store_true", help="Claim and process at most one visual job."
    )
    args = parser.parse_args()
    settings: Settings = get_settings()
    configure_logging(settings.log_level)
    database = Database(
        settings.database_url,
        pool_size=settings.database_pool_size,
        max_overflow=settings.database_max_overflow,
        pool_timeout=settings.database_pool_timeout_seconds,
    )
    service = VisualProductionService(database, settings)
    worker = VisualRenderWorker(service)

    async def run() -> None:
        try:
            if args.once:
                await worker.run_once()
                return
            loop = asyncio.get_running_loop()
            for signum in (signal.SIGINT, signal.SIGTERM):
                with suppress(NotImplementedError):
                    loop.add_signal_handler(signum, worker.stop)
            await worker.run_forever()
        finally:
            await service.close()
            await database.dispose()

    asyncio.run(run())


if __name__ == "__main__":
    main()

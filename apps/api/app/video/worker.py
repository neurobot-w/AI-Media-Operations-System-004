"""Persisted render worker for Phase 7 (queue / cancel / retry / resume).

Mirrors the Phase 6 audio worker: database-leased claims, per-job cancellation
events, lease heartbeat with progress persistence, and crash recovery via
stale-lease requeue. Renders are FFmpeg subprocesses executed through the
service so every output is validated before it is stored.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import os
import socket
import threading
import uuid
from dataclasses import dataclass
from typing import Any

from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.database.engine import Database
from app.models.video import VideoRenderJob, VideoRenderWorker
from app.video.workflow import VideoEditingService, utcnow
from sqlalchemy import select

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class RenderJobClaim:
    job_id: uuid.UUID
    attempts: int
    max_attempts: int


class VideoRenderWorkerLoop:
    """Database-leased worker executing queued render jobs."""

    def __init__(
        self,
        database: Database,
        settings: Settings | None = None,
        *,
        worker_id: str | None = None,
        concurrency: int | None = None,
    ) -> None:
        self.database = database
        self.settings = settings or get_settings()
        self.worker_id = (worker_id or f"video-{os.getpid()}-{uuid.uuid4().hex[:10]}")[:120]
        self.concurrency = concurrency or self.settings.video_worker_concurrency
        self._stopping = asyncio.Event()
        self._active_cancellations: dict[uuid.UUID, threading.Event] = {}
        self._active_tasks: dict[uuid.UUID, asyncio.Task[None]] = {}
        self._progress: dict[uuid.UUID, float] = {}

    # ------------------------------------------------------------- lifecycle
    def stop(self) -> None:
        self._stopping.set()
        for event in self._active_cancellations.values():
            event.set()
        for task in self._active_tasks.values():
            task.cancel()

    async def run_forever(self) -> None:
        if not self.settings.video_worker_enabled:
            logger.warning("video_worker_disabled")
            return
        await self._register_worker()
        recovered = await self._with_session(lambda service: service.recover_stale_render_jobs())
        if recovered:
            logger.info("video_recovered_stale_jobs", extra={"count": recovered})
        tasks = [
            asyncio.create_task(self._worker_loop(index), name=f"video-worker-{index}")
            for index in range(self.concurrency)
        ]
        heartbeat = asyncio.create_task(self._heartbeat_loop(), name="video-heartbeat")
        try:
            await self._stopping.wait()
        finally:
            heartbeat.cancel()
            await asyncio.gather(*tasks, heartbeat, return_exceptions=True)
            await self._with_session(self._deregister_worker)

    async def _worker_loop(self, index: int) -> None:
        while not self._stopping.is_set():
            try:
                claimed = await self.run_once()
            except Exception:  # noqa: BLE001 - keep the loop alive
                logger.exception("video_worker_loop_error")
                claimed = False
            if not claimed:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(
                        self._stopping.wait(),
                        timeout=self.settings.video_worker_poll_seconds,
                    )

    async def run_once(self) -> bool:
        claim = await self._claim_job()
        if claim is None:
            return False
        cancellation_event = threading.Event()
        self._active_cancellations[claim.job_id] = cancellation_event
        self._progress[claim.job_id] = 0.0
        processing = asyncio.create_task(
            self._process_job(claim, cancellation_event),
            name=f"video-job-{claim.job_id}",
        )
        self._active_tasks[claim.job_id] = processing
        lease = asyncio.create_task(
            self._maintain_lease(claim.job_id, cancellation_event, processing),
            name=f"video-lease-{claim.job_id}",
        )
        try:
            await asyncio.gather(processing, lease)
        finally:
            lease.cancel()
            self._active_cancellations.pop(claim.job_id, None)
            self._active_tasks.pop(claim.job_id, None)
            self._progress.pop(claim.job_id, None)
        return True

    # ------------------------------------------------------------ db helpers
    async def _with_session(self, operation: Any) -> Any:
        async with self.database.session_factory() as session:
            service = VideoEditingService(session, settings=self.settings)
            try:
                return await operation(service)
            finally:
                await service.close()

    async def _register_worker(self) -> None:
        async with self.database.session_factory() as session:
            row = await session.scalar(
                select(VideoRenderWorker).where(VideoRenderWorker.worker_id == self.worker_id)
            )
            if row is None:
                row = VideoRenderWorker(
                    id=uuid.uuid4(),
                    worker_id=self.worker_id,
                    hostname=socket.gethostname()[:200],
                    status="idle",
                    capabilities=["ffmpeg", "ffprobe"],
                    last_heartbeat_at=utcnow(),
                    created_at=utcnow(),
                )
                session.add(row)
            else:
                row.status = "idle"
                row.last_heartbeat_at = utcnow()
            await session.commit()

    async def _deregister_worker(self) -> None:
        async with self.database.session_factory() as session:
            row = await session.scalar(
                select(VideoRenderWorker).where(VideoRenderWorker.worker_id == self.worker_id)
            )
            if row is not None:
                row.status = "stopped"
                row.current_job_id = None
                row.last_heartbeat_at = utcnow()
                await session.commit()

    async def _heartbeat_loop(self) -> None:
        while not self._stopping.is_set():
            try:
                await asyncio.sleep(max(5, self.settings.video_worker_lease_seconds // 3))
                async with self.database.session_factory() as session:
                    row = await session.scalar(
                        select(VideoRenderWorker).where(
                            VideoRenderWorker.worker_id == self.worker_id
                        )
                    )
                    if row is not None:
                        row.last_heartbeat_at = utcnow()
                        row.status = "busy" if self._active_tasks else "idle"
                        await session.commit()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                logger.exception("video_heartbeat_error")

    async def _claim_job(self) -> RenderJobClaim | None:
        async with self.database.session_factory() as session:
            service = VideoEditingService(session, settings=self.settings)
            try:
                claim = await service.claim_next_render_job(self.worker_id)
            finally:
                await service.close()
            if claim is None:
                return None
            return RenderJobClaim(
                job_id=uuid.UUID(claim["job_id"]),
                attempts=int(claim["attempts"]),
                max_attempts=int(claim.get("max_attempts") or 2),
            )

    async def _maintain_lease(
        self,
        job_id: uuid.UUID,
        cancellation_event: threading.Event,
        processing: asyncio.Task[Any],
    ) -> None:
        interval = max(5, self.settings.video_worker_lease_seconds // 3)
        while not processing.done() and not self._stopping.is_set():
            try:
                await asyncio.sleep(interval)
                progress = self._progress.get(job_id)
                async with self.database.session_factory() as session:
                    service = VideoEditingService(session, settings=self.settings)
                    try:
                        state = await service.maintain_render_lease(job_id, progress)
                    finally:
                        await service.close()
                if state.get("cancel"):
                    cancellation_event.set()
                    processing.cancel()
                    return
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                logger.exception("video_lease_error", extra={"job_id": str(job_id)})

    # -------------------------------------------------------------- execution
    async def _process_job(
        self, claim: RenderJobClaim, cancellation_event: threading.Event
    ) -> None:
        def on_progress(value: float) -> None:
            self._progress[claim.job_id] = max(
                self._progress.get(claim.job_id, 0.0), min(1.0, value)
            )

        async with self.database.session_factory() as session:
            service = VideoEditingService(session, settings=self.settings)
            try:
                result = await service.execute_render_job(
                    claim.job_id,
                    cancellation_event=cancellation_event,
                    progress_callback=on_progress,
                )
            except asyncio.CancelledError:
                # cancelled mid-flight: mark through a fresh session below
                result = {"status": "cancelled"}
                raise
            finally:
                await service.close()

        status = str(result.get("status") or "failed")
        logger.info(
            "video_render_finished job=%s status=%s",
            claim.job_id,
            status,
            extra={"job_id": str(claim.job_id), "status": status},
        )
        if status == "completed":
            async with self.database.session_factory() as session:
                job = await session.get(VideoRenderJob, claim.job_id)
                worker = await session.scalar(
                    select(VideoRenderWorker).where(VideoRenderWorker.worker_id == self.worker_id)
                )
                if worker is not None:
                    worker.jobs_completed = int(worker.jobs_completed or 0) + 1
                    worker.current_job_id = None
                    worker.status = "idle"
                if job is not None:
                    job.heartbeat_at = utcnow()
                await session.commit()


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Phase 7 video render worker.")
    parser.add_argument("--log-level", default=None)
    parser.add_argument("--worker-id", default=None)
    args = parser.parse_args()
    settings = get_settings()
    if args.log_level:
        settings.log_level = args.log_level.upper()
    configure_logging(settings.log_level)
    database = Database(
        settings.database_url,
        pool_size=settings.database_pool_size,
        max_overflow=settings.database_max_overflow,
        pool_timeout=settings.database_pool_timeout_seconds,
    )
    worker = VideoRenderWorkerLoop(database, settings, worker_id=args.worker_id)

    async def run() -> None:
        try:
            await worker.run_forever()
        finally:
            await database.dispose()

    asyncio.run(run())


if __name__ == "__main__":
    main()

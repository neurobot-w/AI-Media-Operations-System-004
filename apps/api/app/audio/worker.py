from __future__ import annotations

import argparse
import asyncio
import logging
import os
import threading
import uuid
from contextlib import suppress
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import and_, or_, select

from app.audio.processing import AudioProcessCancelled
from app.audio.workflow import AudioProductionService, utcnow
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.database.engine import Database
from app.models.audio import AudioCue, AudioJob, AudioNarration, AudioProject
from app.orchestration import handoff

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class AudioJobClaim:
    job_id: uuid.UUID
    attempts: int
    max_attempts: int


class AudioBackgroundWorker:
    """Database-leased worker for provider calls, dialogue cleanup, and FFmpeg mastering."""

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
        self.worker_id = (worker_id or f"audio-{os.getpid()}-{uuid.uuid4().hex[:10]}")[:120]
        self.concurrency = concurrency or self.settings.audio_worker_concurrency
        self._stopping = asyncio.Event()
        self._active_cancellations: dict[uuid.UUID, threading.Event] = {}
        self._active_tasks: dict[uuid.UUID, asyncio.Task[None]] = {}

    def stop(self) -> None:
        self._stopping.set()
        for event in self._active_cancellations.values():
            event.set()
        for task in self._active_tasks.values():
            task.cancel()

    async def run_forever(self) -> None:
        if not self.settings.audio_worker_enabled:
            logger.warning("audio_worker_disabled")
            return
        try:
            retried = await handoff.retry_failed_mixes(self.database, self.settings)
        except Exception:
            logger.exception("audio_mix_recovery_failed")
        else:
            if retried:
                logger.info("audio_mix_recovery count=%s", len(retried))
        tasks = [
            asyncio.create_task(self._worker_loop(), name=f"audio-worker-{index + 1}")
            for index in range(self.concurrency)
        ]
        await self._stopping.wait()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _worker_loop(self) -> None:
        while not self._stopping.is_set():
            try:
                processed = await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.error(
                    "audio_worker_iteration_failed", extra={"exception_type": type(exc).__name__}
                )
                processed = False
            if not processed:
                with suppress(TimeoutError):
                    await asyncio.wait_for(
                        self._stopping.wait(), timeout=self.settings.audio_worker_poll_seconds
                    )

    async def run_once(self) -> bool:
        claim = await self._claim_job()
        if claim is None:
            return False
        cancellation_event = threading.Event()
        processing = asyncio.create_task(
            self._process_job(claim, cancellation_event),
            name=f"audio-job-{claim.job_id}",
        )
        self._active_cancellations[claim.job_id] = cancellation_event
        self._active_tasks[claim.job_id] = processing
        lease = asyncio.create_task(
            self._maintain_lease(claim.job_id, cancellation_event, processing),
            name=f"audio-lease-{claim.job_id}",
        )
        try:
            await processing
        finally:
            lease.cancel()
            with suppress(asyncio.CancelledError):
                await lease
            self._active_cancellations.pop(claim.job_id, None)
            self._active_tasks.pop(claim.job_id, None)
        return True

    async def _claim_job(self) -> AudioJobClaim | None:
        now = utcnow()
        lease_until = now + timedelta(seconds=self.settings.audio_worker_lease_seconds)
        ready = or_(
            and_(
                AudioJob.status == "queued",
                or_(AudioJob.scheduled_at.is_(None), AudioJob.scheduled_at <= now),
            ),
            and_(
                AudioJob.status == "processing",
                AudioJob.locked_until.is_not(None),
                AudioJob.locked_until <= now,
            ),
        )
        async with self.database.session_factory() as session:
            candidate_id = await session.scalar(
                select(AudioJob.id)
                .where(ready)
                .order_by(AudioJob.priority.desc(), AudioJob.scheduled_at, AudioJob.created_at)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if candidate_id is None:
                return None
            job = await session.get(AudioJob, candidate_id)
            if job is None:
                return None
            if job.attempts >= job.max_attempts:
                job.status = "failed"
                job.error_code = "max_attempts_exceeded"
                job.error_message = "Audio job exceeded its configured retry limit."
                job.completed_at = now
                job.locked_until = None
                job.updated_at = now
                await session.commit()
                return None
            job.status = "processing"
            job.started_at = now
            job.heartbeat_at = now
            job.locked_until = lease_until
            job.worker_id = self.worker_id
            job.attempts += 1
            job.updated_at = now
            await session.commit()
            return AudioJobClaim(
                job_id=job.id, attempts=job.attempts, max_attempts=job.max_attempts
            )

    async def _maintain_lease(
        self,
        job_id: uuid.UUID,
        cancellation_event: threading.Event,
        processing: asyncio.Task[None],
    ) -> None:
        interval = max(1.0, min(20.0, self.settings.audio_worker_lease_seconds / 3))
        while not processing.done():
            done, _ = await asyncio.wait({processing}, timeout=interval)
            if done:
                return
            now = utcnow()
            async with self.database.session_factory() as session:
                job = await session.get(AudioJob, job_id)
                if job is None or job.status != "processing":
                    cancellation_event.set()
                    processing.cancel()
                    return
                if job.cancel_requested:
                    cancellation_event.set()
                    processing.cancel()
                    return
                job.heartbeat_at = now
                job.locked_until = now + timedelta(seconds=self.settings.audio_worker_lease_seconds)
                job.updated_at = now
                await session.commit()

    async def _process_job(self, claim: AudioJobClaim, cancellation_event: threading.Event) -> None:
        async with self.database.session_factory() as session:
            job = await session.get(AudioJob, claim.job_id)
            if job is None:
                return
            service = AudioProductionService(session, settings=self.settings)
            try:
                result = await service.execute_job(job, cancellation_event=cancellation_event)
                job = await session.get(AudioJob, claim.job_id)
                if job is None:
                    return
                if cancellation_event.is_set() or job.cancel_requested:
                    await session.rollback()
                    await self._finish_cancelled(claim.job_id)
                    return
                job.status = "completed"
                job.result = result
                job.completed_at = utcnow()
                job.heartbeat_at = utcnow()
                job.locked_until = None
                job.error_code = None
                job.error_message = None
                job.updated_at = utcnow()
                await session.commit()
                logger.info(
                    "audio_job_completed",
                    extra={"job_id": str(claim.job_id), "job_type": job.job_type},
                )
            except asyncio.CancelledError:
                cancellation_event.set()
                await session.rollback()
                await self._finish_cancelled(claim.job_id)
                logger.info("audio_job_cancelled", extra={"job_id": str(claim.job_id)})
            except BaseException as exc:
                await session.rollback()
                if cancellation_event.is_set() or isinstance(exc, AudioProcessCancelled):
                    await self._finish_cancelled(claim.job_id)
                    logger.info("audio_job_cancelled", extra={"job_id": str(claim.job_id)})
                else:
                    await self._finish_failed(claim, exc)
                    logger.warning(
                        "audio_job_failed job=%s: %s",
                        claim.job_id,
                        str(exc)[:300],
                        extra={"job_id": str(claim.job_id), "exception_type": type(exc).__name__},
                    )
            finally:
                await service.close()
        await self._hand_off(claim.job_id)

    async def _hand_off(self, job_id: uuid.UUID) -> None:
        """Approve finished audio automatically and start video editing when both are ready."""
        try:
            outcome = await handoff.after_audio_job(self.database, self.settings, job_id)
        except Exception:
            logger.exception("audio_handoff_failed", extra={"job_id": str(job_id)})
            return
        if "skipped" not in outcome:
            logger.info("audio_handoff", extra={"job_id": str(job_id), "outcome": outcome})

    async def _finish_cancelled(self, job_id: uuid.UUID) -> None:
        async with self.database.session_factory() as session:
            job = await session.get(AudioJob, job_id)
            if job is None:
                return
            payload = job.payload if isinstance(job.payload, dict) else {}
            if job.job_type == "narration" and payload.get("narration_id"):
                narration = await session.get(
                    AudioNarration, uuid.UUID(str(payload["narration_id"]))
                )
                if narration is not None:
                    narration.status = "cancelled"
                    narration.last_error_code = "cancelled"
                    narration.updated_at = utcnow()
            if job.job_type == "cue" and payload.get("cue_id"):
                cue = await session.get(AudioCue, uuid.UUID(str(payload["cue_id"])))
                if cue is not None:
                    cue.status = "cancelled"
                    cue.last_error_code = "cancelled"
                    cue.updated_at = utcnow()
            job.status = "cancelled"
            job.error_code = "cancelled"
            job.error_message = "Audio job was cancelled by an operator."
            job.completed_at = utcnow()
            job.heartbeat_at = utcnow()
            job.locked_until = None
            job.updated_at = utcnow()
            await session.commit()

    async def _finish_failed(self, claim: AudioJobClaim, exc: BaseException) -> None:
        category = getattr(exc, "category", type(exc).__name__)[:100]
        raw_message = str(exc).replace("\r", " ").replace("\n", " ")
        message = raw_message[:500]
        retryable = bool(getattr(exc, "retryable", False))
        now = utcnow()
        async with self.database.session_factory() as session:
            job = await session.get(AudioJob, claim.job_id)
            if job is None:
                return
            payload = job.payload if isinstance(job.payload, dict) else {}
            if job.job_type == "narration" and payload.get("narration_id"):
                narration = await session.get(
                    AudioNarration, uuid.UUID(str(payload["narration_id"]))
                )
                if narration is not None:
                    narration.status = "failed"
                    narration.last_error_code = category
                    narration.updated_at = now
            if job.job_type == "cue" and payload.get("cue_id"):
                cue = await session.get(AudioCue, uuid.UUID(str(payload["cue_id"])))
                if cue is not None:
                    cue.status = "failed"
                    cue.last_error_code = category
                    cue.updated_at = now
            job.error_code = category
            job.error_message = message
            job.heartbeat_at = now
            job.locked_until = None
            job.updated_at = now
            if retryable and job.attempts < job.max_attempts:
                delay = min(2 ** max(job.attempts - 1, 0), 60)
                job.status = "queued"
                job.scheduled_at = now + timedelta(seconds=delay)
            else:
                job.status = "failed"
                job.completed_at = now
                if job.job_type == "mix":
                    project = await session.get(AudioProject, job.audio_project_id)
                    if project is not None and project.status not in {"review", "approved"}:
                        project.status = "failed"
                        project.last_error = message
                        project.updated_at = now
            await session.commit()


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Phase 6 audio production worker.")
    parser.add_argument("--log-level", default=None)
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
    worker = AudioBackgroundWorker(database, settings)

    async def run() -> None:
        try:
            await worker.run_forever()
        finally:
            await database.dispose()

    asyncio.run(run())


if __name__ == "__main__":
    main()

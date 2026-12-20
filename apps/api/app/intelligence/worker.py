from __future__ import annotations

import argparse
import asyncio
import logging
import os
import uuid
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from redis.asyncio import Redis
from sqlalchemy import and_, func, or_, select, update

from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.database.engine import Database
from app.intelligence.service import IntelligenceService
from app.models import (
    DiscoveryRun,
    IntelligenceJob,
    ResearchDossier,
    ResearchRun,
    ScriptProject,
    ScriptRun,
)
from app.services.activity import ActivityService
from app.services.llm.registry import build_provider_registry
from app.services.llm.retry import LLMRouter

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class JobClaim:
    job_id: uuid.UUID
    job_type: str
    run_id: uuid.UUID | None
    research_dossier_id: uuid.UUID | None
    script_project_id: uuid.UUID | None
    payload: dict[str, Any]
    attempt_count: int
    max_attempts: int


class IntelligenceWorker:
    """DB-leased worker for durable discovery and scheduled competitor refresh jobs."""

    def __init__(self, service: IntelligenceService, *, worker_id: str | None = None) -> None:
        self.service = service
        self.database = service.database
        self.settings = service.settings
        self.worker_id = (worker_id or f"intelligence-{os.getpid()}-{uuid.uuid4().hex[:10]}")[:120]
        self._last_retention_sweep = 0.0
        self._stopping = asyncio.Event()

    def stop(self) -> None:
        self._stopping.set()

    async def run_once(self) -> bool:
        await self.service.bootstrap()
        try:
            await self.service.schedule_due_jobs()
        except Exception as exc:
            logger.warning(
                "intelligence_schedule_tick_failed",
                extra={"exception_type": type(exc).__name__},
            )
        now_monotonic = asyncio.get_running_loop().time()
        if now_monotonic - self._last_retention_sweep >= 60:
            try:
                await self.service.sweep_retention()
            except Exception as exc:
                logger.warning(
                    "intelligence_retention_sweep_failed",
                    extra={"exception_type": type(exc).__name__},
                )
            self._last_retention_sweep = now_monotonic
        claim = await self._claim_job()
        if claim is None:
            return False
        heartbeat = asyncio.create_task(self._heartbeat(claim), name=f"lease-{claim.job_id}")
        try:
            await self._process(claim)
        except asyncio.CancelledError:
            await self._fail_or_retry(
                claim, "worker_cancelled", "The worker was stopped during execution."
            )
            raise
        except Exception as exc:
            category = str(getattr(exc, "category", "workflow_error"))[:80]
            # A refusal (ScriptConflict) fails the same way every time: say why once
            # instead of retrying it and hiding the reason behind a generic message.
            final = getattr(exc, "retryable", True) is False
            await self._fail_or_retry(
                claim,
                category,
                str(exc)[:500]
                if final
                else "The intelligence job failed; consult structured logs.",
                retry=not final,
            )
            logger.error(
                "intelligence_job_failed",
                extra={
                    "job_id": str(claim.job_id),
                    "run_id": str(claim.run_id) if claim.run_id else None,
                    "job_type": claim.job_type,
                    "attempt_count": claim.attempt_count,
                    "exception_type": type(exc).__name__,
                },
            )
        else:
            await self._complete(claim)
        finally:
            heartbeat.cancel()
            with suppress(asyncio.CancelledError):
                await heartbeat
        return True

    async def run_forever(self) -> None:
        await self.service.bootstrap()
        while not self._stopping.is_set():
            try:
                found = await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.error(
                    "intelligence_worker_iteration_failed",
                    extra={"exception_type": type(exc).__name__},
                )
                found = False
            if not found:
                with suppress(TimeoutError):
                    await asyncio.wait_for(
                        self._stopping.wait(),
                        timeout=self.settings.intelligence_worker_poll_seconds,
                    )

    async def _claim_job(self) -> JobClaim | None:
        now = datetime.now(UTC)
        lease_until = now + timedelta(seconds=self.settings.intelligence_worker_lease_seconds)
        ready = or_(
            and_(
                IntelligenceJob.status.in_(["queued", "retrying"]),
                IntelligenceJob.available_at <= now,
            ),
            and_(
                IntelligenceJob.status == "running",
                IntelligenceJob.lease_until.is_not(None),
                IntelligenceJob.lease_until <= now,
            ),
        )
        async with self.database.session_factory() as session:
            candidate_id = await session.scalar(
                select(IntelligenceJob.id)
                .where(ready)
                .order_by(IntelligenceJob.available_at, IntelligenceJob.created_at)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if candidate_id is None:
                return None
            result = await session.execute(
                update(IntelligenceJob)
                .where(IntelligenceJob.id == candidate_id, ready)
                .values(
                    status="running",
                    attempt_count=IntelligenceJob.attempt_count + 1,
                    locked_by=self.worker_id,
                    lease_until=lease_until,
                    started_at=func.coalesce(IntelligenceJob.started_at, now),
                    updated_at=now,
                    error_category=None,
                    error_message=None,
                )
                .returning(IntelligenceJob.id)
            )
            claimed_id = result.scalar_one_or_none()
            if claimed_id is None:
                await session.rollback()
                return None
            job = await session.get(IntelligenceJob, claimed_id)
            if job is None:
                await session.rollback()
                return None
            if job.run_id is not None:
                run = await session.get(DiscoveryRun, job.run_id)
                if run is not None:
                    if run.status in {"cancelled", "cancelling"}:
                        job.status = "cancelled"
                        job.completed_at = now
                        job.lease_until = None
                        job.locked_by = None
                        run.status = "cancelled"
                        run.current_node = "cancelled"
                        run.completed_at = now
                        run.lease_until = None
                        await session.commit()
                        return None
                    run.status = "running"
                    run.attempt_count = job.attempt_count
                    run.max_attempts = job.max_attempts
                    run.started_at = run.started_at or now
                    run.lease_until = lease_until
            if job.research_dossier_id is not None:
                dossier = await session.get(ResearchDossier, job.research_dossier_id)
                if dossier is None or dossier.status in {"cancelled", "rejected", "reviewed"}:
                    job.status = "cancelled"
                    job.completed_at = now
                    job.lease_until = None
                    job.locked_by = None
                    await session.commit()
                    return None
                if dossier.status == "paused":
                    job.status = "cancelled"
                    job.completed_at = now
                    job.lease_until = None
                    job.locked_by = None
                    await session.commit()
                    return None
                dossier.status = "running"
                dossier.current_node = dossier.current_node or "initialize"
                dossier.updated_at = now
                if dossier.latest_run_id is not None:
                    research_run = await session.get(ResearchRun, dossier.latest_run_id)
                    if research_run is not None:
                        research_run.status = "running"
                        research_run.attempt_count = job.attempt_count
                        research_run.started_at = research_run.started_at or now
                        research_run.completed_at = None
            if job.script_project_id is not None:
                project = await session.get(ScriptProject, job.script_project_id)
                if project is None or project.status in {
                    "cancelled",
                    "rejected",
                    "approved",
                    "paused",
                    "awaiting_story_approval",
                    "awaiting_final_approval",
                    "awaiting_research",
                }:
                    job.status = (
                        "cancelled"
                        if project is None
                        or project.status in {"cancelled", "rejected", "approved"}
                        else "completed"
                    )
                    job.completed_at = now
                    job.lease_until = None
                    job.locked_by = None
                    await session.commit()
                    return None
                if project.active_run_id is not None:
                    script_run = await session.get(ScriptRun, project.active_run_id)
                    if script_run is not None:
                        script_run.status = "running"
                        script_run.attempt_count = job.attempt_count
                        script_run.started_at = script_run.started_at or now
                        script_run.completed_at = None
            claim = JobClaim(
                job_id=job.id,
                job_type=job.job_type,
                run_id=job.run_id,
                research_dossier_id=job.research_dossier_id,
                script_project_id=job.script_project_id,
                payload=dict(job.payload or {}),
                attempt_count=job.attempt_count,
                max_attempts=job.max_attempts,
            )
            await session.commit()
            return claim

    async def _process(self, claim: JobClaim) -> None:
        if claim.job_type == "discovery":
            run_id = claim.run_id or uuid.UUID(str(claim.payload.get("run_id", "")))
            await self.service.workflow.execute(run_id)
            return
        if claim.job_type == "competitor_refresh":
            competitor_id = uuid.UUID(str(claim.payload["competitor_id"]))
            await self.service.competitors.refresh(competitor_id)
            return
        if claim.job_type == "research_dossier":
            dossier_id_value = claim.research_dossier_id or uuid.UUID(
                str(claim.payload["dossier_id"])
            )
            await self.service.research.workflow.execute(dossier_id_value)
            return
        if claim.job_type == "proposal_generate":
            candidate_id_value = claim.payload.get("candidate_id")
            candidate_id = uuid.UUID(str(candidate_id_value)) if candidate_id_value else None
            limit = int(claim.payload.get("limit", 5))
            await self.service.generate_proposals(
                candidate_id=candidate_id, limit=min(max(limit, 1), 20)
            )
            return
        if claim.job_type == "script_development":
            project_id = claim.script_project_id or uuid.UUID(str(claim.payload["project_id"]))
            await self.service.storytelling.workflow.execute(project_id)
            return
        raise ValueError(f"Unsupported intelligence job type: {claim.job_type}")

    async def _heartbeat(self, claim: JobClaim) -> None:
        delay = max(5, self.settings.intelligence_worker_lease_seconds // 3)
        while True:
            await asyncio.sleep(delay)
            now = datetime.now(UTC)
            lease_until = now + timedelta(seconds=self.settings.intelligence_worker_lease_seconds)
            async with self.database.session_factory() as session:
                heartbeat_job_id = await session.scalar(
                    update(IntelligenceJob)
                    .where(
                        IntelligenceJob.id == claim.job_id,
                        IntelligenceJob.status == "running",
                        IntelligenceJob.locked_by == self.worker_id,
                    )
                    .values(lease_until=lease_until, updated_at=now)
                    .returning(IntelligenceJob.id)
                )
                if heartbeat_job_id is None:
                    await session.rollback()
                    return
                if claim.run_id is not None:
                    await session.execute(
                        update(DiscoveryRun)
                        .where(
                            DiscoveryRun.id == claim.run_id,
                            DiscoveryRun.status.in_(["running", "cancelling"]),
                        )
                        .values(lease_until=lease_until)
                    )
                await session.commit()

    async def _complete(self, claim: JobClaim) -> None:
        now = datetime.now(UTC)
        async with self.database.session_factory() as session:
            job = await session.get(IntelligenceJob, claim.job_id)
            if job is None or job.locked_by != self.worker_id:
                return
            job.status = "completed"
            job.completed_at = now
            job.lease_until = None
            job.locked_by = None
            job.updated_at = now
            job.error_category = None
            job.error_message = None
            if claim.run_id is not None:
                run = await session.get(DiscoveryRun, claim.run_id)
                if run is not None and run.status == "cancelling":
                    run.status = "cancelled"
                    run.current_node = "cancelled"
                    run.completed_at = now
                    run.lease_until = None
                    job.status = "cancelled"
            if claim.research_dossier_id is not None:
                dossier = await session.get(ResearchDossier, claim.research_dossier_id)
                research_run = (
                    await session.get(ResearchRun, dossier.latest_run_id)
                    if dossier is not None and dossier.latest_run_id
                    else None
                )
                if dossier is None or dossier.status in {"cancelled", "rejected"}:
                    job.status = "cancelled"
                    job.completed_at = now
                    if research_run is not None:
                        research_run.status = "cancelled"
                        research_run.current_node = "cancelled"
                        research_run.completed_at = now
                elif dossier.status == "paused":
                    job.status = "completed"
                    if research_run is not None:
                        research_run.status = "paused"
                        research_run.completed_at = None
            if claim.script_project_id is not None:
                project = await session.get(ScriptProject, claim.script_project_id)
                script_run = (
                    await session.get(ScriptRun, project.active_run_id)
                    if project is not None and project.active_run_id
                    else None
                )
                if project is None or project.status in {"cancelled", "rejected"}:
                    job.status = "cancelled"
                    job.completed_at = now
                    if script_run is not None:
                        script_run.status = "cancelled"
                        script_run.current_node = "cancelled"
                        script_run.completed_at = now
                elif project.status == "paused" and script_run is not None:
                    script_run.status = "paused"
                    script_run.completed_at = None
            await session.commit()

    async def _fail_or_retry(
        self, claim: JobClaim, category: str, safe_message: str, *, retry: bool = True
    ) -> None:
        now = datetime.now(UTC)
        should_retry = retry and claim.attempt_count < claim.max_attempts
        delay_seconds = min(300, 2 ** min(claim.attempt_count, 8))
        async with self.database.session_factory() as session:
            job = await session.get(IntelligenceJob, claim.job_id)
            if job is None or job.locked_by != self.worker_id:
                return
            run = (
                await session.get(DiscoveryRun, claim.run_id) if claim.run_id is not None else None
            )
            research_dossier = (
                await session.get(ResearchDossier, claim.research_dossier_id)
                if claim.research_dossier_id is not None
                else None
            )
            script_project = (
                await session.get(ScriptProject, claim.script_project_id)
                if claim.script_project_id is not None
                else None
            )
            cancelled = (
                (run is not None and run.status in {"cancelled", "cancelling"})
                or (research_dossier is not None and research_dossier.status == "cancelled")
                or (
                    script_project is not None
                    and script_project.status in {"cancelled", "rejected", "approved"}
                )
            )
            job.status = "cancelled" if cancelled else "retrying" if should_retry else "failed"
            job.error_category = category[:80]
            job.error_message = safe_message[:500]
            job.lease_until = None
            job.locked_by = None
            job.available_at = now + timedelta(seconds=delay_seconds) if should_retry else now
            job.completed_at = now if cancelled or not should_retry else None
            job.updated_at = now
            if cancelled and run is not None:
                run.status = "cancelled"
                run.current_node = "cancelled"
                run.completed_at = now
                run.lease_until = None
            if (
                claim.run_id is not None
                and run is not None
                and not cancelled
                and run.status != "completed"
            ):
                run.status = "retrying" if should_retry else "failed"
                run.current_node = run.current_node or "failed"
                run.error_count += 1
                summary = dict(run.error_summary or {})
                errors = list(summary.get("errors", []))
                errors.append({"category": category[:80], "message": safe_message[:300]})
                summary["errors"] = errors[-10:]
                run.error_summary = summary
                run.lease_until = None
                if not should_retry:
                    run.completed_at = now
            if claim.research_dossier_id is not None:
                dossier = research_dossier
                research_run = (
                    await session.get(ResearchRun, dossier.latest_run_id)
                    if dossier is not None and dossier.latest_run_id
                    else None
                )
                if dossier is not None:
                    if cancelled:
                        dossier.status = "cancelled"
                        dossier.current_node = "cancelled"
                        dossier.updated_at = now
                    else:
                        dossier.status = "retrying" if should_retry else "failed"
                        dossier.current_node = dossier.current_node or "failed"
                        dossier.updated_at = now
                if research_run is not None:
                    research_run.status = (
                        "cancelled" if cancelled else "retrying" if should_retry else "failed"
                    )
                    research_run.current_node = dossier.current_node if dossier else "failed"
                    research_errors = dict(research_run.error_summary or {})
                    recent_errors = list(research_errors.get("errors", []))
                    recent_errors.append({"category": category[:80], "message": safe_message[:300]})
                    research_errors["errors"] = recent_errors[-10:]
                    research_run.error_summary = research_errors
                    if cancelled or not should_retry:
                        research_run.completed_at = now
            if claim.script_project_id is not None:
                project = script_project
                script_run = (
                    await session.get(ScriptRun, project.active_run_id)
                    if project is not None and project.active_run_id
                    else None
                )
                if project is not None and not cancelled:
                    project.status = "retrying" if should_retry else "failed"
                    project.error_summary = {
                        "category": category[:80],
                        "message": safe_message[:300],
                    }
                    project.updated_at = now
                if script_run is not None:
                    script_run.status = (
                        "cancelled" if cancelled else "retrying" if should_retry else "failed"
                    )
                    script_run.attempt_count = claim.attempt_count
                    script_errors = dict(script_run.error_summary or {})
                    recent_script_errors = list(script_errors.get("errors", []))
                    recent_script_errors.append(
                        {"category": category[:80], "message": safe_message[:300]}
                    )
                    script_errors["errors"] = recent_script_errors[-10:]
                    script_run.error_summary = script_errors
                    if cancelled or not should_retry:
                        script_run.completed_at = now
            await session.commit()


async def _serve(settings: Settings, *, once: bool) -> None:
    configure_logging(settings.log_level)
    database = Database(
        settings.database_url,
        pool_size=settings.database_pool_size,
        max_overflow=settings.database_max_overflow,
        pool_timeout=settings.database_pool_timeout_seconds,
    )
    redis = Redis.from_url(
        settings.redis_url,
        decode_responses=True,
        socket_connect_timeout=settings.redis_connect_timeout_seconds,
        socket_timeout=settings.redis_connect_timeout_seconds,
    )
    provider_registry = build_provider_registry(settings)
    activity = ActivityService(database)
    llm_router = LLMRouter(
        registry=provider_registry,
        max_retries=settings.llm_max_retries,
        retry_backoff_seconds=settings.llm_retry_backoff_seconds,
        attempt_recorder=activity.record_ai_attempt,
    )
    service = IntelligenceService(
        database,
        settings,
        redis_client=redis,
        llm_router=llm_router,
    )
    worker = IntelligenceWorker(service)
    try:
        if once:
            await worker.run_once()
        elif settings.intelligence_worker_enabled:
            await worker.run_forever()
        else:
            logger.info("intelligence_worker_disabled")
    finally:
        await service.close()
        await provider_registry.close()
        await redis.aclose()
        await database.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the durable Phase 2 intelligence worker.")
    parser.add_argument(
        "--once", action="store_true", help="Process at most one queued job and exit."
    )
    args = parser.parse_args()
    asyncio.run(_serve(get_settings(), once=args.once))


if __name__ == "__main__":
    main()

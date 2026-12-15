"""Persistent publishing worker (Agents 6/7/8 execution + Agent 9 monitoring).

Claims durable publication jobs with a lease, executes platform uploads, polls
processing status, honours the global pause, and never starts a second upload
for a publication that may already exist remotely.
"""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.models.publishing import (
    ApiUsageRecord,
    Publication,
    PublicationAttempt,
    PublishingAccount,
    PublishingPackage,
    UploadSession,
)
from app.services.publishing.accounts import AccountService
from app.services.publishing.media import build_signed_media_url, local_media_path
from app.services.publishing.monitoring import (
    AWAITING_CREATOR_COMPLETION,
    CANCELLED,
    MONITORED_STATES,
    PLATFORM_PROCESSING,
    PUBLISHED,
    REQUIRES_MANUAL_ACTION,
    UPLOAD_QUEUED,
    begin_attempt,
    finish_attempt,
    load_open_upload_session,
    record_failure,
    transition,
)
from app.services.publishing.notifications import notify
from app.services.publishing.providers.base import PublishRequest
from app.services.publishing.providers.instagram import InstagramProvider
from app.services.publishing.providers.tiktok import TikTokProvider
from app.services.publishing.providers.youtube import YouTubeProvider
from app.services.publishing.scheduling import due_publications, get_settings

logger = logging.getLogger(__name__)

PROVIDERS: dict[str, Any] = {
    "youtube": YouTubeProvider(),
    "instagram": InstagramProvider(),
    "tiktok": TikTokProvider(),
}


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None, microsecond=0)


class PublishingWorkerLoop:
    """Claims due publications with a lease and executes/monitors them."""

    def __init__(
        self,
        settings: Settings,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        worker_id: str | None = None,
        http: httpx.AsyncClient | None = None,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.worker_id = worker_id or f"publishing-{os.getpid()}-{uuid.uuid4().hex[:8]}"
        self._http = http
        self._stop = asyncio.Event()

    def stop(self) -> None:
        self._stop.set()

    async def _client(self) -> httpx.AsyncClient:
        if self._http is not None:
            return self._http
        return httpx.AsyncClient(timeout=60.0)

    async def run_forever(self) -> None:
        logger.info("Publishing worker %s started", self.worker_id)
        while not self._stop.is_set():
            try:
                claimed = await self.run_once()
            except Exception:  # noqa: BLE001 - worker never dies on one failure
                logger.exception("publishing worker iteration failed")
                claimed = False
            if not claimed:
                try:
                    await asyncio.wait_for(
                        self._stop.wait(),
                        timeout=float(self.settings.publishing_worker_poll_seconds),
                    )
                except TimeoutError:
                    continue
        logger.info("Publishing worker %s stopped", self.worker_id)

    async def run_once(self) -> bool:
        """One scheduling + execution + monitoring cycle. Returns work-done flag."""
        did_work = False
        async with self.session_factory() as session:
            settings_row = await get_settings(session)
            # 1) NEURO-side scheduler: due scheduled items → upload queue.
            if not settings_row.global_pause:
                for publication in await due_publications(session):
                    await transition(
                        session,
                        publication,
                        UPLOAD_QUEUED,
                        reason="scheduled time reached",
                        actor="scheduler",
                    )
                    publication.available_at = _utcnow()
                    did_work = True
            await session.commit()

        async with self.session_factory() as session:
            # 2) Claim one upload job (skipped while global pause is active).
            if not settings_row.global_pause:
                claimed_job = await self._claim(session)
                if claimed_job is not None:
                    await session.commit()
                    did_work = True
                    await self.execute_publish(claimed_job.id)

        async with self.session_factory() as session:
            # 3) Monitoring pass for in-flight remote operations.
            monitored = await self._due_for_poll(session)
            for publication in monitored:
                await self.poll_publication(publication.id)
                did_work = True
            await session.commit()
        return did_work

    # ------------------------------------------------------------------ claim
    async def _claim(self, session: AsyncSession) -> Publication | None:
        now = _utcnow()
        stmt = (
            select(Publication)
            .where(
                Publication.state == UPLOAD_QUEUED,
                Publication.cancel_requested.is_(False),
                Publication.paused.is_(False),
                or_(Publication.available_at.is_(None), Publication.available_at <= now),
                or_(
                    Publication.lease_until.is_(None),
                    Publication.lease_until < now,
                ),
            )
            .order_by(Publication.created_at)
            .limit(1)
        )
        publication = (await session.scalars(stmt)).first()
        if publication is None:
            return None
        publication.lease_until = now + timedelta(
            seconds=self.settings.publishing_worker_lease_seconds
        )
        publication.worker_id = self.worker_id
        return publication

    async def _due_for_poll(self, session: AsyncSession) -> list[Publication]:
        now = _utcnow()
        rows = (
            await session.scalars(
                select(Publication)
                .where(
                    Publication.state.in_(set(MONITORED_STATES)),
                    Publication.cancel_requested.is_(False),
                    or_(Publication.available_at.is_(None), Publication.available_at <= now),
                    or_(Publication.lease_until.is_(None), Publication.lease_until < now),
                )
                .order_by(Publication.updated_at)
                .limit(10)
            )
        ).all()
        for row in rows:
            row.lease_until = now + timedelta(seconds=self.settings.publishing_worker_lease_seconds)
            row.worker_id = self.worker_id
        return list(rows)

    # ---------------------------------------------------------------- execute
    async def execute_publish(self, publication_id: uuid.UUID) -> None:
        async with self.session_factory() as session:
            publication = await session.get(Publication, publication_id)
            if publication is None:
                return
            if publication.cancel_requested:
                await transition(session, publication, CANCELLED, reason="cancel requested")
                await session.commit()
                return
            settings_row = await get_settings(session)
            if settings_row.global_pause:
                # Release the job back to the queue without consuming an attempt.
                publication.lease_until = None
                publication.worker_id = None
                await session.commit()
                return
            package = await session.get(PublishingPackage, publication.package_id)
            account = await session.get(PublishingAccount, publication.account_id)
            if package is None or account is None:
                await record_failure(
                    session,
                    publication,
                    None,
                    ValueError("package or account missing"),
                )
                await session.commit()
                return

            # Duplicate guard: a remote id already exists → reconcile by polling.
            if publication.remote_id:
                await transition(
                    session,
                    publication,
                    PLATFORM_PROCESSING,
                    reason="remote id already recorded; reconciling instead of re-upload",
                )
                publication.available_at = _utcnow()
                publication.lease_until = None
                await session.commit()
                return

            attempt = await begin_attempt(session, publication)
            await session.commit()
            attempt_id = attempt.id

        try:
            async with self.session_factory() as session:
                publication = await session.get(Publication, publication_id)
                package = await session.get(PublishingPackage, publication.package_id)  # type: ignore[union-attr]
                account = await session.get(PublishingAccount, publication.account_id)  # type: ignore[union-attr]
                assert publication is not None and package is not None and account is not None
                accounts = AccountService(self.settings, session)
                tokens = await accounts.ensure_fresh_token(account, await self._client())
                request = self._build_request(publication, package, tokens)
                provider = PROVIDERS[publication.platform]
                result = await provider.publish(request, tokens, await self._client())
                attempt_row = await session.get(PublicationAttempt, attempt_id)
                await finish_attempt(
                    session,
                    attempt_row,  # type: ignore[arg-type]
                    publication,
                    state=result.state,
                    remote_id=result.remote_id,
                    remote_url=result.remote_url,
                    response_summary={
                        "provider_status": result.provider_status,
                        "message": result.message,
                        **({"raw": result.raw} if result.raw else {}),
                    },
                )
                if result.session_ref:
                    session.add(
                        UploadSession(
                            id=uuid.uuid4(),
                            publication_id=publication.id,
                            platform=publication.platform,
                            kind=result.session_kind or "publish",
                            remote_ref=result.session_ref,
                            status="open",
                            idempotency_key=f"{publication.id}:{result.session_kind or 'publish'}",
                            extra={"provider_status": result.provider_status or ""},
                            expires_at=_utcnow()
                            + timedelta(seconds=self.settings.publishing_media_url_ttl_seconds),
                        )
                    )
                account.last_success_at = _utcnow()
                publication.lease_until = None
                publication.worker_id = None
                publication.last_error = None
                publication.last_error_code = None
                # Next remote-state poll.
                publication.available_at = _utcnow() + timedelta(
                    seconds=self.settings.publishing_status_poll_seconds
                )
                session.add(
                    ApiUsageRecord(
                        platform=publication.platform,
                        account_id=account.id,
                        endpoint="publish",
                        outcome="accepted",
                        quota_cost=1.0,
                        detail=result.provider_status or "",
                    )
                )
                if result.state == AWAITING_CREATOR_COMPLETION:
                    await notify(
                        session,
                        kind="creator_action_required",
                        severity="warning",
                        title="TikTok draft awaiting creator completion",
                        body=result.message,
                        dedupe_key=f"{publication.id}:awaiting-creator",
                        publication_id=publication.id,
                        account_id=account.id,
                    )
                await session.commit()
        except Exception as exc:  # noqa: BLE001 - classified below
            async with self.session_factory() as session:
                publication = await session.get(Publication, publication_id)
                if publication is None:
                    return
                attempt_row = await session.get(PublicationAttempt, attempt_id)
                target = await record_failure(session, publication, attempt_row, exc)
                publication.lease_until = None
                publication.worker_id = None
                # Exponential backoff for queued retries.
                if target == UPLOAD_QUEUED:
                    publication.available_at = _utcnow() + timedelta(
                        seconds=5 * max(1, publication.attempts)
                    )
                else:
                    publication.available_at = None
                    await notify(
                        session,
                        kind="publish_failed",
                        severity="error" if target == REQUIRES_MANUAL_ACTION else "warning",
                        title=f"Publishing failed on {publication.platform}",
                        body=str(getattr(exc, "message", exc))[:500],
                        dedupe_key=f"{publication.id}:fail:{publication.attempts}",
                        publication_id=publication.id,
                        account_id=publication.account_id,
                    )
                await session.commit()
            logger.warning(
                "publication %s failed: %s", publication_id, getattr(exc, "message", exc)
            )

    # ------------------------------------------------------------------ poll
    async def poll_publication(self, publication_id: uuid.UUID) -> None:
        async with self.session_factory() as session:
            publication = await session.get(Publication, publication_id)
            if publication is None or publication.state not in MONITORED_STATES:
                return
            upload = await load_open_upload_session(session, publication.id)
            account = await session.get(PublishingAccount, publication.account_id)
            if account is None:
                return
            accounts = AccountService(self.settings, session)
            try:
                tokens = await accounts.ensure_fresh_token(account, await self._client())
            except Exception as exc:  # noqa: BLE001 - auth problems are permanent
                publication.last_error = str(getattr(exc, "message", exc))[:500]
                publication.last_error_code = getattr(exc, "code", "invalid_credentials")
                await transition(
                    session, publication, REQUIRES_MANUAL_ACTION, reason="token refresh failed"
                )
                await notify(
                    session,
                    kind="authorization_error",
                    severity="error",
                    title=f"{publication.platform} authorization problem",
                    body=publication.last_error or "",
                    dedupe_key=f"{publication.id}:auth",
                    publication_id=publication.id,
                    account_id=account.id,
                )
                await session.commit()
                return

            ref = (upload.remote_ref if upload else None) or publication.remote_id
            if not ref:
                publication.available_at = _utcnow() + timedelta(
                    seconds=self.settings.publishing_status_poll_seconds
                )
                await session.commit()
                return
            provider = PROVIDERS[publication.platform]
            try:
                status = await provider.poll(
                    ref,
                    tokens,
                    await self._client(),
                    kind=upload.kind if upload else "",
                )
            except Exception as exc:  # noqa: BLE001
                publication.last_error = str(getattr(exc, "message", exc))[:500]
                publication.available_at = _utcnow() + timedelta(
                    seconds=self.settings.publishing_status_poll_seconds
                )
                await session.commit()
                return

            if status.state != publication.state:
                await transition(
                    session,
                    publication,
                    status.state,
                    reason=status.message or status.provider_status,
                )
            if status.remote_id:
                publication.remote_id = status.remote_id
            if status.remote_url:
                publication.remote_url = status.remote_url
            if status.state == PUBLISHED:
                if upload is not None:
                    upload.status = "completed"
                publication.available_at = None
                publication.lease_until = None
                await notify(
                    session,
                    kind="published",
                    severity="success",
                    title=f"Published on {publication.platform}",
                    body=status.message or "",
                    dedupe_key=f"{publication.id}:published",
                    publication_id=publication.id,
                    account_id=account.id,
                )
            elif status.state == "FAILED":
                if upload is not None:
                    upload.status = "failed"
                publication.last_error = status.message
                publication.last_error_code = "platform_processing_failed"
                await transition(session, publication, "FAILED", reason=status.message)
                await notify(
                    session,
                    kind="publish_failed",
                    severity="error",
                    title=f"{publication.platform} processing failed",
                    body=status.message,
                    dedupe_key=f"{publication.id}:processing-failed",
                    publication_id=publication.id,
                    account_id=account.id,
                )
                publication.available_at = None
            else:
                publication.available_at = _utcnow() + timedelta(
                    seconds=self.settings.publishing_status_poll_seconds
                )
            publication.lease_until = None
            publication.worker_id = None
            await session.commit()

    # ---------------------------------------------------------------- helpers
    def _build_request(
        self,
        publication: Publication,
        package: PublishingPackage,
        tokens: dict[str, Any],
    ) -> PublishRequest:
        media_path = local_media_path(self.settings, package.media_storage_key)
        meta = dict(publication.platform_metadata or {})
        disclosures = dict(publication.disclosures or {})
        media_url: str | None = None
        if publication.platform == "instagram":
            media_url = build_signed_media_url(self.settings, package.media_storage_key)
            meta["ig_user_id"] = str(tokens.get("platform_user_id") or "")
        # TikTok defaults to FILE_UPLOAD (PULL_FROM_URL requires verified domain
        # ownership in the TikTok developer portal).
        scheduled = None
        if publication.scheduled_at is not None and publication.platform == "youtube":
            scheduled = publication.scheduled_at
        subtitle_paths: list[Path] = []
        for key in (package.subtitle_storage_keys or {}).values():
            if not isinstance(key, str) or not key:
                continue
            try:
                subtitle_paths.append(local_media_path(self.settings, key))
            except FileNotFoundError:
                logger.warning("subtitle %s not found; skipping caption upload", key)
        return PublishRequest(
            publication_id=str(publication.id),
            platform=publication.platform,
            title=str(meta.get("title") or meta.get("caption") or package.title),
            description=str(
                meta.get("description")
                or meta.get("caption")
                or meta.get("title")
                or package.description
            ),
            privacy=publication.privacy,
            media_path=Path(media_path),
            scheduled_at=scheduled,
            cover_path=None,
            media_url=media_url,
            disclosures=disclosures,
            metadata=meta,
            consent_confirmed=bool(
                (package.disclosures or {}).get("commercial_confirmed")
                or not disclosures.get("paid_partnership")
            ),
            subtitle_paths=subtitle_paths,
        )

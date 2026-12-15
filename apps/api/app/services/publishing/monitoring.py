"""Publication state machine, retry policy, and duplicate prevention (Agent 9)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.publishing import (
    Publication,
    PublicationAttempt,
    PublicationStateHistory,
    UploadSession,
)
from app.services.publishing.errors import (
    DuplicatePublication,
    PlatformApiError,
    PublishingError,
    classify_error_code,
)

# Canonical states (platform mapping happens in providers).
DRAFT = "DRAFT"
READY_FOR_REVIEW = "READY_FOR_REVIEW"
BLOCKED = "BLOCKED"
APPROVED = "APPROVED"
SCHEDULED_IN_NEURO = "SCHEDULED_IN_NEURO"
UPLOAD_QUEUED = "UPLOAD_QUEUED"
UPLOADING = "UPLOADING"
UPLOADED_TO_PLATFORM = "UPLOADED_TO_PLATFORM"
PLATFORM_PROCESSING = "PLATFORM_PROCESSING"
AWAITING_CREATOR_COMPLETION = "AWAITING_CREATOR_COMPLETION"
SCHEDULED_BY_PLATFORM = "SCHEDULED_BY_PLATFORM"
PUBLISHED = "PUBLISHED"
FAILED = "FAILED"
REJECTED = "REJECTED"
CANCELLED = "CANCELLED"
REQUIRES_MANUAL_ACTION = "REQUIRES_MANUAL_ACTION"

TERMINAL_STATES = frozenset({PUBLISHED, REJECTED, CANCELLED, REQUIRES_MANUAL_ACTION})
# States where a worker lease may execute the upload.
EXECUTABLE_STATES = frozenset({APPROVED, SCHEDULED_IN_NEURO, UPLOAD_QUEUED, FAILED})
# States where remote progress should be polled.
MONITORED_STATES = frozenset(
    {
        UPLOADING,
        UPLOADED_TO_PLATFORM,
        PLATFORM_PROCESSING,
        AWAITING_CREATOR_COMPLETION,
        SCHEDULED_BY_PLATFORM,
    }
)

ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    DRAFT: frozenset({READY_FOR_REVIEW, APPROVED, BLOCKED, CANCELLED}),
    READY_FOR_REVIEW: frozenset({APPROVED, REJECTED, BLOCKED, DRAFT, CANCELLED}),
    BLOCKED: frozenset({READY_FOR_REVIEW, DRAFT, CANCELLED}),
    APPROVED: frozenset({SCHEDULED_IN_NEURO, UPLOAD_QUEUED, CANCELLED, REJECTED}),
    SCHEDULED_IN_NEURO: frozenset({UPLOAD_QUEUED, APPROVED, CANCELLED, REJECTED, BLOCKED}),
    UPLOAD_QUEUED: frozenset({UPLOADING, PLATFORM_PROCESSING, CANCELLED, BLOCKED, FAILED}),
    UPLOADING: frozenset(
        {
            UPLOADED_TO_PLATFORM,
            PLATFORM_PROCESSING,
            AWAITING_CREATOR_COMPLETION,
            SCHEDULED_BY_PLATFORM,
            PUBLISHED,
            FAILED,
            REQUIRES_MANUAL_ACTION,
            UPLOAD_QUEUED,
        }
    ),
    UPLOADED_TO_PLATFORM: frozenset(
        {PLATFORM_PROCESSING, PUBLISHED, SCHEDULED_BY_PLATFORM, FAILED, AWAITING_CREATOR_COMPLETION}
    ),
    PLATFORM_PROCESSING: frozenset(
        {
            PUBLISHED,
            FAILED,
            SCHEDULED_BY_PLATFORM,
            REQUIRES_MANUAL_ACTION,
            AWAITING_CREATOR_COMPLETION,
        }
    ),
    AWAITING_CREATOR_COMPLETION: frozenset({PUBLISHED, FAILED, CANCELLED, REQUIRES_MANUAL_ACTION}),
    SCHEDULED_BY_PLATFORM: frozenset({PUBLISHED, PLATFORM_PROCESSING, FAILED, CANCELLED}),
    PUBLISHED: frozenset(),
    FAILED: frozenset(
        {UPLOAD_QUEUED, PLATFORM_PROCESSING, REQUIRES_MANUAL_ACTION, CANCELLED, REJECTED}
    ),
    REJECTED: frozenset(),
    CANCELLED: frozenset(),
    REQUIRES_MANUAL_ACTION: frozenset({READY_FOR_REVIEW, UPLOAD_QUEUED, CANCELLED}),
}


def can_transition(current: str, target: str) -> bool:
    if current == target:
        return True
    return target in ALLOWED_TRANSITIONS.get(current, frozenset())


async def transition(
    session: AsyncSession,
    publication: Publication,
    target: str,
    *,
    reason: str = "",
    actor: str = "system",
) -> None:
    """Apply a validated state transition with audit history."""
    current = publication.state
    if not can_transition(current, target):
        raise PublishingError(
            f"Invalid publication transition {current} -> {target}.",
            status_code=409,
            code="invalid_state_transition",
        )
    if current == target:
        return
    publication.state = target
    session.add(
        PublicationStateHistory(
            id=uuid.uuid4(),
            publication_id=publication.id,
            from_state=current,
            to_state=target,
            reason=reason[:500],
            actor=actor,
        )
    )


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


async def begin_attempt(
    session: AsyncSession, publication: Publication, *, operation: str = "upload"
) -> PublicationAttempt:
    """Open a new attempt row and move the publication into UPLOADING."""
    attempt = PublicationAttempt(
        id=uuid.uuid4(),
        publication_id=publication.id,
        attempt_no=publication.attempts + 1,
        state=UPLOADING,
        operation=operation,
    )
    publication.attempts += 1
    session.add(attempt)
    await transition(session, publication, UPLOADING, reason=f"attempt {publication.attempts}")
    return attempt


async def finish_attempt(
    session: AsyncSession,
    attempt: PublicationAttempt,
    publication: Publication,
    *,
    state: str,
    remote_id: str | None = None,
    remote_url: str | None = None,
    error_code: str | None = None,
    error_message: str | None = None,
    retryable: bool = False,
    response_summary: dict[str, Any] | None = None,
) -> None:
    attempt.state = state
    attempt.finished_at = _utcnow()
    attempt.remote_id = remote_id
    attempt.remote_url = remote_url
    attempt.error_code = error_code
    attempt.error_message = (error_message or "")[:2000] or None
    attempt.retryable = retryable
    if response_summary:
        attempt.response_summary = response_summary
    if remote_id:
        publication.remote_id = remote_id
    if remote_url:
        publication.remote_url = remote_url
    await transition(
        session,
        publication,
        state,
        reason=error_message or f"attempt {attempt.attempt_no} -> {state}",
    )


async def record_failure(
    session: AsyncSession,
    publication: Publication,
    attempt: PublicationAttempt | None,
    exc: Exception,
) -> str:
    """Classify a failure; returns the resulting publication state."""
    if isinstance(exc, PlatformApiError):
        code, retryable, message = exc.code, exc.retryable, exc.message
    elif isinstance(exc, PublishingError):
        code, retryable, message = exc.code, getattr(exc, "retryable", False), exc.message
    else:
        code, message = "server_error", str(exc)[:500]
        retryable = classify_error_code(code)

    publication.last_error = message[:2000]
    publication.last_error_code = code

    # Duplicate guard: if we may already have a remote publication, reconcile
    # instead of blindly retrying (never create a second post).
    if publication.remote_id and code in {"timeout", "network_error", "server_error"}:
        if attempt is not None:
            await finish_attempt(
                session,
                attempt,
                publication,
                state=PLATFORM_PROCESSING,
                remote_id=publication.remote_id,
                remote_url=publication.remote_url,
                error_code="reconcile_required",
                error_message="Timeout after possible remote acceptance; reconciling remote state.",
                retryable=True,
            )
        return PLATFORM_PROCESSING

    will_retry = (
        retryable
        and not publication.cancel_requested
        and publication.attempts < publication.max_attempts
    )
    target = UPLOAD_QUEUED if will_retry else (REQUIRES_MANUAL_ACTION if not retryable else FAILED)
    if attempt is not None:
        await finish_attempt(
            session,
            attempt,
            publication,
            state=target,
            error_code=code,
            error_message=message,
            retryable=retryable,
        )
    else:
        publication.state = target
    return target


async def assert_no_duplicate(
    session: AsyncSession,
    *,
    package_id: uuid.UUID,
    account_id: uuid.UUID,
    platform: str,
    exclude_id: uuid.UUID | None = None,
) -> None:
    """Block a second live publication of the same package to the same account."""
    stmt = select(Publication).where(
        Publication.package_id == package_id,
        Publication.account_id == account_id,
        Publication.platform == platform,
        Publication.state.not_in({REJECTED, CANCELLED, FAILED}),
    )
    if exclude_id is not None:
        stmt = stmt.where(Publication.id != exclude_id)
    existing = (await session.scalars(stmt)).first()
    if existing is not None:
        raise DuplicatePublication(
            f"A publication for this content already exists on {platform} "
            f"for the selected account (state {existing.state})."
        )


async def find_reconciliation_target(
    session: AsyncSession, *, idempotency_key: str
) -> Publication | None:
    return (
        await session.scalars(
            select(Publication).where(Publication.idempotency_key == idempotency_key)
        )
    ).first()


async def load_open_upload_session(
    session: AsyncSession, publication_id: uuid.UUID
) -> UploadSession | None:
    return (
        await session.scalars(
            select(UploadSession)
            .where(
                UploadSession.publication_id == publication_id,
                UploadSession.status.in_({"open", "in_progress"}),
            )
            .order_by(UploadSession.created_at.desc())
        )
    ).first()

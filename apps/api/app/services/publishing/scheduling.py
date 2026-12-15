"""Publishing Calendar and Scheduling Agent (Agent 5).

Internal scheduling is durable and database-backed (never an in-memory timer).
Timestamps are stored in UTC; the user's IANA timezone is stored separately
(default Africa/Nairobi) and only used for display/conversion. Platform-native
scheduling (YouTube publishAt) is distinguished from NEURO-side scheduling.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.publishing import (
    Publication,
    PublishingAccount,
    PublishingSettings,
)
from app.services.publishing.errors import PublishingError
from app.services.publishing.monitoring import (
    APPROVED,
    SCHEDULED_IN_NEURO,
    UPLOAD_QUEUED,
    can_transition,
)

DEFAULT_TZ = "Africa/Nairobi"


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None, microsecond=0)


def validate_timezone(tz_name: str) -> str:
    """Raise PublishingError for unknown IANA identifiers; return the name."""
    _tz(tz_name)
    return tz_name


def local_to_utc(local_dt: datetime, tz_name: str) -> datetime:
    """Convert a naive local wall time to naive UTC (DST-aware via zoneinfo)."""
    tz = _tz(tz_name)
    aware = local_dt.replace(tzinfo=tz)
    return aware.astimezone(UTC).replace(tzinfo=None)


def utc_to_local(utc_dt: datetime, tz_name: str) -> datetime:
    tz = _tz(tz_name)
    return utc_dt.replace(tzinfo=UTC).astimezone(tz).replace(tzinfo=None)


def _tz(tz_name: str) -> ZoneInfo:
    try:
        return ZoneInfo(tz_name or DEFAULT_TZ)
    except Exception as exc:  # noqa: BLE001 - unknown tz identifier
        raise PublishingError(
            f"Unknown timezone {tz_name!r}; use an IANA identifier like 'Africa/Nairobi'.",
            status_code=400,
            code="invalid_timezone",
        ) from exc


async def get_settings(session: AsyncSession) -> PublishingSettings:
    row = await session.get(PublishingSettings, 1)
    if row is None:
        row = PublishingSettings(id=1)
        session.add(row)
        await session.flush()
    return row


async def schedule_publication(
    session: AsyncSession,
    publication: Publication,
    *,
    scheduled_local: datetime | None,
    timezone_name: str | None,
    actor: str = "user",
) -> None:
    """Move an approved publication into SCHEDULED_IN_NEURO (UTC stored)."""
    tz_name = timezone_name or publication.timezone or DEFAULT_TZ
    if scheduled_local is None:
        raise PublishingError(
            "A local scheduled time is required.",
            status_code=400,
            code="schedule_time_required",
        )
    if scheduled_local.tzinfo is not None:
        raise PublishingError(
            "Scheduled time must be a naive local wall time plus the timezone field.",
            status_code=400,
            code="invalid_schedule_time",
        )
    utc_dt = local_to_utc(scheduled_local, tz_name)
    if utc_dt <= utcnow():
        raise PublishingError(
            "Scheduled publication time must be in the future.",
            status_code=400,
            code="schedule_in_past",
        )
    if not can_transition(publication.state, SCHEDULED_IN_NEURO):
        raise PublishingError(
            f"Publication in state {publication.state} cannot be scheduled.",
            status_code=409,
            code="invalid_state_transition",
        )
    # Duplicate/conflicting schedule guard: same account+content near-in time.
    window_start = utc_dt - timedelta(minutes=15)
    window_end = utc_dt + timedelta(minutes=15)
    conflict = (
        await session.scalars(
            select(Publication).where(
                Publication.account_id == publication.account_id,
                Publication.state.in_({SCHEDULED_IN_NEURO, UPLOAD_QUEUED}),
                Publication.scheduled_at >= window_start,
                Publication.scheduled_at <= window_end,
                Publication.id != publication.id,
            )
        )
    ).first()
    if conflict is not None:
        raise PublishingError(
            "Another publication for this account is already scheduled within "
            "15 minutes of the requested time.",
            status_code=409,
            code="schedule_conflict",
        )
    publication.scheduled_at = utc_dt
    publication.timezone = tz_name
    publication.state = SCHEDULED_IN_NEURO
    publication.available_at = utc_dt
    from app.models.publishing import PublicationStateHistory

    session.add(
        PublicationStateHistory(
            id=uuid.uuid4(),
            publication_id=publication.id,
            from_state=APPROVED,
            to_state=SCHEDULED_IN_NEURO,
            reason=f"scheduled for {utc_dt.isoformat()}Z ({tz_name} display)",
            actor=actor,
        )
    )


async def due_publications(
    session: AsyncSession, *, now: datetime | None = None
) -> list[Publication]:
    """Publications whose scheduled time arrived (NEURO-side scheduler)."""
    now = now or utcnow()
    rows = (
        await session.scalars(
            select(Publication)
            .where(
                Publication.state == SCHEDULED_IN_NEURO,
                Publication.cancel_requested.is_(False),
                Publication.paused.is_(False),
                Publication.available_at <= now,
            )
            .order_by(Publication.scheduled_at)
        )
    ).all()
    return list(rows)


async def count_published_last_24h(session: AsyncSession, account_id: uuid.UUID) -> int:
    cutoff = utcnow() - timedelta(hours=24)
    rows = (
        await session.scalars(
            select(Publication).where(
                Publication.account_id == account_id,
                Publication.state == "PUBLISHED",
                Publication.updated_at >= cutoff,
            )
        )
    ).all()
    return len(rows)


async def validate_frequency(
    session: AsyncSession, account: PublishingAccount, settings_row: PublishingSettings
) -> None:
    """Enforce per-account daily caps before queueing new publications."""
    if account.automation_enabled and account.automation_config:
        cap = float(account.automation_config.get("max_per_day") or 0)
        if cap > 0:
            used = await count_published_last_24h(session, account.id)
            if used >= cap:
                raise PublishingError(
                    f"Account automation limit reached ({int(cap)} posts/24h).",
                    status_code=429,
                    code="frequency_limit_reached",
                )


def calendar_window(start: date, end: date, tz_name: str) -> tuple[datetime, datetime]:
    """Inclusive local day range as UTC bounds for calendar queries."""
    local_start = datetime.combine(start, time.min)
    local_end = datetime.combine(end + timedelta(days=1), time.min) - timedelta(seconds=1)
    return local_to_utc(local_start, tz_name), local_to_utc(local_end, tz_name)

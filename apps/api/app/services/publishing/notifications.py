"""Publishing notifications with deduplication (no duplicate poll spam)."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.publishing import PublishingNotification


async def notify(
    session: AsyncSession,
    *,
    kind: str,
    title: str,
    body: str = "",
    severity: str = "info",
    dedupe_key: str,
    publication_id: uuid.UUID | None = None,
    account_id: uuid.UUID | None = None,
) -> PublishingNotification | None:
    """Insert a notification once per dedupe_key; later calls are no-ops."""
    existing = (
        await session.scalars(
            select(PublishingNotification).where(PublishingNotification.dedupe_key == dedupe_key)
        )
    ).first()
    if existing is not None:
        return None
    row = PublishingNotification(
        id=uuid.uuid4(),
        kind=kind,
        severity=severity,
        title=title[:300],
        body=body[:4000],
        publication_id=publication_id,
        account_id=account_id,
        dedupe_key=dedupe_key[:200],
    )
    session.add(row)
    return row


def notification_payload(row: PublishingNotification) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "kind": row.kind,
        "severity": row.severity,
        "title": row.title,
        "body": row.body,
        "publication_id": str(row.publication_id) if row.publication_id else None,
        "account_id": str(row.account_id) if row.account_id else None,
        "read": row.read_at is not None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }

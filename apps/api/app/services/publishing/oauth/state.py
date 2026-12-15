"""OAuth state session management (CSRF/replay protection)."""

from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.publishing import OauthSession
from app.services.publishing.errors import OAuthError

OAUTH_STATE_TTL_MINUTES = 10


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


async def create_oauth_session(
    session: AsyncSession,
    *,
    platform: str,
    redirect_uri: str,
    scopes: list[str],
    account_id: uuid.UUID | None = None,
    pkce: bool = False,
) -> tuple[str, str | None]:
    """Persist a one-time state; returns (state, code_verifier)."""
    state = secrets.token_urlsafe(32)
    verifier: str | None = None
    if pkce:
        verifier = secrets.token_urlsafe(64)
    row = OauthSession(
        id=uuid.uuid4(),
        platform=platform,
        state=state,
        redirect_uri=redirect_uri,
        code_verifier=verifier,
        scopes=scopes,
        account_id=account_id,
        expires_at=_utcnow() + timedelta(minutes=OAUTH_STATE_TTL_MINUTES),
    )
    session.add(row)
    await session.flush()
    return state, verifier


async def consume_oauth_session(
    session: AsyncSession,
    *,
    state: str,
    platform: str,
) -> OauthSession:
    """Validate and burn a state value (single use, replay-safe)."""
    if not state:
        raise OAuthError("Missing OAuth state.", code="oauth_state_missing")
    row = (
        await session.scalars(
            select(OauthSession).where(
                OauthSession.state == state, OauthSession.platform == platform
            )
        )
    ).first()
    if row is None:
        raise OAuthError("Unknown OAuth state.", code="oauth_state_unknown", status_code=400)
    if row.used_at is not None:
        raise OAuthError("OAuth state already used.", code="oauth_state_replayed", status_code=400)
    if row.expires_at.replace(tzinfo=UTC) < datetime.now(UTC):
        raise OAuthError("OAuth state expired.", code="oauth_state_expired", status_code=400)
    row.used_at = _utcnow()
    await session.flush()
    return row

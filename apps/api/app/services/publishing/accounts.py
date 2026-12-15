"""Account Connection and Authorization Agent (Agent 2).

Owns OAuth initiation/callback, encrypted token storage, refresh, connection
status classification, and disconnect/revoke. Tokens never leave this module
in plaintext: routes receive only status projections.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.models.publishing import PublishingAccount, PublishingEvent
from app.services.publishing.crypto import TokenCipher
from app.services.publishing.errors import OAuthError, PublishingError
from app.services.publishing.oauth import google, instagram, tiktok
from app.services.publishing.oauth.state import consume_oauth_session, create_oauth_session

PLATFORMS = ("youtube", "instagram", "tiktok")

# Connection status vocabulary (a connected account != publishing approved).
STATUS_CONNECTED = "connected"
STATUS_AUTHENTICATED = "authenticated"
STATUS_MISSING_PERMISSIONS = "missing_permissions"
STATUS_PUBLISHING_PENDING = "publishing_access_pending"
STATUS_REVIEW_REQUIRED = "application_review_required"
STATUS_UNAUTHORIZED = "unauthorized"
STATUS_EXPIRED = "expired"
STATUS_REVOKED = "revoked"
STATUS_ERROR = "error"

REQUIRED_SCOPES: dict[str, list[str]] = {
    "youtube": google.required_scopes(),
    "instagram": instagram.required_scopes(),
    "tiktok": tiktok.required_scopes(),
}


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def redirect_uri_for(settings: Settings, platform: str) -> str:
    base = settings.publishing_public_base_url.rstrip("/")
    if not base:
        raise PublishingError(
            "publishing_public_base_url must be configured for OAuth callbacks.",
            status_code=503,
            code="oauth_not_configured",
        )
    return f"{base}/api/v1/publishing/oauth/{platform}/callback"


def provider_for(platform: str) -> Any:
    if platform == "youtube":
        return google
    if platform == "instagram":
        return instagram
    if platform == "tiktok":
        return tiktok
    raise OAuthError(f"Unsupported platform {platform!r}.", code="unsupported_platform")


class AccountService:
    def __init__(self, settings: Settings, session: AsyncSession) -> None:
        self.settings = settings
        self.session = session
        self.cipher = TokenCipher(settings)

    # ------------------------------------------------------------ initiation
    async def begin_connect(
        self, platform: str, *, actor: str = "user", pkce: bool = False
    ) -> dict[str, str]:
        if platform not in PLATFORMS:
            raise OAuthError(f"Unsupported platform {platform!r}.", code="unsupported_platform")
        flow = provider_for(platform)
        redirect_uri = redirect_uri_for(self.settings, platform)
        scopes = REQUIRED_SCOPES[platform]
        state, verifier = await create_oauth_session(
            self.session,
            platform=platform,
            redirect_uri=redirect_uri,
            scopes=scopes,
            pkce=pkce or platform == "tiktok",
        )
        await self._audit("oauth.begin", platform=platform, actor=actor, payload={"scopes": scopes})
        url = flow.authorize_url(self.settings, state=state, redirect_uri=redirect_uri)
        await self.session.commit()
        return {"authorize_url": url, "state": state, "redirect_uri": redirect_uri}

    # ------------------------------------------------------------- callback
    async def complete_connect(
        self,
        platform: str,
        *,
        code: str,
        state: str,
        http: httpx.AsyncClient,
        actor: str = "user",
    ) -> PublishingAccount:
        if platform not in PLATFORMS:
            raise OAuthError(f"Unsupported platform {platform!r}.", code="unsupported_platform")
        flow = provider_for(platform)
        session_row = await consume_oauth_session(self.session, state=state, platform=platform)
        tokens = await flow.exchange_code(
            self.settings,
            code=code,
            redirect_uri=session_row.redirect_uri,
            http=http,
        )
        profile = await flow.fetch_profile(
            self.settings, access_token=str(tokens["access_token"]), http=http
        )
        scopes = self._parse_scopes(tokens.get("scope"), REQUIRED_SCOPES[platform])

        account = (
            await self.session.scalars(
                select(PublishingAccount).where(
                    PublishingAccount.platform == platform,
                    PublishingAccount.platform_account_id == profile["platform_account_id"],
                )
            )
        ).first()
        now = _utcnow()
        expires_at = (
            now + timedelta(seconds=int(tokens.get("expires_in") or 0))
            if tokens.get("expires_in")
            else None
        )
        if account is None:
            account = PublishingAccount(
                id=uuid.uuid4(),
                platform=platform,
                platform_account_id=profile["platform_account_id"],
                display_name=profile.get("display_name") or "",
                account_type=profile.get("account_type") or "",
                connected_at=now,
            )
            self.session.add(account)
        account.display_name = profile.get("display_name") or account.display_name
        account.account_type = profile.get("account_type") or account.account_type
        account.granted_scopes = scopes
        account.encrypted_token = self.cipher.seal(
            {
                "access_token": tokens.get("access_token") or "",
                "refresh_token": tokens.get("refresh_token") or "",
                "expires_in": int(tokens.get("expires_in") or 0),
                "open_id": tokens.get("open_id") or "",
                "platform_user_id": tokens.get("platform_user_id")
                or profile.get("platform_account_id")
                or "",
            }
        )
        account.token_expires_at = expires_at
        account.token_status = self._classify_status(account, scopes)
        account.refresh_state = "refreshable" if tokens.get("refresh_token") else "none"
        account.revocation_state = "active"
        account.last_error = None
        account.account_metadata = {
            **(account.account_metadata or {}),
            "thumbnail": profile.get("thumbnail") or "",
            "scopes_requested": REQUIRED_SCOPES[platform],
        }
        await self.session.flush()
        await self._audit(
            "oauth.connected",
            platform=platform,
            actor=actor,
            account_id=account.id,
            payload={"scopes": scopes, "status": account.token_status},
        )
        await self.session.commit()
        return account

    # --------------------------------------------------------------- tokens
    async def tokens_for(self, account: PublishingAccount) -> dict[str, Any]:
        """Decrypt tokens; raise when missing/revoked (routes never see plaintext)."""
        payload = self.cipher.open(account.encrypted_token)
        if not payload.get("access_token"):
            raise PublishingError(
                "Account has no stored access token.",
                status_code=409,
                code="invalid_credentials",
            )
        if account.revocation_state != "active":
            raise PublishingError(
                "Account authorization has been revoked.",
                status_code=409,
                code="token_revoked",
            )
        return payload

    async def ensure_fresh_token(
        self, account: PublishingAccount, http: httpx.AsyncClient
    ) -> dict[str, Any]:
        """Return a valid access token, refreshing when expired/near-expiry."""
        payload = await self.tokens_for(account)
        expires_at = account.token_expires_at
        near_expiry = expires_at is not None and expires_at <= _utcnow() + timedelta(minutes=2)
        if not near_expiry:
            return payload
        refresh_token = str(payload.get("refresh_token") or "")
        if not refresh_token:
            account.token_status = STATUS_EXPIRED
            await self.session.flush()
            raise PublishingError(
                "Access token expired and no refresh token is available.",
                status_code=409,
                code="token_expired",
            )
        flow = provider_for(account.platform)
        try:
            refreshed = await flow.refresh(self.settings, refresh_token=refresh_token, http=http)
        except OAuthError as exc:
            account.token_status = STATUS_REVOKED if "revok" in exc.code else STATUS_EXPIRED
            account.last_error = exc.message
            await self.session.flush()
            raise PublishingError(
                exc.message, status_code=409, code="token_refresh_failed"
            ) from exc
        payload = {**payload, **refreshed}
        account.encrypted_token = self.cipher.seal(payload)
        expires_in = int(refreshed.get("expires_in") or 0)
        account.token_expires_at = _utcnow() + timedelta(seconds=expires_in) if expires_in else None
        account.refresh_state = "refreshed"
        account.token_status = self._classify_status(account, list(account.granted_scopes or []))
        await self.session.flush()
        return payload

    # --------------------------------------------------------------- status
    async def status_projection(self, account: PublishingAccount) -> dict[str, Any]:
        missing = [
            scope
            for scope in REQUIRED_SCOPES[account.platform]
            if scope not in (account.granted_scopes or [])
        ]
        return {
            "id": str(account.id),
            "platform": account.platform,
            "platform_account_id": account.platform_account_id,
            "display_name": account.display_name,
            "account_type": account.account_type,
            "granted_scopes": list(account.granted_scopes or []),
            "missing_scopes": missing,
            "token_status": account.token_status,
            "token_expires_at": account.token_expires_at.isoformat()
            if account.token_expires_at
            else None,
            "refresh_state": account.refresh_state,
            "connected_at": account.connected_at.isoformat() if account.connected_at else None,
            "last_success_at": account.last_success_at.isoformat()
            if account.last_success_at
            else None,
            "last_error": account.last_error,
            "revocation_state": account.revocation_state,
            "is_default": bool(account.is_default),
            "automation_enabled": bool(account.automation_enabled),
            "publishing_eligible": self._eligible(account, missing),
            # NEVER expose encrypted_token or raw tokens.
        }

    async def test_connection(
        self, account: PublishingAccount, http: httpx.AsyncClient
    ) -> dict[str, Any]:
        """Live identity probe (read-only) — confirms the token still works."""
        flow = provider_for(account.platform)
        try:
            payload = await self.ensure_fresh_token(account, http)
            profile = await flow.fetch_profile(
                self.settings, access_token=str(payload["access_token"]), http=http
            )
        except (OAuthError, PublishingError) as exc:
            account.last_error = exc.message
            account.token_status = STATUS_ERROR
            await self.session.flush()
            return {"ok": False, "message": exc.message, "code": exc.code}
        account.last_success_at = _utcnow()
        account.last_error = None
        account.token_status = self._classify_status(account, list(account.granted_scopes or []))
        await self.session.flush()
        return {
            "ok": True,
            "message": "Connection verified.",
            "account": profile.get("display_name") or account.display_name,
            "status": account.token_status,
        }

    async def disconnect(self, account: PublishingAccount, *, revoke: bool = True) -> None:
        """Revoke where supported and drop the stored credentials."""
        if revoke:
            try:
                payload = self.cipher.open(account.encrypted_token)
                token = str(payload.get("access_token") or "")
                if token:
                    await self._revoke(account.platform, token)
            except Exception:  # noqa: BLE001 - revocation is best effort
                pass
        account.encrypted_token = None
        account.revocation_state = "revoked" if revoke else "disconnected"
        account.token_status = STATUS_REVOKED
        account.refresh_state = "revoked"
        await self.session.flush()
        await self._audit(
            "oauth.disconnected",
            platform=account.platform,
            account_id=account.id,
            payload={"revoked": revoke},
        )

    async def _revoke(self, platform: str, token: str) -> None:
        # Provider revocation endpoints (best effort, no token logging).
        url = {
            "youtube": "https://oauth2.googleapis.com/revoke",
            "instagram": None,  # Meta: user removes the app in account settings
            "tiktok": None,  # TikTok: revoke via user profile / token expiry
        }.get(platform)
        if not url:
            return
        async with httpx.AsyncClient(timeout=15.0) as http:
            await http.post(url, data={"token": token})

    # -------------------------------------------------------------- helpers
    @staticmethod
    def _parse_scopes(raw: Any, fallback: list[str]) -> list[str]:
        if isinstance(raw, str) and raw.strip():
            return sorted({s for s in raw.replace(",", " ").split() if s})
        if isinstance(raw, list) and raw:
            return sorted({str(s) for s in raw})
        return sorted(fallback)

    @staticmethod
    def _classify_status(account: PublishingAccount, scopes: list[str]) -> str:
        missing = [s for s in REQUIRED_SCOPES[account.platform] if s not in scopes]
        if missing:
            # Identity granted but publish scope absent → app review may be pending.
            if any("publish" in s or "upload" in s for s in missing):
                return STATUS_REVIEW_REQUIRED if len(scopes) <= 1 else STATUS_MISSING_PERMISSIONS
            return STATUS_MISSING_PERMISSIONS
        if account.revocation_state != "active":
            return STATUS_REVOKED
        return STATUS_AUTHENTICATED

    @staticmethod
    def _eligible(account: PublishingAccount, missing: list[str]) -> bool:
        return (
            not missing
            and account.token_status in {STATUS_CONNECTED, STATUS_AUTHENTICATED}
            and account.revocation_state == "active"
        )

    async def _audit(
        self,
        event_type: str,
        *,
        platform: str,
        actor: str = "system",
        account_id: uuid.UUID | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        self.session.add(
            PublishingEvent(
                id=uuid.uuid4(),
                event_type=event_type,
                account_id=account_id,
                actor=actor,
                payload={"platform": platform, **(payload or {})},
            )
        )

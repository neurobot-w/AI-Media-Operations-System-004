"""Publishing & Distribution API (Phase 9).

Admin-guarded by the global middleware; OAuth callbacks, platform webhooks,
and signed media URLs are explicitly exempted in `main.py` because external
platforms call them without admin headers — each carries its own credential
(state/PKCE, HMAC signature, expiring signature).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, cast

import httpx
from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.core.config import Settings
from app.core.security import error_payload
from app.models.publishing import (
    ApiUsageRecord,
    Publication,
    PublicationAttempt,
    PublicationStateHistory,
    PublishingAccount,
    PublishingEvent,
    PublishingNotification,
    PublishingPackage,
    PublishingPlatformProfile,
    PublishQueueItem,
)
from app.services.publishing import orchestration
from app.services.publishing.accounts import PLATFORMS, AccountService
from app.services.publishing.errors import OAuthError, PublishingError
from app.services.publishing.media import local_media_path, verify_signed_media_url
from app.services.publishing.monitoring import (
    CANCELLED,
    EXECUTABLE_STATES,
    FAILED,
    PUBLISHED,
    REJECTED,
    REQUIRES_MANUAL_ACTION,
    transition,
)
from app.services.publishing.notifications import notification_payload
from app.services.publishing.packaging import (
    apply_metadata_update,
    disclosure_payload_for,
    validate_metadata,
)
from app.services.publishing.scheduling import (
    DEFAULT_TZ,
    calendar_window,
    get_settings,
    schedule_publication,
    utcnow,
    validate_timezone,
)
from app.services.publishing.webhooks import verify_webhook_signature

router = APIRouter(prefix="/publishing", tags=["publishing"])


def ok(payload: Any, code: int = 200) -> Response:
    return Response(
        content=_json({"data": payload}),
        status_code=code,
        media_type="application/json",
    )


def fail(
    request: Request,
    code: str,
    message: str,
    status: int = 400,
) -> Response:
    return Response(
        content=_json(error_payload(request, code=code, message=message)),
        status_code=status,
        media_type="application/json",
    )


def _json(payload: Any) -> str:
    import json

    return json.dumps(payload, default=str)


def _err(exc: PublishingError) -> tuple[int, str, str]:
    return exc.status_code, exc.code, exc.message


def _db(request: Request):
    return request.app.state.database


def _settings(request: Request) -> Settings:

    return cast(Settings, request.app.state.settings)


async def _live_http() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=10.0)


async def _actor(request: Request) -> str:
    # X-Actor header carries the human identity for audit purposes.
    return request.headers.get("x-actor", "console-user")


# ------------------------------------------------------------------ dashboard
@router.get("/dashboard")
async def dashboard(request: Request) -> Response:
    async with _db(request).session_factory() as session:
        from sqlalchemy import func

        state_rows = (
            await session.execute(
                select(Publication.state, func.count(Publication.id)).group_by(Publication.state)
            )
        ).all()
        counts = {str(state): int(count) for state, count in state_rows}
        account_rows = (
            await session.execute(
                select(PublishingAccount.platform, func.count(PublishingAccount.id)).group_by(
                    PublishingAccount.platform
                )
            )
        ).all()
        recent = (
            await session.scalars(
                select(Publication).order_by(Publication.updated_at.desc()).limit(10)
            )
        ).all()
        packages = await session.scalar(select(func.count(PublishingPackage.id))) or 0
        return ok(
            {
                "states": counts,
                "accounts": {str(p): int(c) for p, c in account_rows},
                "package_count": int(packages),
                "recent": [_publication_row(p) for p in recent],
                "queue_depth": counts.get("UPLOAD_QUEUED", 0) + counts.get("SCHEDULED_IN_NEURO", 0),
            }
        )


# ------------------------------------------------------------------- content
@router.get("/content")
async def list_content(request: Request) -> Response:
    async with _db(request).session_factory() as session:
        items = await orchestration.list_publishable_content(session)
        return ok({"items": items})


class PrepareBody(BaseModel):
    source_type: str = Field(pattern="^(longform|short)$")
    source_project_id: str
    source_clip_id: str | None = None


@router.post("/content/prepare")
async def prepare_content(body: PrepareBody, request: Request) -> Response:
    try:
        async with _db(request).session_factory() as session:
            package = await orchestration.prepare_package(
                session,
                source_type=body.source_type,
                source_project_id=uuid.UUID(body.source_project_id),
                source_clip_id=uuid.UUID(body.source_clip_id) if body.source_clip_id else None,
                actor=await _actor(request),
                settings=_settings(request),
            )
            await session.commit()
            return ok(_package_row(package), 201)
    except PublishingError as exc:
        status, code, message = _err(exc)
        return fail(request, code, message, status)


@router.get("/packages")
async def list_packages(request: Request) -> Response:
    async with _db(request).session_factory() as session:
        rows = (
            await session.scalars(
                select(PublishingPackage).order_by(PublishingPackage.created_at.desc())
            )
        ).all()
        return ok({"items": [_package_row(p) for p in rows]})


@router.get("/packages/{package_id}")
async def get_package(package_id: uuid.UUID, request: Request) -> Response:
    async with _db(request).session_factory() as session:
        package = await session.get(PublishingPackage, package_id)
        if package is None:
            return fail(request, "not_found", "Package not found.", 404)
        publications = (
            await session.scalars(select(Publication).where(Publication.package_id == package_id))
        ).all()
        return ok(
            {
                **_package_row(package),
                "publications": [_publication_row(p) for p in publications],
            }
        )


class DisclosuresBody(BaseModel):
    ai_content_decision: str | None = None
    paid_partnership: bool | None = None
    commercial_confirmed: bool | None = None
    made_for_kids: bool | None = None
    notes: str | None = None


@router.patch("/packages/{package_id}/disclosures")
async def update_disclosures(
    package_id: uuid.UUID, body: DisclosuresBody, request: Request
) -> Response:
    from app.services.publishing.compliance import DISCLOSURE_STATES

    async with _db(request).session_factory() as session:
        package = await session.get(PublishingPackage, package_id)
        if package is None:
            return fail(request, "not_found", "Package not found.", 404)
        if (
            body.ai_content_decision is not None
            and body.ai_content_decision not in DISCLOSURE_STATES
        ):
            return fail(request, "invalid_decision", "Unknown disclosure decision.")
        current = dict(package.disclosures or {})
        updates = body.model_dump(exclude_none=True)
        current.update(updates)
        package.disclosures = current
        # Propagate the mapped provider fields to existing draft publications.
        publications = (
            await session.scalars(
                select(Publication).where(
                    Publication.package_id == package_id,
                    Publication.state.in_(set(EXECUTABLE_STATES) | {"READY_FOR_REVIEW"}),
                )
            )
        ).all()
        for publication in publications:
            publication.disclosures = disclosure_payload_for(publication.platform, current)
        await session.commit()
        return ok(_package_row(package))


class RightsBody(BaseModel):
    status: str
    required_attributions: list[str] = Field(default_factory=list)
    attribution_included: bool = False
    platform_restrictions: dict[str, str] = Field(default_factory=dict)
    sources: list[dict[str, Any]] = Field(default_factory=list)


@router.patch("/packages/{package_id}/rights")
async def update_rights(package_id: uuid.UUID, body: RightsBody, request: Request) -> Response:
    async with _db(request).session_factory() as session:
        package = await session.get(PublishingPackage, package_id)
        if package is None:
            return fail(request, "not_found", "Package not found.", 404)
        package.rights = body.model_dump()
        await session.commit()
        return ok(_package_row(package))


class MetadataBody(BaseModel):
    platform: str
    metadata: dict[str, Any]


@router.patch("/packages/{package_id}/metadata")
async def update_metadata(package_id: uuid.UUID, body: MetadataBody, request: Request) -> Response:
    if body.platform not in {"youtube", "instagram", "tiktok"}:
        return fail(request, "unsupported_platform", "Unsupported platform.")
    async with _db(request).session_factory() as session:
        package = await session.get(PublishingPackage, package_id)
        if package is None:
            return fail(request, "not_found", "Package not found.", 404)
        merged = apply_metadata_update(
            package.platform_metadata or {}, body.platform, body.metadata
        )
        package.platform_metadata = merged
        profile = await session.get(PublishingPlatformProfile, body.platform)
        issues = validate_metadata(
            body.platform, merged.get(body.platform) or {}, dict(profile.spec) if profile else {}
        )
        await session.commit()
        return ok({"package": _package_row(package), "issues": issues})


class PlanTarget(BaseModel):
    platform: str
    account_id: str
    scheduled_local: datetime | None = None
    timezone: str | None = None


class PlanBody(BaseModel):
    targets: list[PlanTarget]
    strategy: str = "single_publication"


@router.post("/packages/{package_id}/plan")
async def plan_package(package_id: uuid.UUID, body: PlanBody, request: Request) -> Response:
    async with _db(request).session_factory() as session:
        package = await session.get(PublishingPackage, package_id)
        if package is None:
            return fail(request, "not_found", "Package not found.", 404)
        try:
            created = await orchestration.plan_distribution(
                session,
                package=package,
                targets=[t.model_dump() for t in body.targets],
                strategy=body.strategy,
                actor=await _actor(request),
            )
            await session.commit()
            return ok({"items": [_publication_row(p) for p in created]}, 201)
        except PublishingError as exc:
            status, code, message = _err(exc)
            return fail(request, code, message, status)


@router.post("/packages/{package_id}/approve")
async def approve_package(package_id: uuid.UUID, request: Request) -> Response:
    async with _db(request).session_factory() as session:
        package = await session.get(PublishingPackage, package_id)
        if package is None:
            return fail(request, "not_found", "Package not found.", 404)
        package.status = "approved"
        package.approved_by = await _actor(request)
        package.approved_at = utcnow()
        session.add(
            PublishingEvent(
                id=uuid.uuid4(),
                event_type="package.approved",
                actor=package.approved_by or "user",
                payload={"package_id": str(package.id)},
            )
        )
        await session.commit()
        return ok(_package_row(package))


@router.post("/packages/{package_id}/reject")
async def reject_package(package_id: uuid.UUID, request: Request) -> Response:
    async with _db(request).session_factory() as session:
        package = await session.get(PublishingPackage, package_id)
        if package is None:
            return fail(request, "not_found", "Package not found.", 404)
        package.status = "rejected"
        package.approved_by = await _actor(request)
        package.approved_at = utcnow()
        publications = (
            await session.scalars(select(Publication).where(Publication.package_id == package_id))
        ).all()
        for publication in publications:
            if publication.state not in {PUBLISHED, CANCELLED, REJECTED}:
                await transition(
                    session,
                    publication,
                    REJECTED,
                    reason="package rejected",
                    actor=package.approved_by or "user",
                )
        await session.commit()
        return ok(_package_row(package))


# --------------------------------------------------------------- publications
@router.get("/publications")
async def list_publications(
    request: Request,
    state: str | None = None,
    platform: str | None = None,
    account_id: uuid.UUID | None = None,
    limit: int = Query(default=50, le=200),
) -> Response:
    async with _db(request).session_factory() as session:
        stmt = select(Publication)
        if state:
            stmt = stmt.where(Publication.state == state)
        if platform:
            stmt = stmt.where(Publication.platform == platform)
        if account_id:
            stmt = stmt.where(Publication.account_id == account_id)
        rows = (
            await session.scalars(stmt.order_by(Publication.updated_at.desc()).limit(limit))
        ).all()
        return ok({"items": [_publication_row(p) for p in rows]})


@router.get("/publications/{publication_id}")
async def get_publication(publication_id: uuid.UUID, request: Request) -> Response:
    async with _db(request).session_factory() as session:
        publication = await session.get(Publication, publication_id)
        if publication is None:
            return fail(request, "not_found", "Publication not found.", 404)
        history = (
            await session.scalars(
                select(PublicationStateHistory)
                .where(PublicationStateHistory.publication_id == publication_id)
                .order_by(PublicationStateHistory.created_at)
            )
        ).all()
        attempts = (
            await session.scalars(
                select(PublicationAttempt)
                .where(PublicationAttempt.publication_id == publication_id)
                .order_by(PublicationAttempt.started_at)
            )
        ).all()
        return ok(
            {
                **_publication_row(publication),
                "history": [
                    {
                        "from_state": h.from_state,
                        "to_state": h.to_state,
                        "reason": h.reason,
                        "actor": h.actor,
                        "at": h.created_at.isoformat() if h.created_at else None,
                    }
                    for h in history
                ],
                "attempts": [
                    {
                        "attempt_no": a.attempt_no,
                        "state": a.state,
                        "operation": a.operation,
                        "started_at": a.started_at.isoformat() if a.started_at else None,
                        "ended_at": a.finished_at.isoformat() if a.finished_at else None,
                        "remote_id": a.remote_id,
                        "error_code": a.error_code,
                        "error_message": a.error_message,
                        "retryable": a.retryable,
                    }
                    for a in attempts
                ],
            }
        )


@router.post("/publications/{publication_id}/approve")
async def approve_publication(publication_id: uuid.UUID, request: Request) -> Response:
    async with _db(request).session_factory() as session:
        publication = await session.get(Publication, publication_id)
        if publication is None:
            return fail(request, "not_found", "Publication not found.", 404)
        publication.approved_at = utcnow()
        publication.reviewed_by = await _actor(request)
        try:
            await transition(
                session,
                publication,
                "APPROVED",
                reason="human approval recorded",
                actor=publication.reviewed_by,
            )
        except PublishingError as exc:
            status, code, message = _err(exc)
            return fail(request, code, message, status)
        await session.commit()
        return ok(_publication_row(publication))


class ScheduleBody(BaseModel):
    scheduled_local: datetime
    timezone: str | None = None


@router.put("/publications/{publication_id}/schedule")
async def set_schedule(publication_id: uuid.UUID, body: ScheduleBody, request: Request) -> Response:
    async with _db(request).session_factory() as session:
        publication = await session.get(Publication, publication_id)
        if publication is None:
            return fail(request, "not_found", "Publication not found.", 404)
        try:
            await schedule_publication(
                session,
                publication,
                scheduled_local=body.scheduled_local,
                timezone_name=body.timezone,
                actor=await _actor(request),
            )
            await session.commit()
        except PublishingError as exc:
            status, code, message = _err(exc)
            return fail(request, code, message, status)
        return ok(_publication_row(publication))


@router.post("/publications/{publication_id}/publish")
async def publish_publication(publication_id: uuid.UUID, request: Request) -> Response:
    """Run the LangGraph preparation pipeline for one approved publication."""
    async with _db(request).session_factory() as session:
        publication = await session.get(Publication, publication_id)
        if publication is None:
            return fail(request, "not_found", "Publication not found.", 404)
        if publication.state in {PUBLISHED, CANCELLED, REJECTED}:
            return fail(
                request,
                "invalid_state",
                f"Publication in terminal state {publication.state}.",
                409,
            )
    try:
        async with _db(request).session_factory() as session:
            result = await orchestration.run_publication_pipeline(
                session,
                _settings(request),
                publication_id,
                actor=await _actor(request),
            )
            publication = await session.get(Publication, publication_id)
            return ok(
                {
                    "publication": _publication_row(publication) if publication else None,
                    "pipeline": result,
                }
            )
    except PublishingError as exc:
        status, code, message = _err(exc)
        return fail(request, code, message, status)


@router.post("/publications/{publication_id}/cancel")
async def cancel_publication(publication_id: uuid.UUID, request: Request) -> Response:
    async with _db(request).session_factory() as session:
        publication = await session.get(Publication, publication_id)
        if publication is None:
            return fail(request, "not_found", "Publication not found.", 404)
        if publication.state in {PUBLISHED, CANCELLED, REJECTED}:
            return fail(request, "invalid_state", "Publication already finished.", 409)
        import contextlib

        publication.cancel_requested = True
        with contextlib.suppress(PublishingError):
            # Upload in progress: flag only; worker cancels when safe.
            await transition(
                session,
                publication,
                CANCELLED,
                reason="cancel requested",
                actor=await _actor(request),
            )
        await session.commit()
        return ok(_publication_row(publication))


@router.post("/publications/{publication_id}/retry")
async def retry_publication(publication_id: uuid.UUID, request: Request) -> Response:
    async with _db(request).session_factory() as session:
        publication = await session.get(Publication, publication_id)
        if publication is None:
            return fail(request, "not_found", "Publication not found.", 404)
        if publication.state not in {FAILED, REQUIRES_MANUAL_ACTION}:
            return fail(request, "invalid_state", "Only failed publications can be retried.", 409)
        if publication.remote_id:
            # Reconcile instead of re-uploading (no duplicates).
            await transition(
                session,
                publication,
                "PLATFORM_PROCESSING",
                reason="retry reconciles with existing remote state",
                actor=await _actor(request),
            )
        else:
            publication.attempts = 0
            publication.last_error = None
            publication.last_error_code = None
            publication.available_at = utcnow()
            await transition(
                session,
                publication,
                "UPLOAD_QUEUED",
                reason="manual retry",
                actor=await _actor(request),
            )
        await session.commit()
        return ok(_publication_row(publication))


# ------------------------------------------------------- calendar/queue/history
@router.get("/calendar")
async def calendar(
    request: Request,
    start: str = Query(..., description="YYYY-MM-DD"),
    end: str = Query(..., description="YYYY-MM-DD"),
    tz: str | None = None,
) -> Response:
    try:
        start_date = datetime.strptime(start, "%Y-%m-%d").date()
        end_date = datetime.strptime(end, "%Y-%m-%d").date()
    except ValueError:
        return fail(request, "invalid_range", "Dates must be YYYY-MM-DD.")
    if (end_date - start_date).days > 92:
        return fail(request, "range_too_large", "Calendar ranges are limited to ~3 months.")
    async with _db(request).session_factory() as session:
        settings_row = await get_settings(session)
        tz_name = tz or settings_row.default_timezone or DEFAULT_TZ
        lower, upper = calendar_window(start_date, end_date, tz_name)
        rows = (
            await session.scalars(
                select(Publication)
                .where(
                    Publication.scheduled_at.is_not(None),
                    Publication.scheduled_at >= lower,
                    Publication.scheduled_at <= upper,
                    Publication.state.notin_({CANCELLED, REJECTED}),
                )
                .order_by(Publication.scheduled_at)
            )
        ).all()
        return ok(
            {
                "timezone": tz_name,
                "start": start,
                "end": end,
                "items": [
                    {
                        **_publication_row(p),
                        "scheduled_local": _local(p, tz_name),
                    }
                    for p in rows
                ],
            }
        )


@router.get("/queue")
async def queue(request: Request) -> Response:
    async with _db(request).session_factory() as session:
        rows = (
            await session.scalars(
                select(Publication)
                .where(Publication.state.in_(set(EXECUTABLE_STATES)))
                .order_by(Publication.available_at.is_(None), Publication.available_at)
            )
        ).all()
        return ok({"items": [_publication_row(p) for p in rows]})


@router.get("/history")
async def history(request: Request, limit: int = Query(default=50, le=200)) -> Response:
    async with _db(request).session_factory() as session:
        rows = (
            await session.scalars(
                select(Publication)
                .where(
                    Publication.state.in_(
                        {PUBLISHED, CANCELLED, REJECTED, FAILED, REQUIRES_MANUAL_ACTION}
                    )
                )
                .order_by(Publication.updated_at.desc())
                .limit(limit)
            )
        ).all()
        return ok({"items": [_publication_row(p) for p in rows]})


# ------------------------------------------------------------------- platforms
@router.get("/platforms")
async def platforms(request: Request) -> Response:
    async with _db(request).session_factory() as session:
        rows = (
            await session.scalars(
                select(PublishingPlatformProfile).order_by(PublishingPlatformProfile.platform)
            )
        ).all()
        return ok(
            {
                "items": [
                    {
                        "platform": r.platform,
                        "content_types": _content_types_for(r.platform),
                        "spec": r.spec,
                        "last_verified": r.last_verified.isoformat() if r.last_verified else None,
                        "source_url": r.documentation_url,
                    }
                    for r in rows
                ]
            }
        )


@router.get("/platforms/limits/{account_id}")
async def platform_limits(account_id: uuid.UUID, request: Request) -> Response:
    async with _db(request).session_factory() as session:
        account = await session.get(PublishingAccount, account_id)
        if account is None:
            return fail(request, "not_found", "Account not found.", 404)
        profile = await session.get(PublishingPlatformProfile, account.platform)
        from app.services.publishing.scheduling import count_published_last_24h

        used_24h = await count_published_last_24h(session, account.id)
        spec = dict(profile.spec) if profile else {}
        quota = spec.get("quota") or {}
        live: dict[str, Any] = {}
        # Read-only platform quota probe — only with live tests explicitly on.
        if _settings(request).publishing_live_tests and account.revocation_state == "active":
            try:
                service = AccountService(_settings(request), session)
                tokens = await service.ensure_fresh_token(account, await _live_http())
                if account.platform == "instagram":
                    from app.services.publishing.providers.instagram import InstagramProvider

                    ig_user_id = str(tokens.get("platform_user_id") or "")
                    if ig_user_id:
                        live = await InstagramProvider().fetch_publishing_limits(
                            ig_user_id, tokens, await _live_http()
                        )
            except Exception as exc:  # noqa: BLE001 - best effort
                live = {"error": str(getattr(exc, "message", exc))[:200]}
        return ok(
            {
                "platform": account.platform,
                "account_id": str(account.id),
                "quota": quota,
                "published_last_24h": used_24h,
                "account_automation_max_per_day": (account.automation_config or {}).get(
                    "max_per_day"
                ),
                "source_url": profile.documentation_url if profile else None,
                "last_verified": profile.last_verified.isoformat()
                if profile and profile.last_verified
                else None,
                "platform_limit_live": live,
            }
        )


@router.get("/platforms/{platform}/validate")
async def validate_metadata_route(
    platform: str, request: Request, metadata: str = Query(..., description="JSON string")
) -> Response:
    import json

    if platform not in {"youtube", "instagram", "tiktok"}:
        return fail(request, "unsupported_platform", "Unsupported platform.")
    try:
        parsed = json.loads(metadata)
    except ValueError:
        return fail(request, "invalid_json", "metadata must be valid JSON.")
    async with _db(request).session_factory() as session:
        profile = await session.get(PublishingPlatformProfile, platform)
        issues = validate_metadata(platform, parsed, dict(profile.spec) if profile else {})
        return ok({"issues": issues, "valid": not issues})


# ------------------------------------------------------------------- accounts
@router.get("/accounts")
async def list_accounts(request: Request) -> Response:
    async with _db(request).session_factory() as session:
        rows = (
            await session.scalars(
                select(PublishingAccount).order_by(PublishingAccount.connected_at)
            )
        ).all()
        service = AccountService(_settings(request), session)
        return ok({"items": [await service.status_projection(a) for a in rows]})


class ConnectBody(BaseModel):
    platform: str
    pkce: bool = False


@router.post("/accounts/connect")
async def connect_account(body: ConnectBody, request: Request) -> Response:
    if body.platform not in PLATFORMS:
        return fail(request, "unsupported_platform", "Unsupported platform.")
    async with _db(request).session_factory() as session:
        service = AccountService(_settings(request), session)
        try:
            result = await service.begin_connect(
                body.platform, actor=await _actor(request), pkce=body.pkce
            )
        except PublishingError as exc:
            status, code, message = _err(exc)
            return fail(request, code, message, status)
        return ok(result, 201)


@router.post("/accounts/{account_id}/test")
async def test_account(account_id: uuid.UUID, request: Request) -> Response:
    async with _db(request).session_factory() as session:
        account = await session.get(PublishingAccount, account_id)
        if account is None:
            return fail(request, "not_found", "Account not found.", 404)
        service = AccountService(_settings(request), session)
        async with httpx.AsyncClient(timeout=30.0) as http:
            result = await service.test_connection(account, http)
        await session.commit()
        return ok(result)


@router.post("/accounts/{account_id}/disconnect")
async def disconnect_account(account_id: uuid.UUID, request: Request) -> Response:
    async with _db(request).session_factory() as session:
        account = await session.get(PublishingAccount, account_id)
        if account is None:
            return fail(request, "not_found", "Account not found.", 404)
        service = AccountService(_settings(request), session)
        await service.disconnect(account, revoke=True)
        await session.commit()
        return ok({"id": str(account.id), "status": account.token_status})


class AutomationBody(BaseModel):
    automation_enabled: bool | None = None
    automation_mode: str | None = None
    automation_config: dict[str, Any] | None = None
    is_default: bool | None = None


@router.patch("/accounts/{account_id}")
async def update_account(account_id: uuid.UUID, body: AutomationBody, request: Request) -> Response:
    async with _db(request).session_factory() as session:
        account = await session.get(PublishingAccount, account_id)
        if account is None:
            return fail(request, "not_found", "Account not found.", 404)
        updates = body.model_dump(exclude_none=True)
        mode = updates.get("automation_mode")
        if mode is not None and mode not in {"manual", "approval", "automated"}:
            return fail(
                request, "invalid_mode", "automation_mode must be manual, approval, or automated."
            )
        if updates.get("is_default"):
            others = (
                await session.scalars(
                    select(PublishingAccount).where(
                        PublishingAccount.platform == account.platform,
                        PublishingAccount.is_default.is_(True),
                        PublishingAccount.id != account.id,
                    )
                )
            ).all()
            for other in others:
                other.is_default = False
        for key, value in updates.items():
            setattr(account, key, value)
        await session.commit()
        service = AccountService(_settings(request), session)
        return ok(await service.status_projection(account))


# ----------------------------------------------------------------- automation
class SettingsBody(BaseModel):
    default_timezone: str | None = None
    global_pause: bool | None = None
    posting_frequency_per_day: float | None = None
    automation_enabled: bool | None = None


@router.get("/settings")
async def get_publishing_settings(request: Request) -> Response:
    async with _db(request).session_factory() as session:
        row = await get_settings(session)
        cfg = _settings(request)
        return ok(
            {
                "default_timezone": row.default_timezone,
                "global_pause": row.global_pause,
                "automation_enabled": row.automation_enabled,
                "posting_frequency_per_day": row.posting_frequency_per_day,
                "max_publications_per_day": cfg.publishing_max_publications_per_day,
                "status_poll_seconds": cfg.publishing_status_poll_seconds,
                "worker_poll_seconds": cfg.publishing_worker_poll_seconds,
                "worker_enabled": cfg.publishing_worker_enabled,
                "media_url_ttl_seconds": cfg.publishing_media_url_ttl_seconds,
            }
        )


@router.patch("/settings")
async def update_publishing_settings(body: SettingsBody, request: Request) -> Response:
    async with _db(request).session_factory() as session:
        row = await get_settings(session)
        if body.default_timezone is not None:
            try:
                validate_timezone(body.default_timezone)
            except PublishingError as exc:
                status, code, message = _err(exc)
                return fail(request, code, message, status)
            row.default_timezone = body.default_timezone
        if body.global_pause is not None:
            row.global_pause = body.global_pause
        if body.posting_frequency_per_day is not None:
            if body.posting_frequency_per_day <= 0:
                return fail(request, "invalid_frequency", "Frequency must be positive.")
            row.posting_frequency_per_day = body.posting_frequency_per_day
        if body.automation_enabled is not None:
            row.automation_enabled = body.automation_enabled
        await session.commit()
        return ok(
            {
                "default_timezone": row.default_timezone,
                "global_pause": row.global_pause,
                "automation_enabled": row.automation_enabled,
                "posting_frequency_per_day": row.posting_frequency_per_day,
            }
        )


# ------------------------------------------------------------ OAuth endpoints
@router.get("/oauth/{platform}/start")
async def oauth_start(platform: str, request: Request) -> Response:
    if platform not in PLATFORMS:
        return fail(request, "unsupported_platform", "Unsupported platform.")
    async with _db(request).session_factory() as session:
        service = AccountService(_settings(request), session)
        try:
            result = await service.begin_connect(platform, actor=await _actor(request))
        except PublishingError as exc:
            status, code, message = _err(exc)
            return fail(request, code, message, status)
        # Browser navigation: redirect straight to the official provider.
        return RedirectResponse(result["authorize_url"], status_code=302)


@router.get("/oauth/{platform}/callback")
async def oauth_callback(
    platform: str,
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    error_description: str | None = None,
) -> Response:
    """Provider redirect target — protected by single-use state, not headers."""
    if platform not in PLATFORMS:
        return fail(request, "unsupported_platform", "Unsupported platform.")
    if error or not code or not state:
        message = error_description or error or "Missing authorization code."
        return fail(request, "oauth_denied", message, 400)
    async with _db(request).session_factory() as session:
        service = AccountService(_settings(request), session)
        try:
            async with httpx.AsyncClient(timeout=30.0) as http:
                account = await service.complete_connect(
                    platform, code=code, state=state, http=http, actor="oauth-callback"
                )
        except OAuthError as exc:
            status, code_, message = _err(exc)
            return fail(request, code_, message, status)
        projection = await service.status_projection(account)
    origins = _settings(request).cors_origin_list
    target = origins[0] if origins else "/"
    sep = "&" if "?" in target else "?"
    return RedirectResponse(
        f"{target}{sep}publishing=connected&platform={platform}&status={projection['token_status']}",
        status_code=302,
    )


# -------------------------------------------------------------- notifications
@router.get("/notifications")
async def notifications(request: Request, limit: int = Query(default=50, le=200)) -> Response:
    async with _db(request).session_factory() as session:
        rows = (
            await session.scalars(
                select(PublishingNotification)
                .order_by(PublishingNotification.created_at.desc())
                .limit(limit)
            )
        ).all()
        return ok({"items": [notification_payload(r) for r in rows]})


@router.post("/notifications/{notification_id}/read")
async def mark_read(notification_id: uuid.UUID, request: Request) -> Response:
    async with _db(request).session_factory() as session:
        row = await session.get(PublishingNotification, notification_id)
        if row is None:
            return fail(request, "not_found", "Notification not found.", 404)
        if row.read_at is None:
            row.read_at = utcnow()
            await session.commit()
        return ok(notification_payload(row))


# ------------------------------------------------------------------- metrics
@router.get("/metrics")
async def metrics(request: Request, limit: int = Query(default=100, le=500)) -> Response:
    async with _db(request).session_factory() as session:
        rows = (
            await session.scalars(
                select(ApiUsageRecord).order_by(ApiUsageRecord.created_at.desc()).limit(limit)
            )
        ).all()
        return ok(
            {
                "items": [
                    {
                        "platform": r.platform,
                        "endpoint": r.endpoint,
                        "outcome": r.outcome,
                        "quota_cost": r.quota_cost,
                        "at": r.created_at.isoformat() if r.created_at else None,
                    }
                    for r in rows
                ]
            }
        )


# ----------------------------------------------------------- webhooks (signed)
@router.post("/webhooks/{platform}")
async def webhook(platform: str, request: Request) -> Response:
    raw = await request.body()
    signature = request.headers.get("x-signature") or request.headers.get("x-hub-signature-256", "")
    settings_row = _settings(request)
    if not verify_webhook_signature(settings_row, platform, raw, signature):
        return fail(request, "invalid_signature", "Webhook signature verification failed.", 401)
    import json

    try:
        payload = json.loads(raw or b"{}")
    except ValueError:
        return fail(request, "invalid_payload", "Webhook body must be JSON.")
    # Record + reconcile: push notifications only ever *suggest* a poll; the
    # worker always confirms state against the platform API before any change.
    async with _db(request).session_factory() as session:
        publication_id = (payload.get("data") or {}).get("publication_id")
        if publication_id:
            try:
                publication = await session.get(Publication, uuid.UUID(str(publication_id)))
            except ValueError:
                publication = None
            if publication is not None:
                publication.available_at = utcnow()
                session.add(
                    PublishingEvent(
                        id=uuid.uuid4(),
                        event_type="webhook.received",
                        publication_id=publication.id,
                        payload={"platform": platform, "event": payload.get("event_type")},
                    )
                )
        await session.commit()
    return ok({"received": True})


# ------------------------------------------------------------------ signed media
@router.get("/media")
async def signed_media(request: Request, key: str, exp: str, sig: str) -> Response:
    """Expiring, HMAC-signed media URL for provider pulls (Meta fetch)."""
    settings_row = _settings(request)
    if not verify_signed_media_url(settings_row, key=key, exp=exp, sig=sig):
        return fail(request, "invalid_media_url", "Media URL is invalid or expired.", 403)
    import mimetypes

    from app.services.publishing.media import local_media_path

    try:
        path = local_media_path(settings_row, key)
    except FileNotFoundError:
        return fail(request, "not_found", "Media not found.", 404)
    media_type = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
    return Response(
        content=path.read_bytes(),
        media_type=media_type,
        headers={
            "Cache-Control": "private, max-age=300",
            "Content-Disposition": f'attachment; filename="{path.name}"',
        },
    )


# --------------------------------------------------------------------- helpers


def _content_types_for(platform: str) -> list[str]:
    if platform == "youtube":
        return ["documentary", "short"]
    return ["short"]


def _package_row(package: PublishingPackage) -> dict[str, Any]:
    return {
        "id": str(package.id),
        "source_type": package.source_type,
        "source_project_id": str(package.source_project_id),
        "source_clip_id": str(package.source_clip_id) if package.source_clip_id else None,
        "content_type": package.content_type,
        "title": package.title,
        "description": package.description,
        "media_key": package.media_storage_key,
        "status": package.status,
        "compliance": package.compliance,
        "rights": package.rights,
        "disclosures": package.disclosures,
        "platform_metadata": package.platform_metadata,
        "created_by": package.created_by,
        "created_at": package.created_at.isoformat() if package.created_at else None,
        "approved_by": package.approved_by,
        "approved_at": package.approved_at.isoformat() if package.approved_at else None,
    }


def _publication_row(publication: Publication) -> dict[str, Any]:
    return {
        "id": str(publication.id),
        "package_id": str(publication.package_id),
        "account_id": str(publication.account_id),
        "platform": publication.platform,
        "content_type": publication.content_type,
        "state": publication.state,
        "privacy": publication.privacy,
        "scheduled_at": publication.scheduled_at.isoformat() if publication.scheduled_at else None,
        "timezone": publication.timezone,
        "remote_id": publication.remote_id,
        "remote_url": publication.remote_url,
        "approval_required": publication.approval_required,
        "approved_at": publication.approved_at.isoformat() if publication.approved_at else None,
        "attempts": publication.attempts,
        "last_error_code": publication.last_error_code,
        "last_error": publication.last_error,
        "compliance_status": publication.compliance_status,
        "planning_notes": publication.planning_notes,
        "platform_metadata": publication.platform_metadata,
        "disclosures": publication.disclosures,
        "available_at": publication.available_at.isoformat() if publication.available_at else None,
        "updated_at": publication.updated_at.isoformat() if publication.updated_at else None,
    }


def _local(publication: Publication, tz_name: str) -> str | None:
    if publication.scheduled_at is None:
        return None
    from app.services.publishing.scheduling import utc_to_local

    return utc_to_local(publication.scheduled_at, tz_name).isoformat()


# ------------------------------------------------------------- publish queue
# The built-in queue plans what goes out, where and when, with no outside service and
# no key. Channels connected with a platform's own free sign-in upload by themselves
# through the publications above; everything else becomes a ready-to-post pack at its
# time: the video, its thumbnail and its caption, one click from the platform's upload
# page.

QUEUE_PLATFORMS: dict[str, dict[str, str]] = {
    "youtube": {"name": "YouTube", "upload_url": "https://studio.youtube.com/"},
    "youtube_shorts": {"name": "YouTube Shorts", "upload_url": "https://studio.youtube.com/"},
    "tiktok": {"name": "TikTok", "upload_url": "https://www.tiktok.com/tiktokstudio/upload"},
    "instagram": {"name": "Instagram Reels", "upload_url": "https://www.instagram.com/"},
    "facebook": {"name": "Facebook", "upload_url": "https://business.facebook.com/latest/composer"},
    "x": {"name": "X", "upload_url": "https://x.com/compose/post"},
    "linkedin": {"name": "LinkedIn", "upload_url": "https://www.linkedin.com/feed/"},
}


def _queue_dict(item: PublishQueueItem, now: datetime) -> dict[str, Any]:
    publish_at = item.publish_at if item.publish_at.tzinfo else item.publish_at.replace(tzinfo=UTC)
    status = item.status
    if status == "scheduled" and publish_at <= now:
        status = "ready"
    platform = QUEUE_PLATFORMS.get(item.platform, {"name": item.platform, "upload_url": ""})
    return {
        "id": str(item.id),
        "platform": item.platform,
        "platform_name": platform["name"],
        "upload_url": platform["upload_url"],
        "source_type": item.source_type,
        "source_project_id": item.source_project_id,
        "source_clip_id": item.source_clip_id,
        "title": item.title,
        "caption": item.caption,
        "thumbnail_name": item.thumbnail_name,
        "publish_at": publish_at.isoformat(),
        "status": status,
        "posted_url": item.posted_url,
        "posted_at": item.posted_at.isoformat() if item.posted_at else None,
        "media_url": f"/api/v1/publishing/planner/{item.id}/media",
    }


@router.get("/planner/platforms")
async def queue_platforms(request: Request) -> Response:
    return ok({"items": [{"key": key, **value} for key, value in QUEUE_PLATFORMS.items()]})


@router.get("/planner")
async def queue_list(request: Request) -> Response:
    now = datetime.now(UTC)
    async with _db(request).session_factory() as session:
        rows = (
            await session.scalars(select(PublishQueueItem).order_by(PublishQueueItem.publish_at))
        ).all()
        items = [_queue_dict(row, now) for row in rows]
    return ok(
        {
            "items": items,
            "ready": sum(1 for item in items if item["status"] == "ready"),
            "scheduled": sum(1 for item in items if item["status"] == "scheduled"),
        }
    )


class QueueItemBody(BaseModel):
    source_type: str = Field(pattern="^(longform|short)$")
    source_project_id: str
    source_clip_id: str | None = None
    platforms: list[str] = Field(min_length=1, max_length=10)
    title: str = Field(default="", max_length=300)
    caption: str = Field(default="", max_length=5000)
    thumbnail_name: str | None = Field(default=None, max_length=200)
    publish_at: datetime | None = None


@router.post("/planner")
async def queue_create(body: QueueItemBody, request: Request) -> Response:
    unknown = [key for key in body.platforms if key not in QUEUE_PLATFORMS]
    if unknown:
        return fail(request, "unknown_platform", f"Unknown platform: {unknown[0]}.", 400)
    publish_at = body.publish_at or datetime.now(UTC)
    if publish_at.tzinfo is None:
        publish_at = publish_at.replace(tzinfo=UTC)
    now = datetime.now(UTC)
    async with _db(request).session_factory() as session:
        content = await orchestration.list_publishable_content(session)
        item = next(
            (
                entry
                for entry in content
                if entry["source_type"] == body.source_type
                and entry["source_project_id"] == body.source_project_id
                and (
                    body.source_type == "longform" or entry["source_clip_id"] == body.source_clip_id
                )
            ),
            None,
        )
        if item is None or not item.get("media_key"):
            return fail(request, "content_not_found", "That video has no finished render yet.", 404)
        title = (body.title or item["title"] or "New video").strip()[:300]
        rows = [
            PublishQueueItem(
                id=uuid.uuid4(),
                platform=platform,
                source_type=body.source_type,
                source_project_id=body.source_project_id,
                source_clip_id=body.source_clip_id,
                media_key=str(item["media_key"]),
                title=title,
                caption=body.caption.strip() or title,
                thumbnail_name=body.thumbnail_name,
                publish_at=publish_at,
                status="scheduled",
            )
            for platform in dict.fromkeys(body.platforms)
        ]
        session.add_all(rows)
        await session.commit()
        return ok({"items": [_queue_dict(row, now) for row in rows]}, 201)


class QueuePostedBody(BaseModel):
    posted_url: str = Field(default="", max_length=1000)


@router.post("/planner/{item_id}/posted")
async def queue_mark_posted(
    item_id: uuid.UUID, body: QueuePostedBody, request: Request
) -> Response:
    async with _db(request).session_factory() as session:
        row = await session.get(PublishQueueItem, item_id)
        if row is None:
            return fail(request, "not_found", "That queued post no longer exists.", 404)
        row.status = "posted"
        row.posted_url = body.posted_url.strip() or None
        row.posted_at = datetime.now(UTC)
        await session.commit()
        return ok(_queue_dict(row, datetime.now(UTC)))


@router.delete("/planner/{item_id}")
async def queue_delete(item_id: uuid.UUID, request: Request) -> Response:
    async with _db(request).session_factory() as session:
        row = await session.get(PublishQueueItem, item_id)
        if row is not None:
            await session.delete(row)
            await session.commit()
    return ok({"deleted": str(item_id)})


@router.get("/planner/{item_id}/media")
async def queue_media(item_id: uuid.UUID, request: Request) -> Response:
    """The finished video file for one queued post, as a download."""
    from fastapi.responses import FileResponse

    async with _db(request).session_factory() as session:
        row = await session.get(PublishQueueItem, item_id)
    if row is None:
        return fail(request, "not_found", "That queued post no longer exists.", 404)
    try:
        path = local_media_path(_settings(request), row.media_key)
    except FileNotFoundError:
        return fail(request, "media_missing", "The rendered file is missing on the server.", 409)
    safe = "".join(c if c.isalnum() or c in " -_" else "" for c in row.title).strip() or "video"
    return FileResponse(path, media_type="video/mp4", filename=f"{safe[:80]}.mp4")

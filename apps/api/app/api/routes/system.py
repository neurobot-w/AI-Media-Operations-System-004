from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi import status as http_status
from sqlalchemy import func, select

from app.core.niche_context import load_niche_summary
from app.intelligence.niche_scope import _niche_run_ids, active_niche_slug
from app.models import (
    DocumentaryProposal,
    PublishingPackage,
    ResearchDossier,
    ScriptProject,
    SectionProduction,
    ShortFormProject,
)
from app.schemas.system import (
    ActivityResponse,
    ComponentReadiness,
    DashboardPipelineResponse,
    NicheSummary,
    PipelineStage,
    SystemOverviewResponse,
)
from app.services.activity import ActivityService
from app.services.health import database_is_ready, redis_is_ready

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/system", tags=["system"])

# (key, label, model, href) in pipeline order — the dashboard funnel.
_PIPELINE_STAGES: tuple[tuple[str, str, Any, str | None], ...] = (
    ("proposals", "Approved ideas", DocumentaryProposal, "/intelligence/opportunities"),
    ("research", "Research", ResearchDossier, "/intelligence/research"),
    ("scripts", "Scripts", ScriptProject, "/intelligence/scripts"),
    # One stage for the unified Production Studio (pictures, sound and edit, section by
    # section); the separate visual, audio and video studios were folded into it.
    ("production", "Production Studio", SectionProduction, "/intelligence/production"),
    ("shorts", "Shorts", ShortFormProject, "/intelligence/shorts"),
    ("publishing", "Publishing", PublishingPackage, None),
)


@router.get("/overview", response_model=SystemOverviewResponse)
async def overview(request: Request) -> SystemOverviewResponse:
    settings = request.app.state.settings
    database_ready, redis_ready_state = await asyncio.gather(
        database_is_ready(request.app.state.database, settings.database_connect_timeout_seconds),
        redis_is_ready(request.app.state.redis_client, settings.redis_connect_timeout_seconds),
    )
    latest_workflow = None
    if database_ready:
        try:
            latest_workflow = await ActivityService(request.app.state.database).latest_workflow()
        except Exception as exc:
            logger.warning(
                "latest_workflow_lookup_failed",
                extra={"component": "database", "exception_type": type(exc).__name__},
            )
            database_ready = False
    all_ready = database_ready and redis_ready_state
    return SystemOverviewResponse(
        platform=settings.app_name,
        version=settings.app_version,
        status="ready" if all_ready else "degraded",
        backend=ComponentReadiness(status="available"),
        database=ComponentReadiness(status="available" if database_ready else "unavailable"),
        redis=ComponentReadiness(status="available" if redis_ready_state else "unavailable"),
        uptime_seconds=max(0.0, time.monotonic() - request.app.state.started_at),
        latest_workflow=latest_workflow,
    )


@router.get("/activity", response_model=ActivityResponse)
async def activity(
    request: Request,
    limit: int = Query(default=12, ge=1, le=50),
) -> ActivityResponse:
    try:
        items = await ActivityService(request.app.state.database).recent_activity(limit)
    except Exception as exc:
        logger.warning(
            "recent_activity_lookup_failed",
            extra={"component": "database", "exception_type": type(exc).__name__},
        )
        raise HTTPException(
            status_code=http_status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "activity_unavailable",
                "message": (
                    "Recent activity is unavailable while database connectivity is degraded."
                ),
            },
        ) from None
    return ActivityResponse(items=items, count=len(items))


@router.get("/dashboard", response_model=DashboardPipelineResponse)
async def dashboard_pipeline(request: Request) -> DashboardPipelineResponse:
    """Single-glance pipeline funnel: per-stage totals, status breakdowns, niche."""
    try:
        async with request.app.state.database.session_factory() as session:
            stages: list[PipelineStage] = []
            active = await active_niche_slug(session)
            niche_runs = _niche_run_ids(active)
            for key, label, model, href in _PIPELINE_STAGES:
                statement = select(model.status, func.count()).group_by(model.status)
                if model is DocumentaryProposal:
                    statement = statement.where(DocumentaryProposal.run_id.in_(niche_runs))
                elif model is ResearchDossier:
                    statement = statement.where(
                        ResearchDossier.proposal_id.in_(
                            select(DocumentaryProposal.id).where(
                                DocumentaryProposal.run_id.in_(niche_runs)
                            )
                        )
                    )
                rows = await session.execute(statement)
                by_status = {str(status): int(count) for status, count in rows}
                stages.append(
                    PipelineStage(
                        key=key,
                        label=label,
                        total=sum(by_status.values()),
                        by_status=by_status,
                        href=href,
                    )
                )
            niche = await load_niche_summary(session)
    except Exception as exc:
        logger.warning(
            "dashboard_pipeline_lookup_failed",
            extra={"component": "database", "exception_type": type(exc).__name__},
        )
        raise HTTPException(
            status_code=http_status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "dashboard_unavailable",
                "message": (
                    "The pipeline dashboard is unavailable while database connectivity is degraded."
                ),
            },
        ) from None
    return DashboardPipelineResponse(
        niche=NicheSummary(**niche) if niche else None,
        stages=stages,
    )

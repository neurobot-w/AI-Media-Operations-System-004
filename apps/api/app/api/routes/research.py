from __future__ import annotations

import uuid
from typing import cast

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi import status as http_status

from app.api.idempotency import claim_operation
from app.intelligence.research_service import (
    ResearchConflict,
    ResearchNotFound,
    ResearchService,
)
from app.schemas.research import (
    ResearchActionOut,
    ResearchClaimCreate,
    ResearchClaimOut,
    ResearchClaimUpdate,
    ResearchConnectorStatusResponse,
    ResearchDossierCreate,
    ResearchDossierDetail,
    ResearchDossierList,
    ResearchDossierOut,
    ResearchExportOut,
    ResearchReviewRequest,
    ResearchSourceIn,
    ResearchSourceOut,
    ResearchSourceUpdate,
)

router = APIRouter(prefix="/research", tags=["phase3-research"])


def _service(request: Request) -> ResearchService:
    intelligence = request.app.state.intelligence_service
    return cast(ResearchService, intelligence.research)


def _raise_service_error(error: Exception) -> None:
    if isinstance(error, ResearchNotFound):
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail={"code": "research_not_found", "message": str(error)},
        ) from None
    if isinstance(error, ResearchConflict):
        raise HTTPException(
            status_code=http_status.HTTP_409_CONFLICT,
            detail={"code": "research_conflict", "message": str(error)},
        ) from None
    if isinstance(error, ValueError):
        raise HTTPException(
            status_code=http_status.HTTP_400_BAD_REQUEST,
            detail={"code": "invalid_research_input", "message": str(error)},
        ) from None
    raise error


@router.get("/connectors", response_model=ResearchConnectorStatusResponse)
async def research_connector_status(request: Request) -> ResearchConnectorStatusResponse:
    return await _service(request).connector_status()


@router.get("/dossiers", response_model=ResearchDossierList)
async def list_research_dossiers(
    request: Request,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    status: str | None = Query(default=None, max_length=32),
) -> ResearchDossierList:
    return await _service(request).list_dossiers(limit=limit, offset=offset, status=status)


@router.post(
    "/dossiers",
    response_model=ResearchDossierOut,
    status_code=http_status.HTTP_202_ACCEPTED,
)
async def create_research_dossier(
    payload: ResearchDossierCreate, request: Request
) -> ResearchDossierOut:
    claim_operation(request, "phase3_research_dossier_create")
    try:
        return await _service(request).create_dossier(payload)
    except (ResearchNotFound, ResearchConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable dossier creation state.")


@router.get("/dossiers/{dossier_id}", response_model=ResearchDossierDetail)
async def get_research_dossier(dossier_id: uuid.UUID, request: Request) -> ResearchDossierDetail:
    try:
        return await _service(request).get_dossier(dossier_id)
    except (ResearchNotFound, ResearchConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable dossier retrieval state.")


@router.post(
    "/dossiers/{dossier_id}/pause",
    response_model=ResearchActionOut,
)
async def pause_research_dossier(dossier_id: uuid.UUID, request: Request) -> ResearchActionOut:
    claim_operation(request, "phase3_research_pause")
    try:
        return await _service(request).pause(dossier_id)
    except (ResearchNotFound, ResearchConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable pause state.")


@router.post(
    "/dossiers/{dossier_id}/resume",
    response_model=ResearchActionOut,
    status_code=http_status.HTTP_202_ACCEPTED,
)
async def resume_research_dossier(dossier_id: uuid.UUID, request: Request) -> ResearchActionOut:
    claim_operation(request, "phase3_research_resume")
    try:
        return await _service(request).resume(dossier_id)
    except (ResearchNotFound, ResearchConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable resume state.")


@router.post(
    "/dossiers/{dossier_id}/deepen",
    response_model=ResearchActionOut,
    status_code=http_status.HTTP_202_ACCEPTED,
)
async def deepen_research_dossier(dossier_id: uuid.UUID, request: Request) -> ResearchActionOut:
    claim_operation(request, "phase3_research_deepen")
    try:
        return await _service(request).deepen(dossier_id)
    except (ResearchNotFound, ResearchConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable deepen state.")


@router.post(
    "/dossiers/{dossier_id}/retry",
    response_model=ResearchActionOut,
    status_code=http_status.HTTP_202_ACCEPTED,
)
async def retry_research_dossier(dossier_id: uuid.UUID, request: Request) -> ResearchActionOut:
    claim_operation(request, "phase3_research_retry")
    try:
        return await _service(request).retry(dossier_id)
    except (ResearchNotFound, ResearchConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable retry state.")


@router.post("/dossiers/{dossier_id}/cancel", response_model=ResearchActionOut)
async def cancel_research_dossier(dossier_id: uuid.UUID, request: Request) -> ResearchActionOut:
    claim_operation(request, "phase3_research_cancel")
    try:
        return await _service(request).cancel(dossier_id)
    except (ResearchNotFound, ResearchConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable cancellation state.")


@router.post(
    "/dossiers/{dossier_id}/sources",
    response_model=ResearchSourceOut,
    status_code=http_status.HTTP_201_CREATED,
)
async def add_research_source(
    dossier_id: uuid.UUID, payload: ResearchSourceIn, request: Request
) -> ResearchSourceOut:
    claim_operation(request, "phase3_research_source_add")
    try:
        return await _service(request).add_source(dossier_id, payload)
    except (ResearchNotFound, ResearchConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable source creation state.")


@router.patch(
    "/dossiers/{dossier_id}/sources/{source_id}",
    response_model=ResearchSourceOut,
)
async def update_research_source(
    dossier_id: uuid.UUID,
    source_id: uuid.UUID,
    payload: ResearchSourceUpdate,
    request: Request,
) -> ResearchSourceOut:
    claim_operation(request, "phase3_research_source_update")
    try:
        return await _service(request).update_source_independence(dossier_id, source_id, payload)
    except (ResearchNotFound, ResearchConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable source update state.")


@router.post(
    "/dossiers/{dossier_id}/claims",
    response_model=ResearchClaimOut,
    status_code=http_status.HTTP_201_CREATED,
)
async def add_research_claim(
    dossier_id: uuid.UUID, payload: ResearchClaimCreate, request: Request
) -> ResearchClaimOut:
    claim_operation(request, "phase3_research_claim_add")
    try:
        return await _service(request).add_claim(dossier_id, payload)
    except (ResearchNotFound, ResearchConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable claim creation state.")


@router.patch(
    "/dossiers/{dossier_id}/claims/{claim_id}",
    response_model=ResearchClaimOut,
)
async def update_research_claim(
    dossier_id: uuid.UUID,
    claim_id: uuid.UUID,
    payload: ResearchClaimUpdate,
    request: Request,
) -> ResearchClaimOut:
    claim_operation(request, "phase3_research_claim_update")
    try:
        return await _service(request).update_claim(dossier_id, claim_id, payload)
    except (ResearchNotFound, ResearchConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable claim update state.")


@router.post("/dossiers/{dossier_id}/review", response_model=ResearchActionOut)
async def review_research_dossier(
    dossier_id: uuid.UUID,
    payload: ResearchReviewRequest,
    request: Request,
) -> ResearchActionOut:
    claim_operation(request, "phase3_research_human_review")
    try:
        return await _service(request).review(dossier_id, payload)
    except (ResearchNotFound, ResearchConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable review state.")


@router.get("/dossiers/{dossier_id}/export", response_model=ResearchExportOut)
async def export_research_dossier(dossier_id: uuid.UUID, request: Request) -> ResearchExportOut:
    try:
        return await _service(request).export_markdown(dossier_id)
    except (ResearchNotFound, ResearchConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable export state.")


@router.delete("/dossiers/{dossier_id}", status_code=http_status.HTTP_204_NO_CONTENT)
async def delete_research_dossier(dossier_id: uuid.UUID, request: Request) -> Response:
    claim_operation(request, "phase3_research_dossier_delete")
    try:
        await _service(request).delete_dossier(dossier_id)
    except (ResearchNotFound, ResearchConflict, ValueError) as exc:
        _raise_service_error(exc)
    return Response(status_code=http_status.HTTP_204_NO_CONTENT)

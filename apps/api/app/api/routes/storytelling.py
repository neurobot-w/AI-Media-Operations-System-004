from __future__ import annotations

import uuid
from typing import Any, cast

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi import status as http_status

from app.api.idempotency import claim_operation
from app.schemas.storytelling import (
    NarrativeRevisionIn,
    ScriptActionOut,
    ScriptApprovalIn,
    ScriptExportOut,
    ScriptImportIn,
    ScriptPageOut,
    ScriptProjectCreate,
    ScriptProjectDetail,
    ScriptProjectList,
    ScriptProjectOut,
    ScriptResearchRequestIn,
    ScriptResearchRequestOut,
    ScriptResearchResolutionIn,
    ScriptRevisionIn,
    ScriptVersionOut,
)
from app.storytelling.service import (
    DocumentaryScriptService,
    ScriptConflict,
    ScriptNotFound,
)

router = APIRouter(prefix="/scripts", tags=["phase4-documentary-writing"])


def _service(request: Request) -> DocumentaryScriptService:
    intelligence = request.app.state.intelligence_service
    return cast(DocumentaryScriptService, intelligence.storytelling)


def _raise_service_error(error: Exception) -> None:
    if isinstance(error, ScriptNotFound):
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail={"code": "script_not_found", "message": str(error)},
        ) from None
    if isinstance(error, ScriptConflict):
        raise HTTPException(
            status_code=http_status.HTTP_409_CONFLICT,
            detail={"code": "script_conflict", "message": str(error)},
        ) from None
    if isinstance(error, ValueError):
        raise HTTPException(
            status_code=http_status.HTTP_400_BAD_REQUEST,
            detail={"code": "invalid_script_input", "message": str(error)},
        ) from None
    raise error


@router.get("/projects", response_model=ScriptProjectList)
async def list_script_projects(
    request: Request,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    status: str | None = Query(default=None, max_length=40),
) -> ScriptProjectList:
    return await _service(request).list_projects(limit=limit, offset=offset, status=status)


@router.post(
    "/projects",
    response_model=ScriptProjectOut,
    status_code=http_status.HTTP_201_CREATED,
)
async def create_script_project(payload: ScriptProjectCreate, request: Request) -> ScriptProjectOut:
    claim_operation(request, "phase4_script_project_create")
    try:
        return await _service(request).create_project(payload)
    except (ScriptNotFound, ScriptConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable script project creation state.")


@router.post(
    "/projects/import",
    response_model=ScriptActionOut,
    status_code=http_status.HTTP_202_ACCEPTED,
)
async def import_script(payload: ScriptImportIn, request: Request) -> ScriptActionOut:
    """Take in a script written outside the system and queue its review."""
    claim_operation(request, "phase4_script_import")
    try:
        return await _service(request).import_script(payload)
    except (ScriptNotFound, ScriptConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable script import state.")


@router.get("/projects/{project_id}", response_model=ScriptProjectDetail)
async def get_script_project(project_id: uuid.UUID, request: Request) -> ScriptProjectDetail:
    try:
        return await _service(request).get_project(project_id)
    except (ScriptNotFound, ScriptConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable script project retrieval state.")


@router.post(
    "/projects/{project_id}/start",
    response_model=ScriptActionOut,
    status_code=http_status.HTTP_202_ACCEPTED,
)
async def start_script_project(project_id: uuid.UUID, request: Request) -> ScriptActionOut:
    claim_operation(request, "phase4_script_start")
    try:
        return await _service(request).start(project_id)
    except (ScriptNotFound, ScriptConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable script start state.")


@router.get("/projects/{project_id}/narrative")
async def get_narrative(project_id: uuid.UUID, request: Request) -> dict[str, Any]:
    try:
        return await _service(request).get_narrative(project_id)
    except (ScriptNotFound, ScriptConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable narrative retrieval state.")


@router.post(
    "/projects/{project_id}/narrative/approve",
    response_model=ScriptActionOut,
    status_code=http_status.HTTP_202_ACCEPTED,
)
async def approve_narrative(
    project_id: uuid.UUID,
    payload: ScriptApprovalIn,
    request: Request,
) -> ScriptActionOut:
    claim_operation(request, "phase4_narrative_approve")
    try:
        return await _service(request).approve_narrative(project_id, payload)
    except (ScriptNotFound, ScriptConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable narrative approval state.")


@router.post(
    "/projects/{project_id}/narrative/revise",
    response_model=ScriptActionOut,
    status_code=http_status.HTTP_202_ACCEPTED,
)
async def revise_narrative(
    project_id: uuid.UUID,
    payload: NarrativeRevisionIn,
    request: Request,
) -> ScriptActionOut:
    claim_operation(request, "phase4_narrative_revise")
    try:
        return await _service(request).revise_narrative(project_id, payload)
    except (ScriptNotFound, ScriptConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable narrative revision state.")


@router.get("/projects/{project_id}/versions", response_model=list[ScriptVersionOut])
async def list_script_versions(project_id: uuid.UUID, request: Request) -> list[ScriptVersionOut]:
    try:
        return await _service(request).get_versions(project_id)
    except (ScriptNotFound, ScriptConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable script version list state.")


@router.get("/versions/{version_id}", response_model=ScriptVersionOut)
async def get_script_version(version_id: uuid.UUID, request: Request) -> ScriptVersionOut:
    try:
        return await _service(request).get_version(version_id)
    except (ScriptNotFound, ScriptConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable script version retrieval state.")


@router.post(
    "/projects/{project_id}/revise",
    response_model=ScriptActionOut,
    status_code=http_status.HTTP_202_ACCEPTED,
)
async def revise_script(
    project_id: uuid.UUID,
    payload: ScriptRevisionIn,
    request: Request,
) -> ScriptActionOut:
    claim_operation(request, "phase4_script_revision")
    try:
        return await _service(request).revise_script(project_id, payload)
    except (ScriptNotFound, ScriptConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable script revision state.")


@router.get("/projects/{project_id}/scenes", response_model=ScriptPageOut)
async def get_scene_plan(project_id: uuid.UUID, request: Request) -> ScriptPageOut:
    try:
        return await _service(request).get_scenes(project_id)
    except (ScriptNotFound, ScriptConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable scene plan retrieval state.")


@router.get("/projects/{project_id}/integrity")
async def get_script_integrity(project_id: uuid.UUID, request: Request) -> dict[str, Any]:
    try:
        return await _service(request).get_integrity(project_id)
    except (ScriptNotFound, ScriptConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable script integrity state.")


@router.get("/projects/{project_id}/quality")
async def get_script_quality(project_id: uuid.UUID, request: Request) -> dict[str, Any]:
    """The editorial assessment: score, category scores, issues, repetition, history."""
    try:
        return await _service(request).get_quality(project_id)
    except (ScriptNotFound, ScriptConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable script quality state.")


@router.get(
    "/projects/{project_id}/research-requests", response_model=list[ScriptResearchRequestOut]
)
async def list_script_research_requests(
    project_id: uuid.UUID, request: Request
) -> list[ScriptResearchRequestOut]:
    try:
        return await _service(request).get_research_requests(project_id)
    except (ScriptNotFound, ScriptConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable supplemental research list state.")


@router.post(
    "/projects/{project_id}/research-requests",
    response_model=ScriptResearchRequestOut,
    status_code=http_status.HTTP_201_CREATED,
)
async def create_script_research_request(
    project_id: uuid.UUID,
    payload: ScriptResearchRequestIn,
    request: Request,
) -> ScriptResearchRequestOut:
    claim_operation(request, "phase4_script_research_request")
    try:
        return await _service(request).create_research_request(project_id, payload)
    except (ScriptNotFound, ScriptConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable supplemental research request state.")


@router.post(
    "/projects/{project_id}/research-requests/{request_id}/resolve",
    response_model=ScriptActionOut,
    status_code=http_status.HTTP_202_ACCEPTED,
)
async def resolve_script_research_request(
    project_id: uuid.UUID,
    request_id: uuid.UUID,
    payload: ScriptResearchResolutionIn,
    request: Request,
) -> ScriptActionOut:
    claim_operation(request, "phase4_script_research_resolve")
    try:
        return await _service(request).resolve_research_request(project_id, request_id, payload)
    except (ScriptNotFound, ScriptConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable supplemental research resolution state.")


@router.post("/projects/{project_id}/pause", response_model=ScriptActionOut)
async def pause_script_project(project_id: uuid.UUID, request: Request) -> ScriptActionOut:
    claim_operation(request, "phase4_script_pause")
    try:
        return await _service(request).pause(project_id)
    except (ScriptNotFound, ScriptConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable script pause state.")


@router.post(
    "/projects/{project_id}/resume",
    response_model=ScriptActionOut,
    status_code=http_status.HTTP_202_ACCEPTED,
)
async def resume_script_project(project_id: uuid.UUID, request: Request) -> ScriptActionOut:
    claim_operation(request, "phase4_script_resume")
    try:
        return await _service(request).resume(project_id)
    except (ScriptNotFound, ScriptConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable script resume state.")


@router.post(
    "/projects/{project_id}/retry",
    response_model=ScriptActionOut,
    status_code=http_status.HTTP_202_ACCEPTED,
)
async def retry_script_project(project_id: uuid.UUID, request: Request) -> ScriptActionOut:
    claim_operation(request, "phase4_script_retry")
    try:
        return await _service(request).retry(project_id)
    except (ScriptNotFound, ScriptConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable script retry state.")


@router.post("/projects/{project_id}/cancel", response_model=ScriptActionOut)
async def cancel_script_project(project_id: uuid.UUID, request: Request) -> ScriptActionOut:
    claim_operation(request, "phase4_script_cancel")
    try:
        return await _service(request).cancel(project_id)
    except (ScriptNotFound, ScriptConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable script cancellation state.")


@router.post(
    "/projects/{project_id}/approve",
    response_model=ScriptActionOut,
    status_code=http_status.HTTP_202_ACCEPTED,
)
async def approve_script(
    project_id: uuid.UUID, payload: ScriptApprovalIn, request: Request
) -> ScriptActionOut:
    claim_operation(request, "phase4_script_final_approval")
    try:
        return await _service(request).approve_project(project_id, payload)
    except (ScriptNotFound, ScriptConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable final approval state.")


@router.post("/projects/{project_id}/reject", response_model=ScriptActionOut)
async def reject_script(
    project_id: uuid.UUID, payload: ScriptApprovalIn, request: Request
) -> ScriptActionOut:
    claim_operation(request, "phase4_script_reject")
    try:
        return await _service(request).reject_project(project_id, payload)
    except (ScriptNotFound, ScriptConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable script rejection state.")


@router.post("/projects/{project_id}/request-changes", response_model=ScriptActionOut)
async def request_script_changes(
    project_id: uuid.UUID, payload: ScriptApprovalIn, request: Request
) -> ScriptActionOut:
    claim_operation(request, "phase4_script_request_changes")
    try:
        return await _service(request).request_changes(project_id, payload)
    except (ScriptNotFound, ScriptConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable script change request state.")


@router.get("/projects/{project_id}/export", response_model=ScriptExportOut)
async def export_script_project(project_id: uuid.UUID, request: Request) -> ScriptExportOut:
    try:
        return await _service(request).export_json(project_id)
    except (ScriptNotFound, ScriptConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable script export state.")

from __future__ import annotations

import uuid
from typing import Any, cast

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi import status as http_status

from app.api.idempotency import claim_operation
from app.schemas.visual import (
    Animation2DIn,
    Animation3DIn,
    ArchivalResearchIn,
    AssetReviewIn,
    AssetRightsReviewIn,
    DataVisualizationIn,
    ImageGenerationIn,
    MapRenderIn,
    ProjectApprovalIn,
    ScenePlanIn,
    StyleApprovalIn,
    StyleBibleGenerateIn,
    VisualAssetListOut,
    VisualAssetOut,
    VisualProjectCreateIn,
    VisualProjectListOut,
    VisualProjectOut,
    VisualProviderTestIn,
    VisualProviderTestOut,
    VisualRenderJobCreateIn,
    VisualRenderJobListOut,
    VisualRenderJobOut,
    VisualSceneListOut,
)
from app.visual.autopilot import approve_generated as visual_approve_generated
from app.visual.autopilot import auto_produce as visual_auto_produce
from app.visual.connectors import ArchivalConnectorError
from app.visual.service import (
    VisualConfigurationError,
    VisualConflict,
    VisualNotFound,
    VisualProductionService,
)

router = APIRouter(prefix="/visual", tags=["phase5-visual-production"])


def _service(request: Request) -> VisualProductionService:
    return cast(VisualProductionService, request.app.state.visual_service)


def _raise_service_error(error: Exception) -> None:
    if isinstance(error, VisualNotFound):
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail={"code": "visual_not_found", "message": str(error)},
        ) from None
    if isinstance(error, (VisualConflict, ValueError)):
        raise HTTPException(
            status_code=http_status.HTTP_409_CONFLICT
            if isinstance(error, VisualConflict)
            else http_status.HTTP_400_BAD_REQUEST,
            detail={"code": "visual_conflict", "message": str(error)},
        ) from None
    if isinstance(error, VisualConfigurationError):
        raise HTTPException(
            status_code=http_status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "visual_provider_not_configured", "message": str(error)},
        ) from None
    if isinstance(error, ArchivalConnectorError):
        raise HTTPException(
            status_code=http_status.HTTP_502_BAD_GATEWAY,
            detail={"code": "archival_provider_error", "message": str(error)},
        ) from None
    raise error


def _idempotency_key(request: Request) -> str | None:
    return request.headers.get("Idempotency-Key")


@router.get("/projects", response_model=VisualProjectListOut)
async def list_visual_projects(
    request: Request,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> VisualProjectListOut:
    return await _service(request).list_projects(limit=limit, offset=offset)


@router.post(
    "/projects",
    response_model=VisualProjectOut,
    status_code=http_status.HTTP_201_CREATED,
)
async def create_visual_project(
    payload: VisualProjectCreateIn, request: Request
) -> VisualProjectOut:
    claim_operation(request, "phase5_visual_project_create")
    try:
        return await _service(request).create_project(payload)
    except (VisualNotFound, VisualConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable visual project creation state.")


@router.get("/projects/{project_id}", response_model=VisualProjectOut)
async def get_visual_project(project_id: uuid.UUID, request: Request) -> VisualProjectOut:
    try:
        return await _service(request).get_project(project_id)
    except (VisualNotFound, VisualConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable visual project retrieval state.")


@router.post("/projects/{project_id}/plan")
async def plan_visual_project(project_id: uuid.UUID, request: Request) -> dict[str, Any]:
    claim_operation(request, "phase5_visual_project_plan")
    workflow = request.app.state.visual_workflow
    try:
        result = await workflow.execute(project_id)
        return dict(result)
    except (VisualNotFound, VisualConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable visual planning workflow state.")


@router.get("/projects/{project_id}/style")
async def get_visual_style(project_id: uuid.UUID, request: Request) -> dict[str, Any]:
    try:
        return await _service(request).get_style(project_id)
    except (VisualNotFound, VisualConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable visual style retrieval state.")


@router.post(
    "/projects/{project_id}/style/generate",
    status_code=http_status.HTTP_201_CREATED,
)
async def generate_visual_style(
    project_id: uuid.UUID,
    payload: StyleBibleGenerateIn,
    request: Request,
) -> dict[str, Any]:
    claim_operation(request, "phase5_visual_style_generate")
    try:
        return await _service(request).generate_style(
            project_id,
            payload.preferences,
            revision_note=payload.revision_note,
        )
    except (VisualNotFound, VisualConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable visual style generation state.")


@router.post("/projects/{project_id}/style/approve")
async def approve_visual_style(
    project_id: uuid.UUID,
    request: Request,
    payload: StyleApprovalIn | None = None,
) -> dict[str, Any]:
    claim_operation(request, "phase5_visual_style_approve")
    try:
        return await _service(request).approve_style(project_id, payload.note if payload else "")
    except (VisualNotFound, VisualConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable visual style approval state.")


@router.post(
    "/projects/{project_id}/style/revise",
    status_code=http_status.HTTP_201_CREATED,
)
async def revise_visual_style(
    project_id: uuid.UUID,
    payload: StyleBibleGenerateIn,
    request: Request,
) -> dict[str, Any]:
    claim_operation(request, "phase5_visual_style_revise")
    if not payload.revision_note.strip():
        raise HTTPException(
            status_code=http_status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "revision_note_required", "message": "A revision note is required."},
        )
    try:
        return await _service(request).generate_style(
            project_id,
            payload.preferences,
            revision_note=payload.revision_note,
        )
    except (VisualNotFound, VisualConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable visual style revision state.")


@router.get("/projects/{project_id}/scenes", response_model=VisualSceneListOut)
async def list_visual_scenes(project_id: uuid.UUID, request: Request) -> VisualSceneListOut:
    try:
        return await _service(request).get_scenes(project_id)
    except (VisualNotFound, VisualConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable visual scenes retrieval state.")


@router.post("/scenes/{scene_id}/plan", response_model=VisualAssetOut)
async def plan_visual_scene(
    scene_id: uuid.UUID,
    payload: ScenePlanIn,
    request: Request,
    visual_project_id: uuid.UUID = Query(),
) -> VisualAssetOut:
    claim_operation(request, "phase5_visual_scene_plan")
    try:
        return await _service(request).plan_scene(
            visual_project_id,
            scene_id,
            method_override=payload.method_override,
            note=payload.note,
        )
    except (VisualNotFound, VisualConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable visual scene planning state.")


@router.get("/projects/{project_id}/assets", response_model=VisualAssetListOut)
async def list_visual_assets(
    project_id: uuid.UUID,
    request: Request,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    status: str | None = Query(default=None, max_length=32),
) -> VisualAssetListOut:
    try:
        return VisualAssetListOut(
            **await _service(request).list_assets(
                project_id, limit=limit, offset=offset, status=status
            )
        )
    except (VisualNotFound, VisualConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable visual asset list state.")


@router.get("/assets/{asset_id}", response_model=VisualAssetOut)
async def get_visual_asset(asset_id: uuid.UUID, request: Request) -> VisualAssetOut:
    try:
        return await _service(request).get_asset(asset_id)
    except (VisualNotFound, VisualConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable visual asset retrieval state.")


@router.get("/assets/{asset_id}/file")
async def get_visual_asset_file(asset_id: uuid.UUID, request: Request) -> Response:
    try:
        data, content_type = await _service(request).get_asset_file(asset_id)
    except (VisualNotFound, VisualConflict, ValueError) as exc:
        _raise_service_error(exc)
    return Response(
        content=data,
        media_type=content_type,
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.post("/assets/{asset_id}/rights-review", response_model=VisualAssetOut)
async def review_visual_asset_rights(
    asset_id: uuid.UUID,
    payload: AssetRightsReviewIn,
    request: Request,
) -> VisualAssetOut:
    claim_operation(request, "phase5_visual_asset_rights_review")
    try:
        return await _service(request).review_rights(asset_id, payload)
    except (VisualNotFound, VisualConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable asset rights review state.")


@router.post("/assets/{asset_id}/review", response_model=VisualAssetOut)
async def review_visual_asset(
    asset_id: uuid.UUID,
    payload: AssetReviewIn,
    request: Request,
) -> VisualAssetOut:
    claim_operation(request, "phase5_visual_asset_review")
    try:
        return await _service(request).review_asset(asset_id, payload)
    except (VisualNotFound, VisualConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable visual asset review state.")


@router.post("/assets/{asset_id}/approve", response_model=VisualAssetOut)
async def approve_visual_asset(
    asset_id: uuid.UUID,
    request: Request,
    payload: StyleApprovalIn | None = None,
) -> VisualAssetOut:
    claim_operation(request, "phase5_visual_asset_approve")
    try:
        return await _service(request).review_asset(
            asset_id,
            AssetReviewIn(
                action="approve", note=payload.note if payload else "Approved after review."
            ),
        )
    except (VisualNotFound, VisualConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable visual asset approval state.")


@router.post("/assets/{asset_id}/reject", response_model=VisualAssetOut)
async def reject_visual_asset(
    asset_id: uuid.UUID,
    request: Request,
    payload: StyleApprovalIn | None = None,
) -> VisualAssetOut:
    claim_operation(request, "phase5_visual_asset_reject")
    try:
        note = payload.note if payload else "Rejected by human review."
        return await _service(request).review_asset(
            asset_id, AssetReviewIn(action="reject", note=note)
        )
    except (VisualNotFound, VisualConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable visual asset rejection state.")


@router.post(
    "/assets/generate-image",
    response_model=VisualRenderJobOut,
    status_code=http_status.HTTP_202_ACCEPTED,
)
async def generate_visual_image(payload: ImageGenerationIn, request: Request) -> VisualRenderJobOut:
    claim_operation(request, "phase5_visual_image_generate")
    try:
        return await _service(request).enqueue_image_generation(
            project_id=payload.visual_project_id,
            scene_id=payload.scene_id,
            user_direction=payload.user_direction,
            size=payload.size,
            quality=payload.quality,
            output_format=payload.output_format,
            confirm_cost=payload.confirm_cost,
            idempotency_key=_idempotency_key(request),
        )
    except (VisualNotFound, VisualConflict, VisualConfigurationError, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable visual image generation state.")


@router.post(
    "/assets/research-archival",
    response_model=list[VisualAssetOut],
    status_code=http_status.HTTP_201_CREATED,
)
async def research_archival_assets(
    payload: ArchivalResearchIn,
    request: Request,
) -> list[VisualAssetOut]:
    claim_operation(request, "phase5_visual_archival_search")
    try:
        return await _service(request).search_archival(
            project_id=payload.visual_project_id,
            scene_id=payload.scene_id,
            query=payload.query,
            provider=payload.provider,
            limit=payload.limit,
        )
    except (
        VisualNotFound,
        VisualConflict,
        VisualConfigurationError,
        ArchivalConnectorError,
        ValueError,
    ) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable archival search state.")


@router.get("/providers")
async def list_visual_providers(request: Request) -> dict[str, Any]:
    return await _service(request).get_providers()


@router.post("/providers/test", response_model=VisualProviderTestOut)
async def test_visual_provider(
    payload: VisualProviderTestIn,
    request: Request,
) -> VisualProviderTestOut:
    provider_status = await _service(request).get_providers()
    result = next(
        (item for item in provider_status["items"] if item["provider"] == payload.provider),
        None,
    )
    if result is None:
        raise HTTPException(
            status_code=404, detail={"code": "provider_not_found", "message": "Provider not found."}
        )
    return VisualProviderTestOut(
        provider=payload.provider,
        configured=bool(result["configured"]),
        status=str(result["status"]),
        live_request_made=False,
        message=(
            "Configuration and local executable discovery only; no live, billed provider request "
            "was made."
        ),
    )


@router.post(
    "/maps/generate",
    response_model=VisualRenderJobOut,
    status_code=http_status.HTTP_202_ACCEPTED,
)
async def generate_visual_map(payload: MapRenderIn, request: Request) -> VisualRenderJobOut:
    claim_operation(request, "phase5_visual_map_generate")
    try:
        return await _service(request).enqueue_map(
            project_id=payload.visual_project_id,
            scene_id=payload.scene_id,
            payload=payload.model_dump(mode="json", exclude={"visual_project_id", "scene_id"}),
            idempotency_key=_idempotency_key(request),
        )
    except (VisualNotFound, VisualConflict, VisualConfigurationError, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable visual map generation state.")


@router.post(
    "/visualizations/generate",
    response_model=VisualRenderJobOut,
    status_code=http_status.HTTP_202_ACCEPTED,
)
async def generate_data_visualization(
    payload: DataVisualizationIn,
    request: Request,
) -> VisualRenderJobOut:
    claim_operation(request, "phase5_visual_data_visualization")
    try:
        return await _service(request).enqueue_chart(
            project_id=payload.visual_project_id,
            scene_id=payload.scene_id,
            payload=payload.model_dump(mode="json", exclude={"visual_project_id", "scene_id"}),
            idempotency_key=_idempotency_key(request),
        )
    except (VisualNotFound, VisualConflict, VisualConfigurationError, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable data visualization state.")


@router.post(
    "/animations/2d",
    response_model=VisualRenderJobOut,
    status_code=http_status.HTTP_202_ACCEPTED,
)
async def enqueue_2d_animation(
    payload: Animation2DIn,
    request: Request,
) -> VisualRenderJobOut:
    claim_operation(request, "phase5_visual_animation_2d")
    try:
        return await _service(request).enqueue_2d_animation(
            project_id=payload.visual_project_id,
            scene_id=payload.scene_id,
            payload=payload.model_dump(
                mode="json", exclude={"visual_project_id", "scene_id", "template"}
            ),
            template=payload.template,
            idempotency_key=_idempotency_key(request),
        )
    except (VisualNotFound, VisualConflict, VisualConfigurationError, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable 2D animation state.")


@router.post(
    "/animations/3d",
    response_model=VisualRenderJobOut,
    status_code=http_status.HTTP_202_ACCEPTED,
)
async def enqueue_3d_animation(
    payload: Animation3DIn,
    request: Request,
) -> VisualRenderJobOut:
    claim_operation(request, "phase5_visual_animation_3d")
    try:
        return await _service(request).enqueue_3d_animation(
            project_id=payload.visual_project_id,
            scene_id=payload.scene_id,
            payload=payload.model_dump(mode="json", exclude={"visual_project_id", "scene_id"}),
            idempotency_key=_idempotency_key(request),
        )
    except (VisualNotFound, VisualConflict, VisualConfigurationError, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable 3D animation state.")


@router.post(
    "/render-jobs",
    response_model=VisualRenderJobOut,
    status_code=http_status.HTTP_202_ACCEPTED,
)
async def create_render_job(
    payload: VisualRenderJobCreateIn,
    request: Request,
) -> VisualRenderJobOut:
    claim_operation(request, "phase5_visual_render_job_create")
    try:
        return await _service(request).queue_asset_preview(
            payload.asset_id,
            idempotency_key=payload.idempotency_key or _idempotency_key(request),
        )
    except (VisualNotFound, VisualConflict, VisualConfigurationError, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable render job creation state.")


@router.get("/render-jobs", response_model=VisualRenderJobListOut)
async def list_render_jobs(
    request: Request,
    visual_project_id: uuid.UUID | None = None,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> VisualRenderJobListOut:
    return await _service(request).list_render_jobs(
        project_id=visual_project_id, limit=limit, offset=offset
    )


@router.get("/render-jobs/{job_id}", response_model=VisualRenderJobOut)
async def get_render_job(job_id: uuid.UUID, request: Request) -> VisualRenderJobOut:
    try:
        return await _service(request).get_render_job(job_id)
    except (VisualNotFound, VisualConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable render job retrieval state.")


@router.post("/render-jobs/{job_id}/cancel", response_model=VisualRenderJobOut)
async def cancel_render_job(job_id: uuid.UUID, request: Request) -> VisualRenderJobOut:
    claim_operation(request, "phase5_visual_render_job_cancel")
    try:
        return await _service(request).cancel_render_job(job_id)
    except (VisualNotFound, VisualConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable render job cancellation state.")


@router.post("/render-jobs/{job_id}/retry", response_model=VisualRenderJobOut)
async def retry_render_job(job_id: uuid.UUID, request: Request) -> VisualRenderJobOut:
    claim_operation(request, "phase5_visual_render_job_retry")
    try:
        return await _service(request).retry_render_job(job_id)
    except (VisualNotFound, VisualConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable render job retry state.")


@router.get("/assets/{asset_id}/quality")
async def get_visual_asset_quality(asset_id: uuid.UUID, request: Request) -> dict[str, Any]:
    try:
        return await _service(request).get_asset_quality(asset_id)
    except (VisualNotFound, VisualConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable visual QA retrieval state.")


@router.get("/projects/{project_id}/quality")
async def get_visual_project_quality(project_id: uuid.UUID, request: Request) -> dict[str, Any]:
    try:
        return await _service(request).get_project_quality(project_id)
    except (VisualNotFound, VisualConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable visual project QA retrieval state.")


@router.post("/projects/{project_id}/autopilot")
async def visual_autopilot(
    project_id: uuid.UUID,
    request: Request,
    include_archival: bool = Query(default=True),
) -> dict[str, Any]:
    """Configure every scene from the script: animated cards plus licensed stills."""
    claim_operation(request, "phase5_visual_autopilot")
    try:
        return await visual_auto_produce(
            _service(request), project_id, include_archival=include_archival
        )
    except (VisualNotFound, VisualConflict, VisualConfigurationError, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable visual autopilot state.")


@router.post("/projects/{project_id}/assets/approve-generated")
async def approve_generated_visuals(
    project_id: uuid.UUID,
    request: Request,
    payload: ProjectApprovalIn | None = None,
) -> dict[str, Any]:
    claim_operation(request, "phase5_visual_bulk_approve")
    try:
        return await visual_approve_generated(
            _service(request), project_id, payload.note if payload else ""
        )
    except (VisualNotFound, VisualConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable visual bulk approval state.")


@router.post("/projects/{project_id}/approve", response_model=VisualProjectOut)
async def approve_visual_project(
    project_id: uuid.UUID,
    payload: ProjectApprovalIn,
    request: Request,
) -> VisualProjectOut:
    claim_operation(request, "phase5_visual_project_approve")
    try:
        return await _service(request).approve_project(project_id, payload.note)
    except (VisualNotFound, VisualConflict, ValueError) as exc:
        _raise_service_error(exc)
    raise RuntimeError("Unreachable visual project approval state.")

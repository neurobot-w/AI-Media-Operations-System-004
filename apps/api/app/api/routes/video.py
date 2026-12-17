"""Phase 7 video editing API routes (Professional Video Editing Studio)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import Response as RawResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_database_session
from app.schemas.video import (
    VideoAnalysisOut,
    VideoApprovalIn,
    VideoApprovalListOut,
    VideoApprovalOut,
    VideoClipIn,
    VideoClipListOut,
    VideoClipOut,
    VideoClipUpdateIn,
    VideoFindingIn,
    VideoFindingOut,
    VideoFindingUpdateIn,
    VideoJobListOut,
    VideoJobOut,
    VideoPackageFileOut,
    VideoPackageIn,
    VideoPackageListOut,
    VideoPackageOut,
    VideoProfileOut,
    VideoProjectCreateIn,
    VideoProjectListOut,
    VideoProjectOut,
    VideoQualityOut,
    VideoReadinessOut,
    VideoRenderCancelOut,
    VideoRenderEnqueueIn,
    VideoSceneListOut,
    VideoSnapshotOut,
    VideoStatusOut,
    VideoSubtitleExportOut,
    VideoSubtitleGenerateOut,
    VideoSubtitleOut,
    VideoSubtitleSegmentPatchOut,
    VideoSubtitleSegmentUpdateIn,
    VideoTimelineOut,
    VideoTimelinePutIn,
    VideoVersionListOut,
    VideoVersionOut,
)
from app.video.autopilot import auto_assemble as video_auto_assemble
from app.video.autopilot import auto_produce as video_auto_produce
from app.video.processing import VideoProcessingError
from app.video.timeline import TimelineError
from app.video.workflow import VideoEditingService, VideoWorkflowError

router = APIRouter(prefix="/video", tags=["phase7-video-editing"])


async def _get_service(
    request: Request,
    session: AsyncSession = Depends(get_database_session),
) -> AsyncIterator[VideoEditingService]:
    service = VideoEditingService(session, settings=request.app.state.settings)
    try:
        yield service
    finally:
        await service.close()


VideoService = Depends(_get_service)


def _raise_video_error(error: Exception) -> None:
    if isinstance(error, VideoWorkflowError):
        raise HTTPException(
            status_code=error.status_code,
            detail={"code": error.code, "message": str(error)},
        ) from None
    if isinstance(error, (VideoProcessingError, TimelineError)):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "video_processing_error", "message": str(error)},
        ) from None
    if isinstance(error, ValueError):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "invalid_video_request", "message": str(error)},
        ) from None
    raise error


def _idempotency_key(request: Request, supplied: str | None) -> str | None:
    value = supplied or request.headers.get("Idempotency-Key")
    if value is not None and (not value.strip() or len(value) > 180):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "invalid_idempotency_key",
                "message": "Idempotency-Key must contain 1–180 characters.",
            },
        )
    return value.strip() if value else None


# ------------------------------------------------------------------- status


@router.get("/status", response_model=VideoStatusOut)
async def get_video_status(service: VideoEditingService = VideoService) -> VideoStatusOut:
    settings = service.settings
    caps = service.processor.capabilities()
    storage_mode = "s3" if settings.video_s3_bucket else "local"
    return VideoStatusOut(
        status="ok" if caps.get("ffmpeg") else "degraded",
        capabilities=caps,
        worker_enabled=bool(settings.video_worker_enabled),
        storage_mode=storage_mode,
    )


# ---------------------------------------------------------------- projects


@router.get("/projects", response_model=VideoProjectListOut)
async def list_video_projects(
    service: VideoEditingService = VideoService,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> VideoProjectListOut:
    rows = await service.list_projects(limit=limit, offset=offset)
    return VideoProjectListOut(
        items=[VideoProjectOut(**_project_payload(row)) for row in rows],
        total=await service.count_projects(),
    )


def _project_payload(project: Any) -> dict[str, Any]:
    from app.video.workflow import _project_dict

    return _project_dict(project)


@router.post("/projects", response_model=VideoProjectOut, status_code=status.HTTP_201_CREATED)
async def create_video_project(
    payload: VideoProjectCreateIn,
    service: VideoEditingService = VideoService,
) -> VideoProjectOut:
    try:
        project = await service.create_project(payload.model_dump())
    except Exception as exc:
        _raise_video_error(exc)
        raise
    return VideoProjectOut(**_project_payload(project))


@router.get("/projects/{project_id}", response_model=VideoProjectOut)
async def get_video_project(
    project_id: uuid.UUID, service: VideoEditingService = VideoService
) -> VideoProjectOut:
    try:
        project = await service.get_project(project_id)
    except Exception as exc:
        _raise_video_error(exc)
        raise
    return VideoProjectOut(**_project_payload(project))


@router.get("/projects/{project_id}/snapshot", response_model=VideoSnapshotOut)
async def get_video_snapshot(
    project_id: uuid.UUID, service: VideoEditingService = VideoService
) -> VideoSnapshotOut:
    try:
        project = await service.get_project(project_id)
        readiness = await service.readiness(project_id)
        timeline = await service.get_timeline(project_id)
        scenes = await service.list_scenes(project_id)
        try:
            subtitles = await service.get_subtitles(project_id)
        except VideoWorkflowError:
            subtitles = {"segments": [], "validation": None}
        renders = await service.list_renders(project_id)
        quality = await service.get_quality(project_id)
        packages = await service.list_packages(project_id)
        approvals = await service.list_approvals(project_id)
        profiles = await service.list_profiles()
        assembly_plan = project.assembly_plan or None
    except Exception as exc:
        _raise_video_error(exc)
        raise
    return VideoSnapshotOut(
        project=_project_payload(project),
        readiness=readiness,
        timeline=timeline,
        scenes=scenes,
        subtitles=subtitles,
        renders=renders,
        quality=quality,
        packages=packages,
        approvals=approvals,
        profiles=profiles,
        agent_analysis=assembly_plan,
        capabilities=service.processor.capabilities(),
    )


@router.get("/projects/{project_id}/readiness", response_model=VideoReadinessOut)
async def get_video_readiness(
    project_id: uuid.UUID, service: VideoEditingService = VideoService
) -> VideoReadinessOut:
    try:
        report = await service.readiness(project_id)
    except Exception as exc:
        _raise_video_error(exc)
        raise
    return VideoReadinessOut(**report)


@router.post("/projects/{project_id}/analysis", response_model=VideoAnalysisOut)
async def run_video_analysis(
    project_id: uuid.UUID, service: VideoEditingService = VideoService
) -> VideoAnalysisOut:
    try:
        result = await service.run_analysis(project_id)
    except Exception as exc:
        _raise_video_error(exc)
        raise
    return VideoAnalysisOut(**result)


@router.post("/projects/{project_id}/autopilot")
async def run_video_autopilot(
    project_id: uuid.UUID,
    produce: bool = Query(default=False),
    service: VideoEditingService = VideoService,
) -> dict[str, Any]:
    """Assemble the cut; with ``produce`` also caption it and start the final render."""
    try:
        if produce:
            return await video_auto_produce(service, project_id)
        return await video_auto_assemble(service, project_id)
    except Exception as exc:
        _raise_video_error(exc)
        raise


# ---------------------------------------------------------------- timeline


@router.get("/projects/{project_id}/timeline", response_model=VideoTimelineOut)
async def get_video_timeline(
    project_id: uuid.UUID, service: VideoEditingService = VideoService
) -> VideoTimelineOut:
    try:
        data = await service.get_timeline(project_id)
    except Exception as exc:
        _raise_video_error(exc)
        raise
    return VideoTimelineOut(**data)


@router.put("/projects/{project_id}/timeline", response_model=VideoTimelineOut)
async def put_video_timeline(
    project_id: uuid.UUID,
    payload: VideoTimelinePutIn,
    service: VideoEditingService = VideoService,
) -> dict[str, Any]:
    try:
        result = await service.put_timeline(
            project_id, payload.document, note=payload.note, actor="api_user"
        )
        timeline = await service.get_timeline(project_id)
    except Exception as exc:
        _raise_video_error(exc)
        raise
    return {**timeline, **result}


@router.get("/projects/{project_id}/timeline/versions", response_model=VideoVersionListOut)
async def list_video_versions(
    project_id: uuid.UUID,
    service: VideoEditingService = VideoService,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> VideoVersionListOut:
    try:
        data = await service.list_versions(project_id, limit=limit, offset=offset)
    except Exception as exc:
        _raise_video_error(exc)
        raise
    return VideoVersionListOut(**data)


@router.get(
    "/projects/{project_id}/timeline/versions/{version_id}",
    response_model=VideoVersionOut,
)
async def get_video_version(
    project_id: uuid.UUID,
    version_id: uuid.UUID,
    service: VideoEditingService = VideoService,
) -> VideoVersionOut:
    try:
        data = await service.get_version(project_id, version_id)
    except Exception as exc:
        _raise_video_error(exc)
        raise
    return VideoVersionOut(**data)


@router.post(
    "/projects/{project_id}/timeline/versions/{version_id}/restore",
    response_model=VideoVersionOut,
)
async def restore_video_version(
    project_id: uuid.UUID,
    version_id: uuid.UUID,
    service: VideoEditingService = VideoService,
) -> dict[str, Any]:
    try:
        result = await service.restore_version(project_id, version_id, actor="api_user")
        timeline = await service.get_timeline(project_id)
    except Exception as exc:
        _raise_video_error(exc)
        raise
    return {**timeline, **result}


@router.get("/projects/{project_id}/revisions")
async def list_video_revisions(
    project_id: uuid.UUID, service: VideoEditingService = VideoService
) -> dict[str, Any]:
    try:
        items = await service.list_revisions(project_id)
    except Exception as exc:
        _raise_video_error(exc)
        raise
    return {"items": items, "total": len(items)}


# ----------------------------------------------------------- scenes & clips


@router.get("/projects/{project_id}/scenes", response_model=VideoSceneListOut)
async def list_video_scenes(
    project_id: uuid.UUID, service: VideoEditingService = VideoService
) -> VideoSceneListOut:
    try:
        data = await service.list_scenes(project_id)
    except Exception as exc:
        _raise_video_error(exc)
        raise
    return VideoSceneListOut(**data)


@router.get("/projects/{project_id}/clips", response_model=VideoClipListOut)
async def list_video_clips(
    project_id: uuid.UUID,
    service: VideoEditingService = VideoService,
    version_id: uuid.UUID | None = None,
) -> VideoClipListOut:
    try:
        data = await service.list_clips(project_id, version_id=version_id)
    except Exception as exc:
        _raise_video_error(exc)
        raise
    return VideoClipListOut(**data)


@router.post(
    "/projects/{project_id}/clips",
    response_model=VideoClipOut,
    status_code=status.HTTP_201_CREATED,
)
async def add_video_clip(
    project_id: uuid.UUID,
    payload: VideoClipIn,
    service: VideoEditingService = VideoService,
) -> VideoClipOut:
    try:
        data = await service.add_clip(project_id, payload.model_dump(), actor="api_user")
    except Exception as exc:
        _raise_video_error(exc)
        raise
    return VideoClipOut(**data)


@router.patch("/projects/{project_id}/clips/{clip_id}", response_model=VideoClipOut)
async def update_video_clip(
    project_id: uuid.UUID,
    clip_id: uuid.UUID,
    payload: VideoClipUpdateIn,
    service: VideoEditingService = VideoService,
) -> VideoClipOut:
    try:
        data = await service.update_clip(
            project_id, clip_id, payload.model_dump(), actor="api_user"
        )
    except Exception as exc:
        _raise_video_error(exc)
        raise
    return VideoClipOut(**data)


@router.delete("/projects/{project_id}/clips/{clip_id}")
async def delete_video_clip(
    project_id: uuid.UUID,
    clip_id: uuid.UUID,
    service: VideoEditingService = VideoService,
) -> dict[str, Any]:
    try:
        return await service.delete_clip(project_id, clip_id, actor="api_user")
    except Exception as exc:
        _raise_video_error(exc)
        raise


# --------------------------------------------------------------- subtitles


@router.get("/projects/{project_id}/subtitles", response_model=VideoSubtitleOut)
async def get_video_subtitles(
    project_id: uuid.UUID,
    service: VideoEditingService = VideoService,
    version_id: uuid.UUID | None = None,
) -> VideoSubtitleOut:
    try:
        data = await service.get_subtitles(project_id, version_id=version_id)
    except Exception as exc:
        _raise_video_error(exc)
        raise
    return VideoSubtitleOut(**data)


@router.post("/projects/{project_id}/subtitles/generate", response_model=VideoSubtitleGenerateOut)
async def generate_video_subtitles(
    project_id: uuid.UUID, service: VideoEditingService = VideoService
) -> VideoSubtitleGenerateOut:
    try:
        data = await service.generate_subtitles(project_id, actor="api_user")
    except Exception as exc:
        _raise_video_error(exc)
        raise
    return VideoSubtitleGenerateOut(**data)


@router.patch(
    "/projects/{project_id}/subtitles/segments/{segment_id}",
    response_model=VideoSubtitleSegmentPatchOut,
)
async def update_video_subtitle_segment(
    project_id: uuid.UUID,
    segment_id: str,
    payload: VideoSubtitleSegmentUpdateIn,
    service: VideoEditingService = VideoService,
) -> dict[str, Any]:
    try:
        result = await service.update_subtitle_segment(
            project_id, segment_id, payload.model_dump(), actor="api_user"
        )
    except Exception as exc:
        _raise_video_error(exc)
        raise
    return result


@router.get("/projects/{project_id}/subtitles/export", response_model=VideoSubtitleExportOut)
async def export_video_subtitles(
    project_id: uuid.UUID, service: VideoEditingService = VideoService
) -> VideoSubtitleExportOut:
    try:
        data = await service.export_subtitles(project_id)
    except Exception as exc:
        _raise_video_error(exc)
        raise
    return VideoSubtitleExportOut(**data)


# ------------------------------------------------------------------ renders


@router.get("/profiles", response_model=list[VideoProfileOut])
async def list_video_profiles(service: VideoEditingService = VideoService) -> list[VideoProfileOut]:
    return [VideoProfileOut(**row) for row in await service.list_profiles()]


@router.post(
    "/projects/{project_id}/renders",
    response_model=VideoJobOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def enqueue_video_render(
    project_id: uuid.UUID,
    payload: VideoRenderEnqueueIn,
    request: Request,
    service: VideoEditingService = VideoService,
) -> VideoJobOut:
    try:
        data = await service.enqueue_render(
            project_id,
            payload.model_dump(),
            idempotency_key=_idempotency_key(request, None),
            actor="api_user",
        )
    except Exception as exc:
        _raise_video_error(exc)
        raise
    return VideoJobOut(**data)


@router.post(
    "/projects/{project_id}/preview",
    response_model=VideoJobOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def enqueue_video_preview(
    project_id: uuid.UUID,
    payload: VideoRenderEnqueueIn,
    request: Request,
    service: VideoEditingService = VideoService,
) -> VideoJobOut:
    """Scene/chapter/range preview render (proxy-quality fast turnaround)."""
    body = payload.model_dump()
    body["scope"] = "preview"
    if not body.get("profile_key"):
        body["profile_key"] = None
    try:
        data = await service.enqueue_render(
            project_id,
            body,
            idempotency_key=_idempotency_key(request, None),
            actor="api_user",
        )
    except Exception as exc:
        _raise_video_error(exc)
        raise
    return VideoJobOut(**data)


@router.get("/projects/{project_id}/renders", response_model=VideoJobListOut)
async def list_video_renders(
    project_id: uuid.UUID,
    service: VideoEditingService = VideoService,
    limit: int = Query(default=30, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> VideoJobListOut:
    try:
        data = await service.list_renders(project_id, limit=limit, offset=offset)
    except Exception as exc:
        _raise_video_error(exc)
        raise
    return VideoJobListOut(**data)


@router.get("/projects/{project_id}/renders/{job_id}", response_model=VideoJobOut)
async def get_video_render(
    project_id: uuid.UUID, job_id: uuid.UUID, service: VideoEditingService = VideoService
) -> VideoJobOut:
    try:
        data = await service.get_render(project_id, job_id)
    except Exception as exc:
        _raise_video_error(exc)
        raise
    return VideoJobOut(**data)


@router.post("/projects/{project_id}/renders/{job_id}/cancel", response_model=VideoRenderCancelOut)
async def cancel_video_render(
    project_id: uuid.UUID, job_id: uuid.UUID, service: VideoEditingService = VideoService
) -> VideoRenderCancelOut:
    try:
        data = await service.cancel_render(project_id, job_id)
    except Exception as exc:
        _raise_video_error(exc)
        raise
    return VideoRenderCancelOut(**data)


@router.post(
    "/projects/{project_id}/renders/{job_id}/retry",
    response_model=VideoJobOut,
    status_code=202,
)
async def retry_video_render(
    project_id: uuid.UUID,
    job_id: uuid.UUID,
    request: Request,
    service: VideoEditingService = VideoService,
) -> VideoJobOut:
    try:
        data = await service.retry_render(project_id, job_id, actor="api_user")
    except Exception as exc:
        _raise_video_error(exc)
        raise
    return VideoJobOut(**data)


# ---------------------------------------------------------- render outputs


@router.get("/projects/{project_id}/renders/{job_id}/outputs/{output_id}")
async def download_video_render_output(
    project_id: uuid.UUID,
    job_id: uuid.UUID,
    output_id: uuid.UUID,
    service: VideoEditingService = VideoService,
) -> RawResponse:
    try:
        data, content_type, filename = await service.read_render_output(
            project_id, job_id, output_id
        )
    except Exception as exc:
        _raise_video_error(exc)
        raise
    return RawResponse(
        content=data,
        media_type=content_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


# ------------------------------------------------------------------ quality


@router.get("/projects/{project_id}/quality", response_model=VideoQualityOut)
async def get_video_quality(
    project_id: uuid.UUID, service: VideoEditingService = VideoService
) -> VideoQualityOut:
    try:
        data = await service.get_quality(project_id)
    except Exception as exc:
        _raise_video_error(exc)
        raise
    return VideoQualityOut(**data)


@router.post(
    "/projects/{project_id}/quality/findings",
    response_model=VideoFindingOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_video_finding(
    project_id: uuid.UUID,
    payload: VideoFindingIn,
    service: VideoEditingService = VideoService,
) -> VideoFindingOut:
    try:
        data = await service.create_finding(project_id, payload.model_dump(), actor="api_user")
    except Exception as exc:
        _raise_video_error(exc)
        raise
    return VideoFindingOut(**data)


@router.patch(
    "/projects/{project_id}/quality/findings/{finding_id}",
    response_model=VideoFindingOut,
)
async def update_video_finding(
    project_id: uuid.UUID,
    finding_id: uuid.UUID,
    payload: VideoFindingUpdateIn,
    service: VideoEditingService = VideoService,
) -> VideoFindingOut:
    try:
        data = await service.update_finding(
            project_id, finding_id, payload.model_dump(exclude_none=True)
        )
    except Exception as exc:
        _raise_video_error(exc)
        raise
    return VideoFindingOut(**data)


# ------------------------------------------------------------- deliverables


@router.get("/projects/{project_id}/deliverables", response_model=VideoPackageListOut)
async def list_video_packages(
    project_id: uuid.UUID, service: VideoEditingService = VideoService
) -> VideoPackageListOut:
    try:
        data = await service.list_packages(project_id)
    except Exception as exc:
        _raise_video_error(exc)
        raise
    return VideoPackageListOut(**data)


@router.post(
    "/projects/{project_id}/deliverables",
    response_model=VideoPackageOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_video_package(
    project_id: uuid.UUID,
    payload: VideoPackageIn,
    service: VideoEditingService = VideoService,
) -> VideoPackageOut:
    try:
        data = await service.create_package(
            project_id, render_job_id=payload.render_job_id, actor="api_user"
        )
    except Exception as exc:
        _raise_video_error(exc)
        raise
    return VideoPackageOut(**data)


@router.get(
    "/projects/{project_id}/deliverables/{package_id}/files/{filename}",
    response_model=VideoPackageFileOut,
)
async def get_video_package_file(
    project_id: uuid.UUID,
    package_id: uuid.UUID,
    filename: str,
    service: VideoEditingService = VideoService,
) -> RawResponse:
    try:
        data, content_type, safe_name = await service.read_package_file(
            project_id, package_id, filename
        )
    except Exception as exc:
        _raise_video_error(exc)
        raise
    return RawResponse(
        content=data,
        media_type=content_type,
        headers={
            "Content-Disposition": f'attachment; filename="{safe_name}"',
            "Content-Length": str(len(data)),
            "X-Video-File": safe_name,
        },
    )


# ---------------------------------------------------------------- approvals


@router.get("/projects/{project_id}/presentation")
async def get_video_presentation(
    project_id: uuid.UUID, service: VideoEditingService = VideoService
) -> dict[str, Any]:
    """Thumbnail options and upload captions for the finished film (empty until made)."""
    try:
        return await service.get_presentation(project_id)
    except Exception as exc:
        _raise_video_error(exc)
        raise


@router.post("/projects/{project_id}/presentation")
async def build_video_presentation(
    project_id: uuid.UUID, service: VideoEditingService = VideoService
) -> dict[str, Any]:
    try:
        return await service.build_presentation(project_id)
    except Exception as exc:
        _raise_video_error(exc)
        raise


@router.post("/projects/{project_id}/presentation/choice")
async def choose_video_presentation(
    project_id: uuid.UUID,
    payload: dict[str, Any],
    service: VideoEditingService = VideoService,
) -> dict[str, Any]:
    try:
        return await service.choose_presentation(project_id, payload)
    except Exception as exc:
        _raise_video_error(exc)
        raise


@router.get("/projects/{project_id}/presentation/{name}")
async def download_video_thumbnail(
    project_id: uuid.UUID,
    name: str,
    download: bool = False,
    service: VideoEditingService = VideoService,
) -> RawResponse:
    try:
        data = await service.read_presentation_file(project_id, name)
    except Exception as exc:
        _raise_video_error(exc)
        raise
    headers = {"Cache-Control": "private, max-age=300"}
    if download:
        safe = "".join(ch for ch in name if ch.isalnum() or ch in "-_.") or "thumbnail.png"
        headers["Content-Disposition"] = f'attachment; filename="{safe}"'
    return RawResponse(content=data, media_type="image/png", headers=headers)


@router.get("/projects/{project_id}/approvals", response_model=VideoApprovalListOut)
async def list_video_approvals(
    project_id: uuid.UUID, service: VideoEditingService = VideoService
) -> VideoApprovalListOut:
    try:
        data = await service.list_approvals(project_id)
    except Exception as exc:
        _raise_video_error(exc)
        raise
    return VideoApprovalListOut(**data)


@router.post(
    "/projects/{project_id}/approvals",
    response_model=VideoApprovalOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_video_approval(
    project_id: uuid.UUID,
    payload: VideoApprovalIn,
    service: VideoEditingService = VideoService,
) -> VideoApprovalOut:
    try:
        data = await service.create_approval(project_id, payload.model_dump(), actor="api_user")
    except Exception as exc:
        _raise_video_error(exc)
        raise
    return VideoApprovalOut(**data)

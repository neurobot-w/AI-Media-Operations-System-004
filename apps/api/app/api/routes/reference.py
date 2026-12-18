"""Reference Studio API: upload references, run analysis, inspect results, manage profiles."""

from __future__ import annotations

import uuid
from typing import Any, cast
from urllib.parse import unquote

from fastapi import APIRouter, Body, Header, HTTPException, Query, Request
from fastapi import status as http_status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.reference.service import ReferenceConflict, ReferenceNotFound, ReferenceService

router = APIRouter(prefix="/reference", tags=["reference-intelligence"])

_MEDIA = {
    ".json": "application/json",
    ".jsonl": "application/x-ndjson",
    ".csv": "text/csv",
    ".md": "text/markdown",
    ".yaml": "application/yaml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
}


class AnalysisIn(BaseModel):
    start_seconds: float = Field(default=0.0, ge=0)
    # None analyses the whole file; an interval is still accepted for a quick look.
    end_seconds: float | None = Field(default=None, gt=0)
    ocr: bool = True
    transcript: bool = True
    profile_name: str = Field(default="", max_length=120)


class ProfileRevisionIn(BaseModel):
    changes: dict[str, Any]
    notes: str = Field(default="", max_length=2000)


class AssignmentIn(BaseModel):
    style_profile_id: uuid.UUID | None = None
    overrides: dict[str, Any] = Field(default_factory=dict)


def _service(request: Request) -> ReferenceService:
    return cast(ReferenceService, request.app.state.reference_service)


def _raise(error: Exception) -> None:
    if isinstance(error, ReferenceNotFound):
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail={"code": "reference_not_found", "message": str(error)},
        ) from None
    if isinstance(error, ReferenceConflict):
        raise HTTPException(
            status_code=http_status.HTTP_409_CONFLICT,
            detail={"code": "reference_conflict", "message": str(error)},
        ) from None
    if isinstance(error, ValueError):
        raise HTTPException(
            status_code=http_status.HTTP_400_BAD_REQUEST,
            detail={"code": "reference_invalid", "message": str(error)},
        ) from None
    raise error


@router.post("/videos", status_code=http_status.HTTP_201_CREATED)
async def upload_reference(
    request: Request,
    filename: str = Header(alias="X-Reference-Filename", max_length=255),
    title: str = Header(default="", alias="X-Reference-Title", max_length=240),
    source_url: str = Header(default="", alias="X-Reference-Source-Url", max_length=500),
    url_offset: float = Header(default=0.0, alias="X-Reference-Url-Offset", ge=0),
) -> dict[str, Any]:
    """Stream a reference video to storage. It is analysed, never used as footage."""
    try:
        return await _service(request).register_upload(
            # The dashboard percent-encodes these headers so non-ASCII titles survive.
            title=unquote(title) or unquote(filename),
            filename=unquote(filename),
            chunks=request.stream(),
            source_url=source_url or None,
            url_offset_seconds=url_offset,
        )
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
        raise


@router.get("/videos")
async def list_references(request: Request) -> dict[str, Any]:
    return {"items": await _service(request).list_videos()}


@router.post("/videos/{video_id}/analyses", status_code=http_status.HTTP_202_ACCEPTED)
async def start_analysis(request: Request, video_id: uuid.UUID, body: AnalysisIn) -> dict[str, Any]:
    try:
        return await _service(request).enqueue_analysis(
            video_id,
            start=body.start_seconds,
            end=body.end_seconds,
            options=body.model_dump(),
        )
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
        raise


@router.get("/diagnostics")
async def diagnostics(request: Request) -> dict[str, Any]:
    """Worker, queue, storage and tool health for the Reference Studio."""
    return await _service(request).diagnostics()


@router.get("/analyses")
async def list_analyses(request: Request, video_id: uuid.UUID | None = None) -> dict[str, Any]:
    return {"items": await _service(request).list_jobs(video_id)}


@router.get("/analyses/{job_id}")
async def get_analysis(request: Request, job_id: uuid.UUID) -> dict[str, Any]:
    try:
        return await _service(request).get_job(job_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
        raise


@router.post("/analyses/{job_id}/cancel")
async def cancel_analysis(request: Request, job_id: uuid.UUID) -> dict[str, Any]:
    try:
        return await _service(request).cancel_job(job_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
        raise


@router.post("/analyses/{job_id}/retry")
async def retry_analysis(request: Request, job_id: uuid.UUID) -> dict[str, Any]:
    try:
        return await _service(request).retry_job(job_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
        raise


@router.get("/analyses/{job_id}/artifacts")
async def list_artifacts(request: Request, job_id: uuid.UUID) -> dict[str, Any]:
    try:
        return await _service(request).artifacts(job_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
        raise


@router.get("/analyses/{job_id}/files/{name:path}")
async def artifact_file(request: Request, job_id: uuid.UUID, name: str) -> FileResponse:
    try:
        path = await _service(request).artifact_path(job_id, name)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
        raise
    return FileResponse(
        path,
        media_type=_MEDIA.get(path.suffix, "application/octet-stream"),
        filename=path.name,
        content_disposition_type="inline",
    )


@router.get("/analyses/{job_id}/shots")
async def analysis_shots(request: Request, job_id: uuid.UUID) -> dict[str, Any]:
    try:
        return {"items": await _service(request).shots(job_id)}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
        raise


@router.get("/analyses/{job_id}/frames")
async def analysis_frames(
    request: Request,
    job_id: uuid.UUID,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=200, ge=1, le=2000),
) -> dict[str, Any]:
    try:
        return await _service(request).jsonl(
            job_id, "frame_observations.jsonl", offset=offset, limit=limit
        )
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
        raise


@router.get("/analyses/{job_id}/text")
async def analysis_text(
    request: Request,
    job_id: uuid.UUID,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=500, ge=1, le=2000),
) -> dict[str, Any]:
    try:
        return await _service(request).jsonl(
            job_id, "screen_text.jsonl", offset=offset, limit=limit
        )
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
        raise


@router.get("/analyses/{job_id}/audio")
async def analysis_audio(request: Request, job_id: uuid.UUID) -> dict[str, Any]:
    service = _service(request)
    try:
        events = await service.jsonl(job_id, "audio_events.jsonl", offset=0, limit=5000)
        transcript = await service.json_artifact(job_id, "transcript_words.json")
        sync = await service.json_artifact(job_id, "av_synchronization.json")
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
        raise
    return {"events": events["items"], "transcript": transcript, "sync": sync}


@router.get("/profiles")
async def list_profiles(request: Request) -> dict[str, Any]:
    return {"items": await _service(request).list_profiles()}


@router.post("/profiles", status_code=http_status.HTTP_201_CREATED)
async def import_profile(request: Request, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    try:
        return await _service(request).import_profile(body, notes="Imported through the API.")
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
        raise


@router.post("/profiles/bundled")
async def seed_bundled(request: Request) -> dict[str, Any]:
    """Import the profiles that ship with the code as drafts (skips names already present)."""
    return {"created": await _service(request).seed_bundled()}


class BibleIn(BaseModel):
    profile_ids: list[uuid.UUID] = Field(min_length=1, max_length=8)
    name: str = Field(default="neuro-documentary", max_length=120)


@router.post("/style-bible", status_code=http_status.HTTP_201_CREATED)
async def build_style_bible(request: Request, body: BibleIn) -> dict[str, Any]:
    """Combine analysed references into one versioned, two-layer style bible."""
    try:
        return await _service(request).build_style_bible(body.profile_ids, name=body.name)
    except (ReferenceNotFound, ReferenceConflict) as error:
        _raise(error)
        raise
    except ValueError as error:
        raise HTTPException(
            status_code=http_status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "style_bible_invalid", "message": str(error)},
        ) from None


@router.get("/profiles/{profile_id}/bible")
async def profile_bible(request: Request, profile_id: uuid.UUID) -> dict[str, Any]:
    try:
        return {"markdown": await _service(request).bible_markdown(profile_id)}
    except (ReferenceNotFound, ReferenceConflict) as error:
        _raise(error)
        raise


@router.get("/profiles/compare")
async def compare_profiles(request: Request, a: uuid.UUID, b: uuid.UUID) -> dict[str, Any]:
    try:
        return await _service(request).compare_profiles(a, b)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
        raise


@router.get("/profiles/{profile_id}")
async def get_profile(request: Request, profile_id: uuid.UUID) -> dict[str, Any]:
    try:
        return await _service(request).get_profile(profile_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
        raise


@router.post("/profiles/{profile_id}/revisions", status_code=http_status.HTTP_201_CREATED)
async def revise_profile(
    request: Request, profile_id: uuid.UUID, body: ProfileRevisionIn
) -> dict[str, Any]:
    try:
        return await _service(request).revise_profile(profile_id, body.changes, notes=body.notes)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
        raise


@router.post("/profiles/{profile_id}/approve")
async def approve_profile(request: Request, profile_id: uuid.UUID) -> dict[str, Any]:
    try:
        return await _service(request).approve_profile(profile_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
        raise


@router.post("/profiles/{profile_id}/default")
async def default_profile(request: Request, profile_id: uuid.UUID) -> dict[str, Any]:
    try:
        return await _service(request).set_default(profile_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
        raise


@router.delete("/profiles/default", status_code=http_status.HTTP_204_NO_CONTENT)
async def clear_default(request: Request) -> None:
    await _service(request).clear_default()


@router.get("/projects/{visual_project_id}/profile")
async def project_profile(request: Request, visual_project_id: uuid.UUID) -> dict[str, Any]:
    return await _service(request).project_assignment(visual_project_id)


@router.put("/projects/{visual_project_id}/profile")
async def assign_profile(
    request: Request, visual_project_id: uuid.UUID, body: AssignmentIn
) -> dict[str, Any]:
    try:
        return await _service(request).assign(
            visual_project_id, body.style_profile_id, body.overrides
        )
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
        raise

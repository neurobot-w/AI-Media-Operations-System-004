"""Section Production Studio API: productions, sections, approval, revision, assets."""

from __future__ import annotations

import mimetypes
import uuid
from typing import Any, cast

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.sections.service import SectionError, SectionService

router = APIRouter(prefix="/sections", tags=["section-production"])


class VoiceIn(BaseModel):
    provider: str = Field(default="pocket", max_length=40)
    voice_id: str = Field(default="", max_length=200)
    model_id: str = Field(default="", max_length=120)


class ProductionIn(BaseModel):
    title: str = Field(default="", max_length=500)
    script_text: str | None = Field(default=None, max_length=400_000)
    script_version_id: uuid.UUID | None = None
    section_seconds: float = Field(default=20.0, ge=5, le=120)
    style_profile_id: uuid.UUID | None = None
    voice: VoiceIn | None = None
    creative_brief: dict[str, Any] = Field(default_factory=dict)
    rights_policy: dict[str, Any] = Field(default_factory=dict)


class ApproveIn(BaseModel):
    note: str = Field(default="", max_length=2000)
    acknowledge_failures: bool = False


class RevisionIn(BaseModel):
    instructions: str = Field(default="", max_length=4000)
    overrides: dict[str, Any] = Field(default_factory=dict)


class AuditionIn(BaseModel):
    voice: VoiceIn
    text: str = Field(default="This is how the documentary will sound.", max_length=300)


def _service(request: Request) -> SectionService:
    return cast(SectionService, request.app.state.sections_service)


def _fail(error: SectionError) -> None:
    raise HTTPException(
        status_code=error.status, detail={"code": "section_production", "message": str(error)}
    ) from None


@router.get("/diagnostics")
async def diagnostics(request: Request) -> dict[str, Any]:
    return await _service(request).diagnostics()


@router.get("/voices")
async def voices(request: Request) -> dict[str, Any]:
    return _service(request).voices()


@router.post("/voices/audition", status_code=202)
async def audition(request: Request, body: AuditionIn) -> dict[str, Any]:
    """Queue a short sample in a voice; speaking never happens inside the request."""
    return await _service(request).request_audition(body.voice.model_dump(), body.text)


@router.get("/voices/audition/{audition_id}")
async def audition_status(request: Request, audition_id: str) -> dict[str, Any]:
    return _service(request).audition(audition_id)


@router.get("/productions")
async def list_productions(request: Request) -> dict[str, Any]:
    return {"productions": await _service(request).list_productions()}


@router.post("/productions", status_code=201)
async def create_production(request: Request, body: ProductionIn) -> dict[str, Any]:
    if not body.script_text and body.script_version_id is None:
        raise HTTPException(
            status_code=422,
            detail={"code": "script_required", "message": "Choose a script or paste one."},
        )
    try:
        return await _service(request).create_production(
            title=body.title,
            script_text=body.script_text,
            script_version_id=body.script_version_id,
            section_seconds=body.section_seconds,
            style_profile_id=body.style_profile_id,
            voice=body.voice.model_dump() if body.voice else None,
            creative_brief=body.creative_brief,
            rights_policy=body.rights_policy,
        )
    except SectionError as error:
        _fail(error)
        raise


@router.get("/scripts")
async def scripts(request: Request) -> dict[str, Any]:
    return {"scripts": await _service(request).approved_scripts()}


@router.get("/productions/{production_id}")
async def get_production(request: Request, production_id: uuid.UUID) -> dict[str, Any]:
    try:
        return await _service(request).get_production(production_id)
    except SectionError as error:
        _fail(error)
        raise


@router.get("/productions/{production_id}/assets")
async def production_assets(
    request: Request, production_id: uuid.UUID, selected: bool = False
) -> dict[str, Any]:
    return {"assets": await _service(request).assets(production_id, selected_only=selected)}


@router.get("/productions/{production_id}/artifacts")
async def production_artifacts(request: Request, production_id: uuid.UUID) -> dict[str, Any]:
    try:
        return await _service(request).artifacts(production_id)
    except SectionError as error:
        _fail(error)
        raise


@router.post("/productions/{production_id}/approve-final")
async def approve_final(
    request: Request, production_id: uuid.UUID, body: ApproveIn
) -> dict[str, Any]:
    try:
        return await _service(request).approve_final(
            production_id, note=body.note, acknowledge_failures=body.acknowledge_failures
        )
    except SectionError as error:
        _fail(error)
        raise


@router.post("/productions/{production_id}/assemble", status_code=202)
async def assemble(request: Request, production_id: uuid.UUID) -> dict[str, Any]:
    try:
        return await _service(request).reassemble(production_id)
    except SectionError as error:
        _fail(error)
        raise


@router.post("/productions/{production_id}/cleanup")
async def cleanup(request: Request, production_id: uuid.UUID) -> dict[str, Any]:
    return await _service(request).cleanup(production_id)


@router.get("/sections/{section_id}")
async def get_section(request: Request, section_id: uuid.UUID) -> dict[str, Any]:
    try:
        return await _service(request).get_section(section_id)
    except SectionError as error:
        _fail(error)
        raise


@router.get("/sections/{section_id}/versions/{version}")
async def get_version(request: Request, section_id: uuid.UUID, version: int) -> dict[str, Any]:
    try:
        return await _service(request).get_version(section_id, version)
    except SectionError as error:
        _fail(error)
        raise


@router.get("/sections/{section_id}/compare")
async def compare(request: Request, section_id: uuid.UUID, a: int, b: int) -> dict[str, Any]:
    try:
        return await _service(request).compare(section_id, a, b)
    except SectionError as error:
        _fail(error)
        raise


@router.post("/sections/{section_id}/approve")
async def approve(request: Request, section_id: uuid.UUID, body: ApproveIn) -> dict[str, Any]:
    try:
        return await _service(request).approve(
            section_id, note=body.note, acknowledge_failures=body.acknowledge_failures
        )
    except SectionError as error:
        _fail(error)
        raise


@router.post("/sections/{section_id}/revision", status_code=202)
async def revision(request: Request, section_id: uuid.UUID, body: RevisionIn) -> dict[str, Any]:
    try:
        return await _service(request).request_revision(
            section_id, instructions=body.instructions, overrides=body.overrides
        )
    except SectionError as error:
        _fail(error)
        raise


@router.post("/sections/{section_id}/retry", status_code=202)
async def retry(request: Request, section_id: uuid.UUID) -> dict[str, Any]:
    try:
        return await _service(request).retry(section_id)
    except SectionError as error:
        _fail(error)
        raise


@router.post("/sections/{section_id}/cancel")
async def cancel(request: Request, section_id: uuid.UUID) -> dict[str, Any]:
    try:
        return await _service(request).cancel(section_id)
    except SectionError as error:
        _fail(error)
        raise


@router.get("/files/{key:path}")
async def production_file(request: Request, key: str) -> FileResponse:
    try:
        path = _service(request).path(key)
    except SectionError as error:
        _fail(error)
        raise
    if not path.is_file():
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "No file."})
    media = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return FileResponse(path, media_type=media, filename=path.name)

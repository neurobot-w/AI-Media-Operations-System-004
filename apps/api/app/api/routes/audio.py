from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_database_session
from app.audio import autopilot as audio_autopilot
from app.audio.autopilot import AutopilotError
from app.audio.processing import AudioProcessingError
from app.audio.providers import AudioProviderError, AudioProviderNotConfigured
from app.audio.workflow import AudioProductionService, AudioWorkflowError, utcnow
from app.schemas.audio import (
    AudioAssetOut,
    AudioAssetRightsIn,
    AudioCueGenerateIn,
    AudioCueIn,
    AudioCueOut,
    AudioCueUpdateIn,
    AudioJobCancelOut,
    AudioJobOut,
    AudioMixSettingsIn,
    AudioNarrationGenerateIn,
    AudioNarrationOut,
    AudioProjectCreateIn,
    AudioProjectListOut,
    AudioProjectOut,
    AudioProjectSnapshotOut,
    AudioPronunciationIn,
    AudioPronunciationOut,
    AudioPronunciationReviewIn,
    AudioQualityReviewOut,
    AudioReviewIn,
    AudioRightsIn,
    AudioRightsOut,
    AudioRightsReviewIn,
    AudioRightsReviewMasterIn,
    AudioStyleCreateIn,
    AudioStyleOut,
    AudioTimelineEntryIn,
    AudioTimelineEntryOut,
    AudioTimelineEntryUpdateIn,
    AudioUploadOut,
    AudioVoiceAuditionOut,
    AudioVoiceProfileOut,
    VoiceAuditionIn,
    VoiceCandidateIn,
)

router = APIRouter(prefix="/audio", tags=["phase6-audio-production"])


async def _get_service(
    request: Request,
    session: AsyncSession = Depends(get_database_session),
) -> AsyncIterator[AudioProductionService]:
    service = AudioProductionService(session, settings=request.app.state.settings)
    try:
        yield service
    finally:
        await service.close()


AudioService = Depends(_get_service)


def _raise_audio_error(error: Exception) -> None:
    if isinstance(error, AutopilotError):
        raise HTTPException(
            status_code=error.status_code,
            detail={"code": "audio_autopilot_error", "message": str(error)},
        ) from None
    if isinstance(error, AudioWorkflowError):
        raise HTTPException(
            status_code=error.status_code,
            detail={"code": "audio_workflow_error", "message": str(error)},
        ) from None
    if isinstance(error, AudioProviderNotConfigured):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": error.category, "message": str(error)},
        ) from None
    if isinstance(error, AudioProviderError):
        code = (
            "audio_provider_rate_limited"
            if error.category == "rate_limited"
            else "audio_provider_error"
        )
        status_code = (
            status.HTTP_429_TOO_MANY_REQUESTS
            if error.category == "rate_limited"
            else status.HTTP_502_BAD_GATEWAY
        )
        raise HTTPException(
            status_code=status_code,
            detail={"code": code, "message": str(error)},
        ) from None
    if isinstance(error, AudioProcessingError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "audio_processing_error",
                "message": (
                    "Audio processing did not complete. Review the job result and retry "
                    "after correcting the media or FFmpeg setup."
                ),
            },
        ) from None
    if isinstance(error, ValueError):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "invalid_audio_request", "message": str(error)},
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


@router.get("/status")
async def get_audio_status(service: AudioProductionService = AudioService) -> dict[str, Any]:
    try:
        return await service.provider_status()
    except Exception as exc:
        _raise_audio_error(exc)
    raise RuntimeError("Unreachable audio status state.")


@router.get("/projects", response_model=AudioProjectListOut)
async def list_audio_projects(
    service: AudioProductionService = AudioService,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> AudioProjectListOut:
    rows = await service.list_projects(limit=limit, offset=offset)
    return AudioProjectListOut(items=rows, total=await service.count_projects())


@router.post("/projects", response_model=AudioProjectOut, status_code=status.HTTP_201_CREATED)
async def create_audio_project(
    payload: AudioProjectCreateIn,
    service: AudioProductionService = AudioService,
) -> AudioProjectOut:
    try:
        project = await service.create_project(
            payload.script_project_id,
            visual_project_id=payload.visual_project_id,
            title=payload.title,
        )
        return AudioProjectOut.model_validate(project)
    except Exception as exc:
        _raise_audio_error(exc)
    raise RuntimeError("Unreachable audio project creation state.")


@router.get("/projects/{project_id}", response_model=AudioProjectSnapshotOut)
async def get_audio_project(
    project_id: uuid.UUID,
    service: AudioProductionService = AudioService,
) -> AudioProjectSnapshotOut:
    try:
        snapshot = await service.get_project_snapshot(project_id)
        return AudioProjectSnapshotOut.model_validate(snapshot)
    except Exception as exc:
        _raise_audio_error(exc)
    raise RuntimeError("Unreachable audio project snapshot state.")


@router.post(
    "/projects/{project_id}/style",
    response_model=AudioStyleOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_audio_style(
    project_id: uuid.UUID,
    payload: AudioStyleCreateIn,
    service: AudioProductionService = AudioService,
) -> AudioStyleOut:
    try:
        style = await service.create_style(
            project_id, preferences=payload.preferences, revision_note=payload.revision_note
        )
        return AudioStyleOut.model_validate(style)
    except Exception as exc:
        _raise_audio_error(exc)
    raise RuntimeError("Unreachable audio style state.")


@router.post("/projects/{project_id}/style/approve", response_model=AudioStyleOut)
async def approve_audio_style(
    project_id: uuid.UUID,
    payload: AudioReviewIn,
    service: AudioProductionService = AudioService,
) -> AudioStyleOut:
    if not payload.approved:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "invalid_style_review",
                "message": "Use a revised draft instead of rejecting and approving the same style.",
            },
        )
    try:
        style = await service.approve_style(project_id, note=payload.note)
        return AudioStyleOut.model_validate(style)
    except Exception as exc:
        _raise_audio_error(exc)
    raise RuntimeError("Unreachable style approval state.")


@router.get("/providers/{provider_name}/voices")
async def list_provider_voices(
    provider_name: str,
    service: AudioProductionService = AudioService,
    language: str = Query(default="en", min_length=2, max_length=48),
) -> dict[str, Any]:
    try:
        voices = await service.get_provider_voices(provider_name, language=language)
        return {
            "provider": provider_name,
            "voices": voices,
            "metadata_only": True,
            "human_audition_required": True,
        }
    except Exception as exc:
        _raise_audio_error(exc)
    raise RuntimeError("Unreachable provider voice state.")


@router.post(
    "/projects/{project_id}/voices",
    response_model=AudioVoiceProfileOut,
    status_code=status.HTTP_201_CREATED,
)
async def add_voice_profile(
    project_id: uuid.UUID,
    payload: VoiceCandidateIn,
    service: AudioProductionService = AudioService,
) -> AudioVoiceProfileOut:
    try:
        if payload.provider == "self_recorded":
            profile = await audio_autopilot.ensure_house_profile(service, project_id)
            if profile is None:
                raise audio_autopilot.AutopilotError(
                    "Record and save your voice first, then add it here.", 409
                )
            return AudioVoiceProfileOut.model_validate(profile)
        profile = await service.create_voice_profile_from_candidate(
            project_id,
            provider_name=payload.provider,
            voice_id=payload.voice_id,
            name=payload.name,
            language=payload.language,
            accent=payload.accent,
            direction=payload.direction,
            rights_details=payload.rights_details,
            is_cloned=payload.is_cloned,
            consent_documented=payload.consent_documented,
            likeness_rights_documented=payload.likeness_rights_documented,
        )
        return AudioVoiceProfileOut.model_validate(profile)
    except Exception as exc:
        _raise_audio_error(exc)
    raise RuntimeError("Unreachable voice-profile state.")


@router.post("/projects/{project_id}/voices/auditions", status_code=status.HTTP_202_ACCEPTED)
async def request_voice_audition(
    project_id: uuid.UUID,
    payload: VoiceAuditionIn,
    request: Request,
    service: AudioProductionService = AudioService,
) -> dict[str, Any]:
    try:
        audition, job = await service.request_voice_audition(
            project_id,
            provider_name=payload.provider,
            voice_id=payload.voice_id,
            language=payload.language,
            accent=payload.accent,
            passage=payload.passage
            or (
                "History is not a straight line. This account distinguishes what the "
                "record shows from what remains uncertain."
            ),
            confirm_unknown_cost=payload.confirm_unknown_cost,
            idempotency_key=_idempotency_key(request, None),
        )
        return {
            "audition": AudioVoiceAuditionOut.model_validate(audition),
            "job": AudioJobOut.model_validate(job),
        }
    except Exception as exc:
        _raise_audio_error(exc)
    raise RuntimeError("Unreachable voice audition state.")


@router.post("/projects/{project_id}/narrations/{narration_id}/prepare")
async def prepare_narration_text(
    project_id: uuid.UUID,
    narration_id: uuid.UUID,
    service: AudioProductionService = AudioService,
) -> dict[str, Any]:
    try:
        return await service.prepare_text(project_id, narration_id)
    except Exception as exc:
        _raise_audio_error(exc)
    raise RuntimeError("Unreachable narration preparation state.")


@router.get("/projects/{project_id}/narrations/{narration_id}/pronunciation-suggestions")
async def suggest_pronunciations(
    project_id: uuid.UUID,
    narration_id: uuid.UUID,
    service: AudioProductionService = AudioService,
    language: str = Query(default="en", min_length=2, max_length=48),
) -> dict[str, Any]:
    try:
        suggestions = await service.suggest_pronunciations(
            project_id, narration_id, language=language
        )
        return {
            "items": suggestions,
            "inference": "names are identified only; pronunciations are not guessed",
            "human_confirmation_required": True,
        }
    except Exception as exc:
        _raise_audio_error(exc)
    raise RuntimeError("Unreachable pronunciation suggestion state.")


@router.post(
    "/projects/{project_id}/narrations/{narration_id}/generate",
    status_code=status.HTTP_202_ACCEPTED,
)
async def request_narration_generation(
    project_id: uuid.UUID,
    narration_id: uuid.UUID,
    payload: AudioNarrationGenerateIn,
    request: Request,
    service: AudioProductionService = AudioService,
) -> AudioJobOut:
    try:
        job = await service.request_narration_generation(
            project_id,
            narration_id,
            voice_profile_id=payload.voice_profile_id,
            instructions=payload.instructions,
            language=payload.language,
            force_regenerate=payload.force_regenerate,
            confirm_unknown_cost=payload.confirm_unknown_cost,
            idempotency_key=_idempotency_key(request, None),
        )
        return AudioJobOut.model_validate(job)
    except Exception as exc:
        _raise_audio_error(exc)
    raise RuntimeError("Unreachable narration generation state.")


@router.post(
    "/projects/{project_id}/narrations/{narration_id}/review", response_model=AudioNarrationOut
)
async def review_narration(
    project_id: uuid.UUID,
    narration_id: uuid.UUID,
    payload: AudioReviewIn,
    service: AudioProductionService = AudioService,
) -> AudioNarrationOut:
    try:
        narration = await service.approve_narration(
            project_id,
            narration_id,
            approved=payload.approved,
            reviewer_id=payload.reviewer_id,
            note=payload.note,
        )
        return AudioNarrationOut.model_validate(narration)
    except Exception as exc:
        _raise_audio_error(exc)
    raise RuntimeError("Unreachable narration review state.")


@router.get("/projects/{project_id}/pronunciations", response_model=list[AudioPronunciationOut])
async def list_pronunciations(
    project_id: uuid.UUID,
    service: AudioProductionService = AudioService,
) -> list[AudioPronunciationOut]:
    try:
        rows = await service.list_pronunciations(project_id)
        return [AudioPronunciationOut.model_validate(row) for row in rows]
    except Exception as exc:
        _raise_audio_error(exc)
    raise RuntimeError("Unreachable pronunciation list state.")


@router.post(
    "/projects/{project_id}/pronunciations",
    response_model=AudioPronunciationOut,
    status_code=status.HTTP_201_CREATED,
)
async def add_pronunciation(
    project_id: uuid.UUID,
    payload: AudioPronunciationIn,
    service: AudioProductionService = AudioService,
) -> AudioPronunciationOut:
    try:
        item = await service.add_pronunciation(
            project_id,
            term=payload.term,
            pronunciation=payload.pronunciation,
            phonetic_spelling=payload.phonetic_spelling,
            ipa=payload.ipa,
            language=payload.language,
            notes=payload.notes,
        )
        return AudioPronunciationOut.model_validate(item)
    except Exception as exc:
        _raise_audio_error(exc)
    raise RuntimeError("Unreachable pronunciation creation state.")


@router.post(
    "/projects/{project_id}/pronunciations/{pronunciation_id}/review",
    response_model=AudioPronunciationOut,
)
async def review_pronunciation(
    project_id: uuid.UUID,
    pronunciation_id: uuid.UUID,
    payload: AudioPronunciationReviewIn,
    service: AudioProductionService = AudioService,
) -> AudioPronunciationOut:
    try:
        item = await service.review_pronunciation(
            project_id, pronunciation_id, approved=payload.approved
        )
        return AudioPronunciationOut.model_validate(item)
    except Exception as exc:
        _raise_audio_error(exc)
    raise RuntimeError("Unreachable pronunciation review state.")


@router.post("/projects/{project_id}/cues/plan", response_model=list[AudioCueOut])
async def plan_audio_cues(
    project_id: uuid.UUID,
    service: AudioProductionService = AudioService,
) -> list[AudioCueOut]:
    try:
        rows = await service.plan_cues(project_id)
        return [AudioCueOut.model_validate(row) for row in rows]
    except Exception as exc:
        _raise_audio_error(exc)
    raise RuntimeError("Unreachable cue planning state.")


@router.post(
    "/projects/{project_id}/cues", response_model=AudioCueOut, status_code=status.HTTP_201_CREATED
)
async def create_audio_cue(
    project_id: uuid.UUID,
    payload: AudioCueIn,
    service: AudioProductionService = AudioService,
) -> AudioCueOut:
    try:
        cue = await service.create_cue(
            project_id,
            cue_type=payload.cue_type,
            description=payload.description,
            scene_id=payload.scene_id,
            prompt=payload.prompt,
            start_seconds=payload.start_seconds,
            duration_seconds=payload.duration_seconds,
            provider=payload.provider,
            generation_metadata=payload.generation_metadata,
        )
        return AudioCueOut.model_validate(cue)
    except Exception as exc:
        _raise_audio_error(exc)
    raise RuntimeError("Unreachable audio cue creation state.")


@router.patch("/projects/{project_id}/cues/{cue_id}", response_model=AudioCueOut)
async def update_audio_cue(
    project_id: uuid.UUID,
    cue_id: uuid.UUID,
    payload: AudioCueUpdateIn,
    service: AudioProductionService = AudioService,
) -> AudioCueOut:
    try:
        cue = await service.update_cue(
            project_id,
            cue_id,
            changes=payload.model_dump(exclude_unset=True, exclude_none=True),
        )
        return AudioCueOut.model_validate(cue)
    except Exception as exc:
        _raise_audio_error(exc)
    raise RuntimeError("Unreachable audio cue edit state.")


@router.post("/projects/{project_id}/cues/{cue_id}/generate", status_code=status.HTTP_202_ACCEPTED)
async def request_cue_generation(
    project_id: uuid.UUID,
    cue_id: uuid.UUID,
    payload: AudioCueGenerateIn,
    request: Request,
    service: AudioProductionService = AudioService,
) -> AudioJobOut:
    try:
        job = await service.request_cue_generation(
            project_id,
            cue_id,
            confirm_unknown_cost=payload.confirm_unknown_cost,
            idempotency_key=_idempotency_key(request, None),
        )
        return AudioJobOut.model_validate(job)
    except Exception as exc:
        _raise_audio_error(exc)
    raise RuntimeError("Unreachable audio cue generation state.")


@router.post("/projects/{project_id}/cues/{cue_id}/review", response_model=AudioCueOut)
async def review_audio_cue(
    project_id: uuid.UUID,
    cue_id: uuid.UUID,
    payload: AudioReviewIn,
    service: AudioProductionService = AudioService,
) -> AudioCueOut:
    try:
        cue = await service.approve_cue(
            project_id,
            cue_id,
            approved=payload.approved,
            reviewer_id=payload.reviewer_id,
            note=payload.note,
        )
        return AudioCueOut.model_validate(cue)
    except Exception as exc:
        _raise_audio_error(exc)
    raise RuntimeError("Unreachable audio cue review state.")


@router.get("/projects/{project_id}/timeline", response_model=list[AudioTimelineEntryOut])
async def get_audio_timeline(
    project_id: uuid.UUID,
    service: AudioProductionService = AudioService,
    include_inactive: bool = Query(default=False),
) -> list[AudioTimelineEntryOut]:
    try:
        rows = await service.list_timeline(project_id, include_inactive=include_inactive)
        return [AudioTimelineEntryOut.model_validate(row) for row in rows]
    except Exception as exc:
        _raise_audio_error(exc)
    raise RuntimeError("Unreachable audio timeline state.")


@router.post(
    "/projects/{project_id}/timeline",
    response_model=AudioTimelineEntryOut,
    status_code=status.HTTP_201_CREATED,
)
async def add_timeline_entry(
    project_id: uuid.UUID,
    payload: AudioTimelineEntryIn,
    service: AudioProductionService = AudioService,
) -> AudioTimelineEntryOut:
    try:
        entry = await service.create_timeline_entry(
            project_id,
            track_type=payload.track_type,
            audio_asset_id=payload.audio_asset_id,
            start_seconds=payload.start_seconds,
            end_seconds=payload.end_seconds,
            gain_db=payload.gain_db,
            pan=payload.pan,
            fade_in_seconds=payload.fade_in_seconds,
            fade_out_seconds=payload.fade_out_seconds,
            narration_id=payload.narration_id,
            cue_id=payload.cue_id,
            position=payload.position,
        )
        return AudioTimelineEntryOut.model_validate(entry)
    except Exception as exc:
        _raise_audio_error(exc)
    raise RuntimeError("Unreachable timeline entry state.")


@router.patch("/projects/{project_id}/timeline/{entry_id}", response_model=AudioTimelineEntryOut)
async def update_timeline_entry(
    project_id: uuid.UUID,
    entry_id: uuid.UUID,
    payload: AudioTimelineEntryUpdateIn,
    service: AudioProductionService = AudioService,
) -> AudioTimelineEntryOut:
    try:
        entry = await service.update_timeline_entry(
            project_id,
            entry_id,
            changes=payload.model_dump(exclude_unset=True, exclude_none=True),
        )
        return AudioTimelineEntryOut.model_validate(entry)
    except Exception as exc:
        _raise_audio_error(exc)
    raise RuntimeError("Unreachable timeline edit state.")


@router.post(
    "/projects/{project_id}/rights",
    response_model=AudioRightsOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_rights_record(
    project_id: uuid.UUID,
    payload: AudioRightsIn,
    service: AudioProductionService = AudioService,
) -> AudioRightsOut:
    try:
        record = await service.create_rights_record(
            project_id,
            asset_type=payload.asset_type,
            use_type=payload.use_type,
            rights_holder=payload.rights_holder,
            license_name=payload.license_name,
            evidence_reference=payload.evidence_reference,
            terms=payload.terms,
            source_url=payload.source_url,
            asset_id=payload.asset_id,
            voice_profile_id=payload.voice_profile_id,
            effective_at=payload.effective_at,
            expires_at=payload.expires_at,
            verification_notes=payload.verification_notes,
        )
        return AudioRightsOut.model_validate(record)
    except Exception as exc:
        _raise_audio_error(exc)
    raise RuntimeError("Unreachable audio rights state.")


@router.post(
    "/projects/{project_id}/rights/{rights_record_id}/review", response_model=AudioRightsOut
)
async def review_rights_record(
    project_id: uuid.UUID,
    rights_record_id: uuid.UUID,
    payload: AudioRightsReviewIn,
    service: AudioProductionService = AudioService,
) -> AudioRightsOut:
    try:
        record = await service.review_rights(
            project_id,
            rights_record_id,
            approved=payload.approved,
            reviewer_id=payload.reviewer_id,
            note=payload.note,
        )
        return AudioRightsOut.model_validate(record)
    except Exception as exc:
        _raise_audio_error(exc)
    raise RuntimeError("Unreachable rights review state.")


@router.post("/projects/{project_id}/assets/{asset_id}/rights", response_model=AudioAssetOut)
async def approve_asset_rights(
    project_id: uuid.UUID,
    asset_id: uuid.UUID,
    payload: AudioAssetRightsIn,
    service: AudioProductionService = AudioService,
) -> AudioAssetOut:
    try:
        asset = await service.approve_asset_rights(
            project_id,
            asset_id,
            rights_record_id=payload.rights_record_id,
            reviewer_id=payload.reviewer_id,
        )
        return AudioAssetOut.model_validate(asset)
    except Exception as exc:
        _raise_audio_error(exc)
    raise RuntimeError("Unreachable asset rights state.")


async def _read_limited_upload(request: Request, max_bytes: int) -> bytes:
    length = request.headers.get("content-length")
    if length:
        try:
            if int(length) > max_bytes:
                raise HTTPException(
                    status_code=413,
                    detail={
                        "code": "audio_upload_too_large",
                        "message": "Audio upload exceeds the configured size limit.",
                    },
                )
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail={
                    "code": "invalid_content_length",
                    "message": "Content-Length header is invalid.",
                },
            ) from None
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > max_bytes:
            raise HTTPException(
                status_code=413,
                detail={
                    "code": "audio_upload_too_large",
                    "message": "Audio upload exceeds the configured size limit.",
                },
            )
    return bytes(data)


@router.post(
    "/projects/{project_id}/assets",
    response_model=AudioUploadOut,
    status_code=status.HTTP_201_CREATED,
)
async def upload_audio_asset(
    project_id: uuid.UUID,
    request: Request,
    service: AudioProductionService = AudioService,
    asset_type: str = Header(default="narration", alias="X-Audio-Type", max_length=40),
    filename: str = Header(default="upload.bin", alias="X-Audio-Filename", max_length=255),
) -> AudioUploadOut:
    try:
        content = await _read_limited_upload(request, service.settings.audio_max_upload_bytes)
        content_type = request.headers.get("content-type", "application/octet-stream").split(
            ";", 1
        )[0]
        safe_name = filename.replace("\\", "/").split("/")[-1]
        asset = await service.register_uploaded_asset(
            project_id,
            filename=safe_name,
            content_type=content_type,
            content=content,
            asset_type=asset_type,
        )
        return AudioUploadOut(asset=AudioAssetOut.model_validate(asset))
    except Exception as exc:
        _raise_audio_error(exc)
    raise RuntimeError("Unreachable audio upload state.")


@router.get("/assets/{asset_id}/file")
async def download_audio_asset(
    asset_id: uuid.UUID,
    service: AudioProductionService = AudioService,
) -> Response:
    try:
        content, content_type, filename = await service.get_asset_file(asset_id)
        return Response(
            content=content,
            media_type=content_type,
            headers={
                "Content-Disposition": f'inline; filename="{filename}"',
                "Cache-Control": "private, no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )
    except Exception as exc:
        _raise_audio_error(exc)
    raise RuntimeError("Unreachable audio asset download state.")


@router.put("/projects/{project_id}/mix-settings", response_model=AudioProjectOut)
async def update_audio_mix_settings(
    project_id: uuid.UUID,
    payload: AudioMixSettingsIn,
    service: AudioProductionService = AudioService,
) -> AudioProjectOut:
    try:
        project = await service.get_project(project_id)
        if project.status in {"queued", "processing"}:
            raise AudioWorkflowError(
                "Mix settings cannot change while a mix job is queued or processing.",
                status_code=409,
            )
        project.settings = payload.model_dump()
        project.updated_at = utcnow()
        await service.db.commit()
        await service.db.refresh(project)
        return AudioProjectOut.model_validate(project)
    except Exception as exc:
        _raise_audio_error(exc)
    raise RuntimeError("Unreachable audio mix-settings state.")


@router.post("/projects/{project_id}/mix", status_code=status.HTTP_202_ACCEPTED)
async def request_audio_mix(
    project_id: uuid.UUID,
    request: Request,
    service: AudioProductionService = AudioService,
) -> AudioJobOut:
    try:
        job = await service.request_mix(project_id, idempotency_key=_idempotency_key(request, None))
        return AudioJobOut.model_validate(job)
    except Exception as exc:
        _raise_audio_error(exc)
    raise RuntimeError("Unreachable audio mix state.")


@router.post("/projects/{project_id}/review", response_model=AudioQualityReviewOut)
async def review_audio_master(
    project_id: uuid.UUID,
    payload: AudioRightsReviewMasterIn,
    service: AudioProductionService = AudioService,
) -> AudioQualityReviewOut:
    try:
        review = await service.review_master(
            project_id,
            approved=payload.approved,
            reviewer_id=payload.reviewer_id,
            note=payload.note,
            required_checks=payload.required_checks,
        )
        return AudioQualityReviewOut.model_validate(review)
    except Exception as exc:
        _raise_audio_error(exc)
    raise RuntimeError("Unreachable audio master review state.")


@router.get("/projects/{project_id}/jobs", response_model=list[AudioJobOut])
async def list_audio_jobs(
    project_id: uuid.UUID,
    service: AudioProductionService = AudioService,
    limit: int = Query(default=100, ge=1, le=200),
) -> list[AudioJobOut]:
    try:
        rows = await service.list_jobs(project_id, limit=limit)
        return [AudioJobOut.model_validate(row) for row in rows]
    except Exception as exc:
        _raise_audio_error(exc)
    raise RuntimeError("Unreachable audio jobs list state.")


@router.post("/projects/{project_id}/jobs/{job_id}/cancel", response_model=AudioJobCancelOut)
async def cancel_audio_job(
    project_id: uuid.UUID,
    job_id: uuid.UUID,
    service: AudioProductionService = AudioService,
) -> AudioJobCancelOut:
    try:
        job = await service.cancel_job(project_id, job_id)
        return AudioJobCancelOut(
            id=job.id, status=job.status, cancel_requested=job.cancel_requested
        )
    except Exception as exc:
        _raise_audio_error(exc)
    raise RuntimeError("Unreachable audio job cancellation state.")


# ------------------------------------------------------------------ autopilot
@router.post("/projects/{project_id}/autopilot")
async def run_audio_autopilot(
    project_id: uuid.UUID,
    voice: str | None = Query(default=None, max_length=120),
    new_music: bool = Query(default=False),
    note: str = Query(default="", max_length=500),
    service: AudioProductionService = AudioService,
) -> dict[str, Any]:
    """Build the voiceover, music and effects from the script with the chosen voice."""
    try:
        return await audio_autopilot.auto_configure(
            service, project_id, voice=voice, new_music=new_music, note=note
        )
    except Exception as exc:
        _raise_audio_error(exc)
    raise RuntimeError("Unreachable audio autopilot state.")


@router.post("/projects/{project_id}/approve-all")
async def audio_approve_all(
    project_id: uuid.UUID,
    payload: dict[str, Any] | None = None,
    service: AudioProductionService = AudioService,
) -> dict[str, Any]:
    """Approve every generated take and cue with recorded rights, lay out, and mix."""
    body = payload or {}
    try:
        return await audio_autopilot.approve_all(
            service,
            project_id,
            note=str(body.get("note") or "")[:2000],
            mix=bool(body.get("mix", True)),
            finalize=bool(body.get("finalize", False)),
        )
    except Exception as exc:
        _raise_audio_error(exc)
    raise RuntimeError("Unreachable audio bulk approval state.")


@router.get("/house-voice")
async def get_house_voice(service: AudioProductionService = AudioService) -> dict[str, Any]:
    voice = await audio_autopilot.get_house_voice(service)
    return audio_autopilot.house_voice_dict(voice, service)


@router.post("/house-voice", status_code=status.HTTP_201_CREATED)
async def save_house_voice(
    request: Request,
    service: AudioProductionService = AudioService,
    filename: str = Header(default="voice-sample.webm", alias="X-Audio-Filename", max_length=255),
    name: str = Header(default="My voice", alias="X-Voice-Name", max_length=200),
    consent: str = Header(default="false", alias="X-Voice-Consent", max_length=10),
    clone: str = Header(default="true", alias="X-Voice-Clone", max_length=10),
) -> dict[str, Any]:
    """Store the owner's consented voice sample for every project; clone it when possible."""
    try:
        content = await _read_limited_upload(request, service.settings.audio_max_upload_bytes)
        content_type = request.headers.get("content-type", "audio/webm").split(";", 1)[0]
        voice = await audio_autopilot.save_house_voice(
            service,
            content=content,
            filename=filename.replace("\\", "/").split("/")[-1],
            content_type=content_type,
            name=name,
            consent=consent.strip().casefold() == "true",
            clone=clone.strip().casefold() == "true",
        )
        return audio_autopilot.house_voice_dict(voice, service)
    except Exception as exc:
        _raise_audio_error(exc)
    raise RuntimeError("Unreachable house voice state.")


@router.get("/voices")
async def voice_library(service: AudioProductionService = AudioService) -> dict[str, Any]:
    """Saved voices and built-in narrators the user can pick for a video."""
    return await audio_autopilot.voice_library(service)


@router.get("/voices/preview")
async def voice_preview(
    voice: str = Query(min_length=3, max_length=120),
    service: AudioProductionService = AudioService,
) -> Response:
    try:
        data, content_type = await audio_autopilot.preview_voice(service, voice)
        return Response(content=data, media_type=content_type)
    except Exception as exc:
        _raise_audio_error(exc)
    raise RuntimeError("Unreachable voice preview state.")


@router.post("/house-voice/{voice_id}/default")
async def set_default_house_voice(
    voice_id: uuid.UUID, service: AudioProductionService = AudioService
) -> dict[str, Any]:
    try:
        await audio_autopilot.set_default_house_voice(service, voice_id)
        return await audio_autopilot.voice_library(service)
    except Exception as exc:
        _raise_audio_error(exc)
    raise RuntimeError("Unreachable default voice state.")


@router.delete("/house-voice/{voice_id}")
async def delete_house_voice(
    voice_id: uuid.UUID, service: AudioProductionService = AudioService
) -> dict[str, Any]:
    try:
        await audio_autopilot.delete_house_voice(service, voice_id)
        return await audio_autopilot.voice_library(service)
    except Exception as exc:
        _raise_audio_error(exc)
    raise RuntimeError("Unreachable delete voice state.")


@router.post("/house-voice/clone")
async def clone_house_voice(service: AudioProductionService = AudioService) -> dict[str, Any]:
    try:
        voice = await audio_autopilot.get_house_voice(service)
        if voice is None:
            raise AutopilotError("Record your voice first.", 404)
        voice = await audio_autopilot.clone_house_voice(service, voice)
        return audio_autopilot.house_voice_dict(voice, service)
    except Exception as exc:
        _raise_audio_error(exc)
    raise RuntimeError("Unreachable house voice clone state.")


@router.get("/house-voice/sample")
async def house_voice_sample(service: AudioProductionService = AudioService) -> Response:
    voice = await audio_autopilot.get_house_voice(service)
    if voice is None or not voice.sample_storage_key:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "No sample."})
    data = await service.storage.read(voice.sample_storage_key)
    return Response(content=data, media_type=voice.sample_content_type or "audio/webm")


@router.post("/projects/{project_id}/narrations/record", status_code=status.HTTP_201_CREATED)
async def record_narration_take(
    project_id: uuid.UUID,
    request: Request,
    narration_id: uuid.UUID | None = Query(default=None),
    enhance: bool = Query(default=True),
    service: AudioProductionService = AudioService,
    filename: str = Header(default="take.webm", alias="X-Audio-Filename", max_length=255),
) -> dict[str, Any]:
    """Attach a take recorded in your own voice to one block, or the whole script."""
    try:
        content = await _read_limited_upload(request, service.settings.audio_max_upload_bytes)
        content_type = request.headers.get("content-type", "audio/webm").split(";", 1)[0]
        return await audio_autopilot.upload_narration_take(
            service,
            project_id,
            narration_id=narration_id,
            content=content,
            filename=filename.replace("\\", "/").split("/")[-1],
            content_type=content_type,
            enhance=enhance,
        )
    except Exception as exc:
        _raise_audio_error(exc)
    raise RuntimeError("Unreachable narration recording state.")

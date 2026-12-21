"""Phase 8 API routes — `/api/v1/shorts/...`.

No publishing/upload endpoints exist here by design: publishing belongs to a
later phase. Responses use the `{"data": ...}` / `{"error": ...}` envelopes;
storage paths and secrets are never echoed.
"""

from __future__ import annotations

import asyncio
import json
import shutil
from datetime import UTC
from pathlib import Path
from typing import Any
from urllib.parse import unquote
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.shorts import (
    ShortApproval,
    ShortCaptionSegment,
    ShortClip,
    ShortClipAsset,
    ShortClipCandidate,
    ShortClipStory,
    ShortDiscoveryRun,
    ShortFormProject,
    ShortPlatformProfile,
    ShortPlatformVariant,
    ShortQaReport,
    ShortQcFinding,
    ShortRenderJob,
    ShortRevision,
    ShortRightsAssessment,
)
from app.schemas.shorts import (
    ApprovalRequest,
    CandidateUpdateRequest,
    CaptionStyleRequest,
    ClipRequest,
    PipelineRequest,
    PlatformValidateRequest,
    ProjectCreateRequest,
    RenderRequest,
    StoryUpdateRequest,
)
from app.shorts.captions import CAPTION_STYLES
from app.shorts.errors import ShortsWorkflowError
from app.shorts.platforms import validate_clip
from app.shorts.sources import ClipSources
from app.shorts.workflow import ShortsService, pipeline_result
from app.video.processing import FFmpegVideoProcessor

router = APIRouter(prefix="/shorts", tags=["shorts"])


def _service(request: Request) -> ShortsService:
    settings = get_settings()
    processor = FFmpegVideoProcessor(settings)
    session_factory = request.app.state.database.session_factory
    return ShortsService(session_factory, settings, processor)


def _json(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if hasattr(value, "hex"):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json(v) for v in value]
    return str(value)


def _data(payload: Any, status_code: int = 200) -> Response:
    return Response(
        content=json.dumps({"data": _json(payload)}, default=str),
        status_code=status_code,
        media_type="application/json",
    )


def _err(exc: ShortsWorkflowError) -> Response:
    return Response(
        content=json.dumps({"error": {"code": exc.code, "message": str(exc)}}, default=str),
        status_code=exc.status_code,
        media_type="application/json",
    )


async def _project(session: AsyncSession, project_id: str) -> ShortFormProject:
    try:
        pid = UUID(str(project_id))
    except ValueError as exc:
        raise ShortsWorkflowError("Invalid project id.", status_code=404, code="not_found") from exc
    project = await session.get(ShortFormProject, pid)
    if project is None:
        raise ShortsWorkflowError("Project not found.", status_code=404, code="not_found")
    return project


def _project_dict(project: ShortFormProject) -> dict[str, Any]:
    cfg = project.config or {}
    return {
        "id": project.id,
        "video_project_id": project.video_project_id,
        "title": project.title,
        "status": project.status,
        "config": cfg,
        "created_by": project.created_by,
        "created_at": project.created_at,
        "updated_at": project.updated_at,
    }


# --------------------------------------------------------------- projects


@router.get("/projects")
async def list_projects(request: Request) -> Response:
    service = _service(request)
    async with service.session_factory() as session:
        rows = (
            (
                await session.execute(
                    select(ShortFormProject).order_by(ShortFormProject.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        return _data([_project_dict(row) for row in rows])


@router.post("/projects", status_code=201)
async def create_project(request: Request, body: ProjectCreateRequest) -> Response:
    service = _service(request)
    try:
        async with service.session_factory() as session:
            project = await service.create_project(
                session,
                video_project_id=UUID(str(body.video_project_id)),
                title=body.title,
                target_platforms=body.target_platforms,
                actor="api",
                duration_band=tuple(body.duration_band_seconds),  # type: ignore[arg-type]
                scoring_weights=body.scoring_weights,
                candidate_count=body.candidate_count,
                caption_style=body.caption_style,
            )
            await session.commit()
            return _data(_project_dict(project), 201)
    except ShortsWorkflowError as exc:
        return _err(exc)


@router.get("/caption-styles")
async def list_caption_styles() -> Response:
    """The caption looks a short can be burned with; ``auto`` lets the system choose."""
    return _data(
        [{"key": "auto", "label": "Automatic", "about": "Chosen per clip from its words."}]
        + [
            {"key": key, "label": look["label"], "about": look["about"]}
            for key, look in CAPTION_STYLES.items()
        ]
    )


@router.post("/projects/{project_id}/caption-style")
async def set_caption_style(
    request: Request, project_id: UUID, body: CaptionStyleRequest
) -> Response:
    service = _service(request)
    async with service.session_factory() as session:
        project = await session.get(ShortFormProject, project_id)
        if project is None:
            return _err(
                ShortsWorkflowError("Project not found.", status_code=404, code="not_found")
            )
        if body.caption_style != "auto" and body.caption_style not in CAPTION_STYLES:
            return _err(
                ShortsWorkflowError("Unknown caption style.", status_code=422, code="invalid_style")
            )
        project.config = {**(project.config or {}), "caption_style": body.caption_style}
        await session.commit()
        return _data(_project_dict(project))


@router.get("/projects/{project_id}")
async def get_project(request: Request, project_id: str) -> Response:
    service = _service(request)
    async with service.session_factory() as session:
        try:
            project = await _project(session, project_id)
        except ShortsWorkflowError as exc:
            return _err(exc)
        readiness = await service.readiness(session, project)
        return _data({**_project_dict(project), "readiness": readiness})


@router.get("/projects/{project_id}/readiness")
async def project_readiness(request: Request, project_id: str) -> Response:
    service = _service(request)
    async with service.session_factory() as session:
        try:
            project = await _project(session, project_id)
        except ShortsWorkflowError as exc:
            return _err(exc)
        return _data(await service.readiness(session, project))


@router.post("/projects/{project_id}/discovery", status_code=202)
async def run_discovery(request: Request, project_id: str) -> Response:
    service = _service(request)
    async with service.session_factory() as session:
        try:
            project = await _project(session, project_id)
            run, rows = await service.run_discovery(session, project, actor="api")
            await session.commit()
            return _data(
                {
                    "run_id": run.id,
                    "candidates": [
                        {
                            "id": row.id,
                            "title": row.title,
                            "score": row.opportunity_score,
                            "start_frame": row.start_frame,
                            "end_frame": row.end_frame,
                        }
                        for row in rows
                    ],
                }
            )
        except ShortsWorkflowError as exc:
            return _err(exc)


@router.get("/projects/{project_id}/candidates")
async def list_candidates(request: Request, project_id: str) -> Response:
    service = _service(request)
    async with service.session_factory() as session:
        try:
            project = await _project(session, project_id)
        except ShortsWorkflowError as exc:
            return _err(exc)
        rows = (
            (
                await session.execute(
                    select(ShortClipCandidate)
                    .where(ShortClipCandidate.short_project_id == project.id)
                    .order_by(ShortClipCandidate.opportunity_score.desc())
                )
            )
            .scalars()
            .all()
        )
        return _data(
            [
                {
                    "id": row.id,
                    "title": row.title,
                    "status": row.status,
                    "score": row.opportunity_score,
                    "scores": row.score_breakdown,
                    "rationale": row.context_issues,
                    "claim_ids": row.claim_ids,
                    "hook_concept": row.hook_concept,
                    "start_frame": row.start_frame,
                    "end_frame": row.end_frame,
                    "duration_seconds": row.duration_seconds,
                    "chapter": row.description,
                    "boundary": row.clip_type,
                }
                for row in rows
            ]
        )


@router.get("/projects/{project_id}/clips")
async def list_clips(request: Request, project_id: str) -> Response:
    service = _service(request)
    async with service.session_factory() as session:
        try:
            project = await _project(session, project_id)
        except ShortsWorkflowError as exc:
            return _err(exc)
        rows = (
            (
                await session.execute(
                    select(ShortClip)
                    .where(ShortClip.short_project_id == project.id)
                    .order_by(ShortClip.created_at)
                )
            )
            .scalars()
            .all()
        )
        return _data(
            [
                {
                    "id": row.id,
                    "candidate_id": row.candidate_id,
                    "title": row.title,
                    "status": row.status,
                    "duration_seconds": row.duration_seconds,
                    "integrity_status": row.integrity_status,
                    "created_at": row.created_at,
                }
                for row in rows
            ]
        )


@router.get("/candidates/{candidate_id}")
async def get_candidate(request: Request, candidate_id: str) -> Response:
    service = _service(request)
    async with service.session_factory() as session:
        row = await session.get(ShortClipCandidate, UUID(str(candidate_id)))
        if row is None:
            return _err(
                ShortsWorkflowError("Candidate not found.", status_code=404, code="not_found")
            )
        return _data(
            {
                "id": row.id,
                "title": row.title,
                "status": row.status,
                "score": row.opportunity_score,
                "scores": row.score_breakdown,
                "rationale": row.context_issues,
                "claim_ids": row.claim_ids,
                "hook_concept": row.hook_concept,
                "transcript_excerpt": row.transcript_excerpt,
                "start_frame": row.start_frame,
                "end_frame": row.end_frame,
            }
        )


@router.patch("/candidates/{candidate_id}")
async def update_candidate(
    request: Request, candidate_id: str, body: CandidateUpdateRequest
) -> Response:
    service = _service(request)
    async with service.session_factory() as session:
        row = await session.get(ShortClipCandidate, UUID(str(candidate_id)))
        if row is None:
            return _err(
                ShortsWorkflowError("Candidate not found.", status_code=404, code="not_found")
            )
        if body.status is not None:
            row.status = body.status
        if body.title is not None:
            row.title = body.title
        if body.hook_concept is not None:
            row.hook_concept = body.hook_concept
        await session.commit()
        return _data({"id": row.id, "status": row.status, "title": row.title})


# ---------------------------------------------------------------- stories


@router.post("/projects/{project_id}/stories")
async def build_stories(request: Request, project_id: str) -> Response:
    service = _service(request)
    async with service.session_factory() as session:
        try:
            project = await _project(session, project_id)
            rows = (
                (
                    await session.execute(
                        select(ShortClipCandidate).where(
                            ShortClipCandidate.short_project_id == project.id
                        )
                    )
                )
                .scalars()
                .all()
            )
            stories = await service.run_storytelling(session, project, rows)
            await session.commit()
            return _data(stories)
        except ShortsWorkflowError as exc:
            return _err(exc)


@router.get("/clips/{clip_id}/story")
async def get_story(request: Request, clip_id: str) -> Response:
    service = _service(request)
    async with service.session_factory() as session:
        clip = await session.get(ShortClip, UUID(str(clip_id)))
        if clip is None:
            return _err(ShortsWorkflowError("Clip not found.", status_code=404, code="not_found"))
        story = await session.scalar(
            select(ShortClipStory)
            .where(ShortClipStory.candidate_id == clip.candidate_id)
            .order_by(ShortClipStory.version.desc())
            .limit(1)
        )
        return _data(
            {
                "clip_id": clip.id,
                "story": None
                if story is None
                else {
                    "version": story.version,
                    "structure": story.structure,
                    "hooks": story.hooks,
                    "selected_hook_id": story.selected_hook_id,
                    "narration_text": story.narration_text,
                    "narration_sentences": story.narration_sentences,
                    "traceability": story.traceability,
                    "runtime_target_band": story.runtime_target_band,
                    "status": story.status,
                },
            }
        )


@router.put("/clips/{clip_id}/story")
async def update_story(request: Request, clip_id: str, body: StoryUpdateRequest) -> Response:
    service = _service(request)
    async with service.session_factory() as session:
        clip = await session.get(ShortClip, UUID(str(clip_id)))
        if clip is None:
            return _err(ShortsWorkflowError("Clip not found.", status_code=404, code="not_found"))
        previous = await session.scalar(
            select(ShortClipStory)
            .where(ShortClipStory.candidate_id == clip.candidate_id)
            .order_by(ShortClipStory.version.desc())
            .limit(1)
        )
        version = (previous.version if previous else 0) + 1
        content = body.content
        story = ShortClipStory(
            id=uuid4(),
            candidate_id=clip.candidate_id,
            version=version,
            narrative_approach=str(content.get("narrative_approach") or "mini_documentary"),
            structure=content.get("structure") or {},
            hooks=content.get("hooks") or [],
            selected_hook_id=str(content.get("selected_hook_id") or ""),
            narration_text=str(content.get("narration_text") or ""),
            narration_sentences=content.get("narration_sentences") or [],
            traceability=content.get("traceability") or {},
            runtime_target_band=content.get("runtime_target_band") or [],
            status="draft",
        )
        session.add(story)
        session.add(
            ShortRevision(
                id=uuid4(),
                short_project_id=clip.short_project_id,
                clip_id=clip.id,
                candidate_id=clip.candidate_id,
                kind="story",
                summary=body.change_summary,
                author="api",
                details=content,
            )
        )
        await session.commit()
        return _data({"clip_id": clip.id, "version": version})


# -------------------------------------------------------------- platforms


@router.get("/platforms/profiles")
async def list_profiles(request: Request) -> Response:
    service = _service(request)
    async with service.session_factory() as session:
        rows = (
            (
                await session.execute(
                    select(ShortPlatformProfile).order_by(ShortPlatformProfile.platform_key)
                )
            )
            .scalars()
            .all()
        )
        return _data(
            [
                {
                    "platform_key": row.platform_key,
                    "name": row.name,
                    "spec": row.spec,
                    "documentation_url": row.documentation_url,
                    "last_verified": row.last_verified,
                    "spec_version": row.spec_version,
                    "is_builtin": row.is_builtin,
                    "warnings": row.warnings,
                }
                for row in rows
            ]
        )


@router.post("/platforms/validate")
async def validate_platform(request: Request, body: PlatformValidateRequest) -> Response:
    issues = validate_clip(
        body.platform_key,
        body.spec,
        duration_seconds=body.duration_seconds,
        width=body.width,
        height=body.height,
        fps=body.fps,
        container=body.container,
        file_bytes=None,
        title=body.title,
        caption=body.caption,
        hashtag_count=body.hashtag_count,
        active_rights_claim=body.active_rights_claim,
    )
    return _data({"issues": [issue.as_dict() for issue in issues]})


@router.post("/projects/{project_id}/platforms")
async def run_platforms(request: Request, project_id: str) -> Response:
    service = _service(request)
    async with service.session_factory() as session:
        try:
            project = await _project(session, project_id)
            stories = await _load_stories(session, project)
            strategies = await service.run_platforms(session, project, stories)
            await session.commit()
            return _data(strategies)
        except ShortsWorkflowError as exc:
            return _err(exc)


async def _load_stories(
    session: AsyncSession, project: ShortFormProject
) -> dict[str, dict[str, Any]]:
    rows = (
        (
            await session.execute(
                select(ShortClipStory)
                .join(ShortClipCandidate, ShortClipStory.candidate_id == ShortClipCandidate.id)
                .where(ShortClipCandidate.short_project_id == project.id)
            )
        )
        .scalars()
        .all()
    )
    stories: dict[str, dict[str, Any]] = {}
    for story in rows:
        candidate = await session.get(ShortClipCandidate, story.candidate_id)
        if candidate is None:
            continue
        stories[candidate.title] = {
            "candidate_label": candidate.title,
            "duration_seconds": candidate.duration_seconds or 0.0,
            "duration_band": (project.config or {}).get("duration_band_seconds") or [15.0, 60.0],
            "beats": (story.structure or {}).get("beats") or [],
            "hook_alternatives": story.hooks or [],
            "chosen_hook_index": 0,
            "narration_units": story.narration_sentences or [],
            "integrity_notes": [],
            "claim_ids": (story.traceability or {}).get("claim_ids") or [],
            "word_count": len((story.narration_text or "").split()),
        }
    return stories


# --------------------------------------------------------------- vertical


@router.post("/projects/{project_id}/vertical")
async def run_vertical(request: Request, project_id: str) -> Response:
    service = _service(request)
    async with service.session_factory() as session:
        try:
            project = await _project(session, project_id)
            rows = (
                (
                    await session.execute(
                        select(ShortClipCandidate).where(
                            ShortClipCandidate.short_project_id == project.id
                        )
                    )
                )
                .scalars()
                .all()
            )
            adaptations = await service.run_vertical(session, project, rows)
            return _data(adaptations)
        except ShortsWorkflowError as exc:
            return _err(exc)


@router.get("/variants/{variant_id}")
async def get_variant(request: Request, variant_id: str) -> Response:
    service = _service(request)
    async with service.session_factory() as session:
        row = await session.get(ShortPlatformVariant, UUID(str(variant_id)))
        if row is None:
            return _err(
                ShortsWorkflowError("Variant not found.", status_code=404, code="not_found")
            )
        return _data(
            {
                "id": row.id,
                "clip_id": row.clip_id,
                "platform_key": row.platform_key,
                "composition": row.composition,
                "caption_style": row.caption_style,
                "shared_master_group": row.shared_master_group,
                "reason": row.reason,
                "status": row.status,
            }
        )


# -------------------------------------------------------------- captions


@router.post("/projects/{project_id}/captions")
async def run_captions(request: Request, project_id: str) -> Response:
    service = _service(request)
    async with service.session_factory() as session:
        try:
            project = await _project(session, project_id)
            stories = await _load_stories(session, project)
            captions = await service.run_captions(session, project, stories, {})
            return _data(captions)
        except ShortsWorkflowError as exc:
            return _err(exc)


@router.get("/clips/{clip_id}/captions")
async def get_captions(request: Request, clip_id: str) -> Response:
    service = _service(request)
    async with service.session_factory() as session:
        rows = (
            (
                await session.execute(
                    select(ShortCaptionSegment)
                    .where(ShortCaptionSegment.clip_id == UUID(str(clip_id)))
                    .order_by(ShortCaptionSegment.order_index)
                )
            )
            .scalars()
            .all()
        )
        return _data(
            [
                {
                    "id": row.id,
                    "start_frame": row.start_frame,
                    "end_frame": row.end_frame,
                    "text": row.text,
                    "source": row.source,
                    "order_index": row.order_index,
                }
                for row in rows
            ]
        )


# --------------------------------------------------------------- renders


@router.post("/projects/{project_id}/renders", status_code=202)
async def enqueue_render(request: Request, project_id: str, body: RenderRequest) -> Response:
    service = _service(request)
    async with service.session_factory() as session:
        try:
            project = await _project(session, project_id)
            label = body.label
            if not label:
                first = await session.scalar(
                    select(ShortClipCandidate)
                    .where(ShortClipCandidate.short_project_id == project.id)
                    .limit(1)
                )
                label = first.title if first else ""
            if not label:
                raise ShortsWorkflowError(
                    "No candidate to render.", status_code=409, code="nothing_to_render"
                )
            job = await service.enqueue_render(
                session, project, label=label, mode=body.mode, actor="api"
            )
            await session.commit()
            return _data({"job_id": job.id, "status": job.status, "label": label})
        except ShortsWorkflowError as exc:
            return _err(exc)


@router.get("/renders/{job_id}")
async def get_render(request: Request, job_id: str) -> Response:
    service = _service(request)
    async with service.session_factory() as session:
        job = await session.get(ShortRenderJob, UUID(str(job_id)))
        if job is None:
            return _err(
                ShortsWorkflowError("Render job not found.", status_code=404, code="not_found")
            )
        return _data(
            {
                "id": job.id,
                "status": job.status,
                "progress": job.progress,
                "attempts": job.attempts,
                "max_attempts": job.max_attempts,
                "cancel_requested": job.cancel_requested,
                "error_code": job.error_code,
                "error_message": job.error_message,
                "config": job.config,
                "requested_by": job.requested_by,
                "created_at": job.created_at,
                "started_at": job.started_at,
                "completed_at": job.completed_at,
            }
        )


@router.post("/renders/{job_id}/retry", status_code=202)
async def retry_render(request: Request, job_id: str) -> Response:
    service = _service(request)
    async with service.session_factory() as session:
        job = await session.get(ShortRenderJob, UUID(str(job_id)))
        if job is None:
            return _err(
                ShortsWorkflowError("Render job not found.", status_code=404, code="not_found")
            )
        job.status = "queued"
        job.cancel_requested = False
        job.error_code = None
        job.error_message = None
        from datetime import datetime

        job.available_at = datetime.now(UTC)
        await session.commit()
        return _data({"id": job.id, "status": job.status})


@router.post("/renders/{job_id}/cancel")
async def cancel_render(request: Request, job_id: str) -> Response:
    service = _service(request)
    async with service.session_factory() as session:
        job = await session.get(ShortRenderJob, UUID(str(job_id)))
        if job is None:
            return _err(
                ShortsWorkflowError("Render job not found.", status_code=404, code="not_found")
            )
        job.cancel_requested = True
        if job.status == "queued":
            job.status = "cancelled"
        await session.commit()
        return _data({"id": job.id, "cancel_requested": True, "status": job.status})


@router.get("/renders/{job_id}/output")
async def render_output(request: Request, job_id: str) -> Response:
    service = _service(request)
    async with service.session_factory() as session:
        job = await session.get(ShortRenderJob, UUID(str(job_id)))
        if job is None:
            return _err(
                ShortsWorkflowError("Render job not found.", status_code=404, code="not_found")
            )
        if job.status != "completed":
            return _err(
                ShortsWorkflowError(
                    "Render not completed.",
                    status_code=409,
                    code="render_not_completed",
                )
            )
        asset = await session.scalar(
            select(ShortClipAsset)
            .where(ShortClipAsset.clip_id == job.clip_id, ShortClipAsset.kind == "video")
            .limit(1)
        )
        if asset is None:
            return _err(
                ShortsWorkflowError("Render output missing.", status_code=404, code="not_found")
            )
        path = Path(asset.storage_key)
        if not path.is_file():  # noqa: ASYNC240 - local file check
            return _err(
                ShortsWorkflowError(
                    "Render output missing on disk.",
                    status_code=404,
                    code="not_found",
                )
            )
        return Response(
            content=path.read_bytes(),  # noqa: ASYNC240
            media_type=asset.content_type or "video/mp4",
            headers={"Content-Disposition": f'attachment; filename="short-{job_id}.mp4"'},
        )


# ------------------------------------------------------------------- qa


@router.get("/clips/{clip_id}/qa")
async def get_qa(request: Request, clip_id: str) -> Response:
    service = _service(request)
    async with service.session_factory() as session:
        report = await session.scalar(
            select(ShortQaReport)
            .where(ShortQaReport.clip_id == UUID(str(clip_id)))
            .order_by(ShortQaReport.created_at.desc())
            .limit(1)
        )
        if report is None:
            return _data({"report": None, "findings": []})
        findings = (
            (
                await session.execute(
                    select(ShortQcFinding).where(ShortQcFinding.qa_report_id == report.id)
                )
            )
            .scalars()
            .all()
        )
        return _data(
            {
                "report": {
                    "id": report.id,
                    "status": report.status,
                    "score": report.score,
                    "summary": report.summary,
                    "checks": report.checks,
                    "reviewer_type": report.reviewer_type,
                    "created_at": report.created_at,
                },
                "findings": [
                    {
                        "code": f.code,
                        "severity": f.severity,
                        "category": f.category,
                        "message": f.message,
                        "status": f.status,
                    }
                    for f in findings
                ],
            }
        )


@router.post("/clips/{clip_id}/approval")
async def approve_clip(request: Request, clip_id: str, body: ApprovalRequest) -> Response:
    """Explicit human approval — automated checks never approve on their own."""
    service = _service(request)
    async with service.session_factory() as session:
        clip = await session.get(ShortClip, UUID(str(clip_id)))
        if clip is None:
            return _err(ShortsWorkflowError("Clip not found.", status_code=404, code="not_found"))
        if body.action not in {"approve", "reject", "request_changes"}:
            return _err(ShortsWorkflowError("Invalid approval action.", code="invalid_action"))
        report = await session.scalar(
            select(ShortQaReport)
            .where(ShortQaReport.clip_id == clip.id)
            .order_by(ShortQaReport.created_at.desc())
            .limit(1)
        )
        if body.action == "approve" and (report is None or report.status == "rejected"):
            return _err(
                ShortsWorkflowError(
                    "QA must pass before approval.",
                    status_code=409,
                    code="qa_required",
                )
            )
        session.add(
            ShortApproval(
                id=uuid4(),
                clip_id=clip.id,
                action=body.action,
                reviewer_id="human",
                note=body.note,
                checks=body.checks,
            )
        )
        clip.status = {
            "approve": "approved",
            "reject": "rejected",
            "request_changes": "needs_correction",
        }[body.action]
        await session.commit()
        return _data({"clip_id": clip.id, "status": clip.status, "action": body.action})


# --------------------------------------------------------------- pipeline


@router.post("/projects/{project_id}/run", status_code=202)
async def run_pipeline(request: Request, project_id: str, body: PipelineRequest) -> Response:
    service = _service(request)
    try:
        async with service.session_factory() as session:
            project = await _project(session, project_id)
        run_id = await service.start_pipeline(project.id, actor=body.actor, mode=body.mode)
        # The pipeline runs in the background; poll GET /runs/{run_id} for its outcome.
        return _data({"project_id": project.id, "run_id": run_id, "status": "running"}, 202)
    except ShortsWorkflowError as exc:
        return _err(exc)


_STAGES = (
    ("candidates", "Finding the best moments"),
    ("stories", "Shaping each clip"),
    ("strategies", "Fitting the platform"),
    ("adaptations", "Framing for vertical"),
    ("editorial", "Choosing the hook"),
    ("captions", "Writing captions"),
    ("renders", "Rendering the clips"),
    ("qa", "Checking the clips"),
)


def _run_progress(state: dict[str, Any], status: str) -> dict[str, Any]:
    """How far a clipping run is, in the words the studio shows."""
    done = next(
        (index for index, (key, _label) in enumerate(_STAGES) if not state.get(key)),
        len(_STAGES),
    )
    if status == "completed":
        done = len(_STAGES)
    label = "Done" if done >= len(_STAGES) else _STAGES[done][1]
    return {"done": done, "total": len(_STAGES), "stage": label}


@router.get("/runs/{run_id}")
async def get_run(request: Request, run_id: str) -> Response:
    service = _service(request)
    async with service.session_factory() as session:
        run = await session.get(ShortDiscoveryRun, UUID(str(run_id)))
        if run is None:
            return _err(ShortsWorkflowError("Run not found.", status_code=404, code="not_found"))
        report = run.report or {}
        return _data(
            {
                "id": run.id,
                "status": run.status,
                "config": run.config,
                "weights": run.weights,
                "candidate_count": run.candidate_count,
                "error": report.get("error"),
                "created_at": run.created_at,
                "completed_at": run.completed_at,
                "nodes": sorted((report.get("node_states") or {}).keys()),
                "progress": _run_progress(report.get("node_states") or {}, run.status),
                "result": pipeline_result(report) if run.status == "completed" else None,
            }
        )


@router.get("/clips/{clip_id}/assets")
async def clip_assets(request: Request, clip_id: str) -> Response:
    service = _service(request)
    async with service.session_factory() as session:
        rows = (
            (
                await session.execute(
                    select(ShortClipAsset).where(ShortClipAsset.clip_id == UUID(str(clip_id)))
                )
            )
            .scalars()
            .all()
        )
        return _data(
            [
                {
                    "id": row.id,
                    "kind": row.kind,
                    "content_type": row.content_type,
                    "validated": row.validated,
                    "size_bytes": row.size_bytes,
                    "sha256": row.sha256,
                }
                for row in rows
            ]
        )


@router.post("/clips/{clip_id}/rights")
async def set_rights(request: Request, clip_id: str, body: ApprovalRequest) -> Response:
    service = _service(request)
    async with service.session_factory() as session:
        clip = await session.get(ShortClip, UUID(str(clip_id)))
        if clip is None:
            return _err(ShortsWorkflowError("Clip not found.", status_code=404, code="not_found"))
        row = ShortRightsAssessment(
            id=uuid4(),
            clip_id=clip.id,
            status=body.action,
            sources=[],
            platform_flags={},
            notes=body.note,
        )
        session.add(row)
        await session.commit()
        return _data({"clip_id": clip.id, "rights_status": row.status})


# ------------------------------------------------------ the simple studio


def _sources(request: Request) -> ClipSources:
    service = _service(request)
    return ClipSources(service.session_factory, service.settings, service.processor)


@router.get("/sources")
async def list_sources(request: Request) -> Response:
    """The long videos that can be clipped: finished films and uploaded videos."""
    return _data(await _sources(request).list())


@router.post("/sources/upload", status_code=201)
async def upload_source(
    request: Request,
    filename: str = Header(alias="X-Shorts-Filename", max_length=400),
    title: str = Header(default="", alias="X-Shorts-Title", max_length=800),
) -> Response:
    """Stream a long video from outside the system; its speech is read in the background."""
    try:
        return _data(
            await _sources(request).register_upload(
                title=unquote(title), filename=unquote(filename), chunks=request.stream()
            ),
            201,
        )
    except ShortsWorkflowError as exc:
        return _err(exc)


@router.post("/sources/{video_project_id}/prepare", status_code=202)
async def prepare_source(request: Request, video_project_id: str) -> Response:
    """Read an uploaded video's speech again after a failure or an interruption."""
    try:
        return _data(await _sources(request).retry(UUID(str(video_project_id))), 202)
    except ShortsWorkflowError as exc:
        return _err(exc)


@router.delete("/sources/{video_project_id}")
async def delete_source(request: Request, video_project_id: str) -> Response:
    """Delete an uploaded long video, its transcript and the clips cut from it."""
    try:
        vid = UUID(str(video_project_id))
    except ValueError:
        return _err(
            ShortsWorkflowError("Uploaded video not found.", status_code=404, code="not_found")
        )
    try:
        return _data(await _sources(request).delete_upload(vid))
    except ShortsWorkflowError as exc:
        return _err(exc)


@router.post("/clip", status_code=202)
async def make_clips(request: Request, body: ClipRequest) -> Response:
    """One call from the studio: choose the video and the options, the system does the rest."""
    service = _service(request)
    low = min(body.min_seconds, body.max_seconds - 5.0)
    try:
        video_id = UUID(str(body.video_project_id))
    except ValueError:
        return _err(ShortsWorkflowError("Choose a video to clip.", status_code=400, code="invalid"))
    settings = {
        "target_platforms": [body.platform],
        "duration_band_seconds": [low, body.max_seconds],
        "clip_count": body.clip_count,
        # Look at more moments than are wanted, so the best ones can be picked apart.
        "candidate_count": max(8, body.clip_count * 4),
        "caption_style": body.caption_style if body.caption_style in CAPTION_STYLES else "auto",
    }
    try:
        async with service.session_factory() as session:
            project = await session.scalar(
                select(ShortFormProject)
                .where(ShortFormProject.video_project_id == video_id)
                .order_by(ShortFormProject.created_at)
                .limit(1)
            )
            if project is None:
                project = await service.create_project(
                    session,
                    video_project_id=video_id,
                    title="",
                    target_platforms=[body.platform],
                    actor="studio",
                )
            project.config = {**dict(project.config or {}), **settings}
            await session.commit()
            project_id = project.id
        run_id = await service.start_pipeline(project_id, actor="studio", mode="clip")
        return _data({"project_id": project_id, "run_id": run_id, "status": "running"}, 202)
    except ShortsWorkflowError as exc:
        if exc.code == "readiness_blocked":
            exc = ShortsWorkflowError(
                "This video is not ready to clip yet: its speech has not been read.",
                status_code=409,
                code="readiness_blocked",
            )
        return _err(exc)


def _remove_clip_files(project_id: str, label: str) -> None:
    """Remove a clip's render folder, and nothing outside the shorts storage."""
    root = Path(get_settings().shorts_storage_root).resolve()
    folder = (root / project_id / label).resolve()
    if folder.is_relative_to(root / project_id) and folder != root / project_id:
        shutil.rmtree(folder, ignore_errors=True)


@router.delete("/clips/{clip_id}")
async def delete_clip(request: Request, clip_id: str) -> Response:
    """Delete a finished clip and its files, to make room for better ones."""
    service = _service(request)
    try:
        cid = UUID(str(clip_id))
    except ValueError:
        return _err(ShortsWorkflowError("Clip not found.", status_code=404, code="not_found"))
    async with service.session_factory() as session:
        clip = await session.get(ShortClip, cid)
        if clip is None:
            return _err(ShortsWorkflowError("Clip not found.", status_code=404, code="not_found"))
        jobs = (
            await session.scalars(select(ShortRenderJob).where(ShortRenderJob.clip_id == cid))
        ).all()
        if any(job.status in {"queued", "running"} for job in jobs):
            return _err(
                ShortsWorkflowError(
                    "This clip is still being made. Delete it when it has finished.",
                    status_code=409,
                    code="clip_busy",
                )
            )
        label = clip.title
        project_id = clip.short_project_id
        reports = (
            await session.scalars(select(ShortQaReport).where(ShortQaReport.clip_id == cid))
        ).all()
        for model in (
            ShortQcFinding,
            ShortCaptionSegment,
            ShortClipAsset,
            ShortApproval,
            ShortRightsAssessment,
            ShortRevision,
        ):
            for row in (await session.scalars(select(model).where(model.clip_id == cid))).all():
                await session.delete(row)
        for row in [*reports, *jobs]:
            await session.delete(row)
        for row in (
            await session.scalars(
                select(ShortPlatformVariant).where(ShortPlatformVariant.clip_id == cid)
            )
        ).all():
            await session.delete(row)
        await session.flush()
        await session.delete(clip)
        await session.commit()
    if label:
        await asyncio.to_thread(_remove_clip_files, str(project_id), label)
    return _data({"deleted": str(cid)})


@router.get("/projects/{project_id}/results")
async def project_results(request: Request, project_id: str) -> Response:
    """The finished clips of a project, each with the file to watch or download."""
    service = _service(request)
    async with service.session_factory() as session:
        try:
            project = await _project(session, project_id)
        except ShortsWorkflowError as exc:
            return _err(exc)
        clips = (
            await session.scalars(
                select(ShortClip)
                .where(ShortClip.short_project_id == project.id)
                .order_by(ShortClip.created_at)
            )
        ).all()
        out = []
        for clip in clips:
            job = await session.scalar(
                select(ShortRenderJob)
                .where(ShortRenderJob.clip_id == clip.id, ShortRenderJob.status == "completed")
                .order_by(ShortRenderJob.created_at.desc())
                .limit(1)
            )
            if job is None:
                continue
            candidate = (
                await session.get(ShortClipCandidate, clip.candidate_id)
                if clip.candidate_id
                else None
            )
            report = await session.scalar(
                select(ShortQaReport)
                .where(ShortQaReport.clip_id == clip.id)
                .order_by(ShortQaReport.created_at.desc())
                .limit(1)
            )
            out.append(
                {
                    "clip_id": clip.id,
                    "job_id": job.id,
                    "label": clip.title,
                    "hook": (candidate.hook_concept if candidate else "") or clip.title,
                    "status": clip.status,
                    "duration_seconds": clip.duration_seconds,
                    "review": report.status if report else None,
                    "review_summary": report.summary if report else None,
                    "video_url": f"/api/v1/shorts/renders/{job.id}/output",
                    "created_at": clip.created_at,
                }
            )
        return _data({"project_id": project.id, "config": project.config or {}, "clips": out})

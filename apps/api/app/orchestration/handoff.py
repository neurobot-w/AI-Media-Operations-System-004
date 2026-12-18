"""Hand-offs between departments, so a person only approves the finished video.

When the last scene film of a visual project finishes rendering, its visuals are approved
automatically. When the last narration take and sound cue of an audio project finish, the
takes and cues are approved and the programme mix is queued with ``finalize`` so the mix
is approved the moment it is rendered. As soon as both sides are approved, the video
project is created (or reused), the cut is assembled, captioned and the final render is
queued. The human decision stays on the finished video (and everything after it).

Every automatic approval is recorded with a note saying it was automatic, and the whole
behaviour can be turned off with ``PIPELINE_AUTO_APPROVE=false``.
"""

from __future__ import annotations

import logging
import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy import func, select

from app.models import (
    AudioCue,
    AudioJob,
    AudioNarration,
    AudioProject,
    ScriptProject,
    ScriptScene,
    VideoProject,
    VideoRenderJob,
    VisualAsset,
    VisualProject,
    VisualRenderJob,
)

if TYPE_CHECKING:
    from app.core.config import Settings
    from app.database.engine import Database
    from app.visual.service import VisualProductionService

logger = logging.getLogger(__name__)

VISUAL_NOTE = "Approved automatically when every scene finished rendering."
AUDIO_NOTE = "Approved automatically when the voiceover, music and effects finished."
_VISUAL_ACTIVE = ["queued", "retrying", "running", "cancel_requested"]
_AUDIO_ACTIVE = ["queued", "processing"]


def enabled(settings: Settings) -> bool:
    return bool(getattr(settings, "pipeline_auto_approve", True))


# ------------------------------------------------------------------------ visuals
async def after_visual_job(service: VisualProductionService, job_id: uuid.UUID) -> dict[str, Any]:
    """Called by the visual worker after a job ends (finished, failed or given up)."""
    if not enabled(service.settings):
        return {"skipped": "disabled"}
    async with service.database.session_factory() as session:
        job = await session.get(VisualRenderJob, job_id)
        if job is None:
            return {"skipped": "job_missing"}
        project = await session.get(VisualProject, job.visual_project_id)
        if project is None:
            return {"skipped": "project_missing"}
        active = await session.scalar(
            select(func.count())
            .select_from(VisualRenderJob)
            .where(
                VisualRenderJob.visual_project_id == project.id,
                VisualRenderJob.status.in_(_VISUAL_ACTIVE),
            )
        )
        if active:
            return {"skipped": "still_rendering", "active_jobs": int(active)}
        scenes = await session.scalar(
            select(func.count())
            .select_from(ScriptScene)
            .where(ScriptScene.version_id == project.script_version_id)
        )
        covered = await session.scalar(
            select(func.count(func.distinct(VisualAsset.script_scene_id))).where(
                VisualAsset.visual_project_id == project.id,
                VisualAsset.script_scene_id.is_not(None),
                VisualAsset.storage_key.is_not(None),
                VisualAsset.content_type.like("video/%"),
                VisualAsset.status.not_in(["failed", "cancelled", "rejected", "planned"]),
            )
        )
        project_id, already = project.id, project.status == "approved"
        script_version_id = project.script_version_id
    if not covered or (scenes and covered < scenes):
        # A one-off preview, or scenes that failed: leave it for a person to finish.
        return {"skipped": "scenes_missing", "scenes": int(scenes or 0), "ready": int(covered or 0)}
    result: dict[str, Any] = {"visual_project_id": str(project_id)}
    if not already:
        from app.visual.autopilot import approve_generated

        bulk = await approve_generated(service, project_id, VISUAL_NOTE)
        result["approved_assets"] = bulk["approved"]
        result["skipped_assets"] = len(bulk["skipped"])
        try:
            await service.approve_project(project_id, VISUAL_NOTE)
            result["visual_project_approved"] = True
        except Exception as exc:  # the reviewer can still approve by hand
            result["visual_project_approved"] = False
            result["reason"] = str(exc)[:300]
            logger.warning("visual_auto_approve_failed", extra={"project_id": str(project_id)})
            return result
    result["video"] = await start_video_if_ready(
        service.database, service.settings, script_version_id
    )
    return result


# -------------------------------------------------------------------------- audio
async def after_audio_job(
    database: Database, settings: Settings, job_id: uuid.UUID
) -> dict[str, Any]:
    """Called by the audio worker after a job ends."""
    if not enabled(settings):
        return {"skipped": "disabled"}
    from app.audio import autopilot as audio_autopilot
    from app.audio.workflow import AudioProductionService

    async with database.session_factory() as session:
        job = await session.get(AudioJob, job_id)
        if job is None:
            return {"skipped": "job_missing"}
        project = await session.get(AudioProject, job.audio_project_id)
        if project is None:
            return {"skipped": "project_missing"}
        project_id = project.id
        script_version_id = project.script_version_id
        if job.job_type == "mix":
            if project.status == "approved":
                return {
                    "audio_project_id": str(project_id),
                    "video": await start_video_if_ready(database, settings, script_version_id),
                }
            if project.status == "failed":
                retried = await _retry_mix(session, settings, project)
                if retried:
                    return {"audio_project_id": str(project_id), "mix_retried": retried}
            return {"skipped": f"mix_{project.status}"}
        if job.job_type not in {"narration", "cue"}:
            return {"skipped": f"job_type_{job.job_type}"}
        active = await session.scalar(
            select(func.count())
            .select_from(AudioJob)
            .where(
                AudioJob.audio_project_id == project_id,
                AudioJob.status.in_(_AUDIO_ACTIVE),
            )
        )
        if active:
            return {"skipped": "still_generating", "active_jobs": int(active)}
        if project.status in {"approved", "mixing"}:
            return {"skipped": f"audio_{project.status}"}
        finished_takes = await session.scalar(
            select(func.count())
            .select_from(AudioNarration)
            .where(
                AudioNarration.audio_project_id == project_id,
                AudioNarration.status.in_(["completed", "approved"]),
            )
        )
        if not finished_takes:
            return {"skipped": "no_voiceover"}
        waiting = await session.scalar(
            select(func.count())
            .select_from(AudioCue)
            .where(
                AudioCue.audio_project_id == project_id,
                AudioCue.status.in_(["queued", "generating"]),
            )
        )
        if waiting:
            return {"skipped": "cues_pending"}
        service = AudioProductionService(session, settings=settings)
        try:
            result = await audio_autopilot.approve_all(
                service, project_id, note=AUDIO_NOTE, mix=True, finalize=True
            )
        finally:
            await service.close()
    return {"audio_project_id": str(project_id), **result}


MIX_RETRIES = 2
SPACE_RETRIES = 3
_SPACE_ERRORS = ("no space left", "storage is full", "errno 28")


def _failed_for_space(project: AudioProject) -> bool:
    error = str(project.last_error or "").casefold()
    return any(mark in error for mark in _SPACE_ERRORS)


async def _retry_mix(
    session: Any, settings: Settings, project: AudioProject, *, after_restart: bool = False
) -> str | None:
    """Queue the programme mix again for an autopilot project whose mix failed.

    Only projects the autopilot finalises (``approve_on_master``) are retried, and at most
    ``MIX_RETRIES`` times, so a mix that keeps failing stops and shows its error.
    """
    from app.audio.workflow import AudioProductionService

    config = dict(project.settings or {})
    pending = config.get("approve_on_master")
    retries = int(config.get("auto_mix_retries") or 0)
    if not pending:
        return None
    if _failed_for_space(project):
        # A full disk is not cured by trying again at once. It is retried at start-up,
        # after leftovers have been cleared, on its own small budget.
        space = int(config.get("auto_mix_space_retries") or 0)
        if not after_restart or space >= SPACE_RETRIES:
            return None
        project.settings = {**config, "auto_mix_space_retries": space + 1}
    elif retries >= MIX_RETRIES:
        return None
    else:
        project.settings = {**config, "auto_mix_retries": retries + 1}
    await session.commit()
    service = AudioProductionService(session, settings=settings)
    try:
        job = await service.request_mix(project.id)
    except Exception as exc:  # timeline changed or rights missing: a person decides
        logger.warning("audio_mix_retry_refused project=%s: %s", project.id, str(exc)[:300])
        return None
    finally:
        await service.close()
    # request_mix keeps project settings, so the finished mix is still approved for video.
    logger.info("audio_mix_retried project=%s attempt=%s", project.id, retries + 1)
    return str(job.id)


async def retry_failed_mixes(database: Database, settings: Settings) -> list[str]:
    """At start-up, re-queue autopilot mixes that failed or were cut off by a restart."""
    if not enabled(settings):
        return []
    retried: list[str] = []
    async with database.session_factory() as session:
        # First give back what failed mixes left on the disk, so the retries have room.
        from app.audio import reclaim
        from app.audio.storage import build_audio_asset_storage

        storage = build_audio_asset_storage(settings)
        try:
            report = await reclaim.reclaim_mix_storage(session, storage)
            if report["files"]:
                logger.info(
                    "audio_storage_reclaimed files=%s freed_mb=%s",
                    report["files"],
                    report["freed_bytes"] // 1_000_000,
                )
        except Exception:
            logger.exception("audio_storage_reclaim_failed")
            await session.rollback()
        finally:
            await storage.close()
        projects = list(
            (
                await session.scalars(select(AudioProject).where(AudioProject.status == "failed"))
            ).all()
        )
        for project in projects:
            if not (project.settings or {}).get("approve_on_master"):
                continue
            active = await session.scalar(
                select(func.count())
                .select_from(AudioJob)
                .where(
                    AudioJob.audio_project_id == project.id,
                    AudioJob.status.in_(_AUDIO_ACTIVE),
                )
            )
            if active:
                continue
            job_id = await _retry_mix(session, settings, project, after_restart=True)
            if job_id:
                retried.append(job_id)
    return retried


# -------------------------------------------------------------------------- video
async def start_video_if_ready(
    database: Database, settings: Settings, script_version_id: uuid.UUID | None
) -> dict[str, Any]:
    """Create (or reuse) the video project and start the first cut once both sides pass."""
    if script_version_id is None:
        return {"started": False, "reason": "no_script_version"}
    from app.video.autopilot import auto_produce
    from app.video.workflow import VideoEditingService

    async with database.session_factory() as session:
        visual = await session.scalar(
            select(VisualProject).where(VisualProject.script_version_id == script_version_id)
        )
        audio = await session.scalar(
            select(AudioProject).where(AudioProject.script_version_id == script_version_id)
        )
        if visual is None or visual.status != "approved":
            return {"started": False, "reason": "visuals_not_approved"}
        if audio is None or audio.status != "approved":
            return {"started": False, "reason": "audio_not_approved"}
        video = await session.scalar(
            select(VideoProject).where(VideoProject.script_version_id == script_version_id)
        )
        if video is not None:
            if video.status == "approved":
                return {"started": False, "reason": "video_already_approved"}
            rendered = await session.scalar(
                select(func.count())
                .select_from(VideoRenderJob)
                .where(
                    VideoRenderJob.video_project_id == video.id,
                    VideoRenderJob.status.in_(["queued", "running", "cancelling", "completed"]),
                )
            )
            if rendered:
                return {
                    "started": False,
                    "reason": "already_rendering",
                    "project_id": str(video.id),
                }
        service = VideoEditingService(session, settings=settings)
        try:
            if video is None:
                script = await session.get(ScriptProject, visual.script_project_id)
                video = await service.create_project(
                    {
                        "title": (getattr(script, "title", None) or "Documentary")[:300],
                        "script_id": str(visual.script_project_id),
                        "visual_project_id": str(visual.id),
                        "audio_project_id": str(audio.id),
                        "burn_subtitles": bool(settings.video_burn_subtitles),
                    }
                )
            else:
                video.visual_project_id = visual.id
                video.audio_project_id = audio.id
                await session.commit()
            produced = await auto_produce(service, video.id)
        except Exception as exc:
            logger.warning(
                "video_auto_start_failed",
                extra={"script_version_id": str(script_version_id), "error": str(exc)[:300]},
            )
            return {"started": False, "reason": str(exc)[:300]}
        finally:
            await service.close()
    return {
        "started": True,
        "project_id": str(video.id),
        "render_job_id": produced.get("render_job_id"),
        "render_scope": produced.get("render_scope"),
    }

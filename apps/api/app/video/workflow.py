"""Phase 7 video editing service and the eight-agent LangGraph workflow.

The service owns every mutation (non-destructive timeline versions, render
queue, QA, deliverables, human approvals). The LangGraph workflow orchestrates
the eight deterministic agents over a shared, preloaded context.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import hashlib
import json
import logging
import shutil
import uuid
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any, TypedDict, cast

from app.core.config import Settings, get_settings
from app.core.spoken_text import spoken_text
from app.models.audio import (
    AudioAlignmentRecord,
    AudioAsset,
    AudioCue,
    AudioMixSession,
    AudioNarration,
    AudioProject,
    AudioTimelineEntry,
)
from app.models.storytelling import ScriptChapter, ScriptProject, ScriptScene, ScriptVersion
from app.models.video import (
    VideoApproval,
    VideoDeliveryPackage,
    VideoEditorialRevision,
    VideoProject,
    VideoQaReport,
    VideoQcFinding,
    VideoRenderJob,
    VideoRenderOutput,
    VideoRenderProfile,
    VideoSubtitleSegment,
    VideoSubtitleTrack,
    VideoTimelineClip,
    VideoTimelineTrack,
    VideoTimelineVersion,
)
from app.models.visual import VisualAsset, VisualProject
from app.video.agents import (
    AgentContext,
    AudioVisualIntegrationAgent,
    BaseAgent,
    EditorialAssemblyDirectorAgent,
    FinalVideoQAAgent,
    GraphicsCaptionAgent,
    PacingContinuityAgent,
    RenderingDeliveryAgent,
    SceneEditingAgent,
    TimelineSynchronisationAgent,
)
from app.video.processing import (
    FFmpegVideoProcessor,
    RenderProfileSpec,
    VideoProcessCancelled,
    VideoProcessingError,
)
from app.video.qa import (
    analyze_render,
    build_qa_report_payload,
)
from app.video.storage import (
    VideoAssetStorage,
    build_video_asset_storage,
    local_work_dir,
    safe_filename,
    video_object_key,
)
from app.video.subtitles import (
    build_srt,
    build_vtt,
    segments_from_narration_span,
    segments_from_word_alignments,
    validate_segments,
    write_subtitle_files,
)
from app.video.timeline import (
    ClipSpec,
    SubtitleSegmentSpec,
    TimelineDocument,
    TimelineError,
    TrackSpec,
    compile_timeline,
    rebase_range,
)
from langgraph.graph import END, START, StateGraph
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

RENDERABLE_STATUSES = {"queued", "running"}


def utcnow():
    from datetime import UTC, datetime

    return datetime.now(UTC).replace(tzinfo=None)


class VideoWorkflowError(RuntimeError):
    def __init__(self, message: str, *, status_code: int = 400, code: str = "video_workflow_error"):
        super().__init__(message)
        self.status_code = status_code
        self.code = code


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


def _iso(value: Any) -> str | None:
    return value.isoformat() if hasattr(value, "isoformat") else None


# --------------------------------------------------------------------- service


class VideoEditingService:
    """Video department orchestration over the shared Phase 1–6 database."""

    def __init__(
        self,
        db: AsyncSession,
        *,
        settings: Settings | None = None,
        storage: VideoAssetStorage | None = None,
        processor: FFmpegVideoProcessor | None = None,
        processor_factory: Callable[[Settings], FFmpegVideoProcessor] = FFmpegVideoProcessor,
    ) -> None:
        self.db = db
        self.settings = settings or get_settings()
        self.storage = storage or build_video_asset_storage(self.settings)
        self.processor = processor or processor_factory(self.settings)

    async def close(self) -> None:
        with contextlib.suppress(Exception):
            await self.storage.close()

    # ------------------------------------------------------------- projects
    async def list_projects(self, *, limit: int = 50, offset: int = 0) -> list[VideoProject]:
        rows = await self.db.scalars(
            select(VideoProject)
            .order_by(VideoProject.updated_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(rows)

    async def count_projects(self) -> int:
        return int(await self.db.scalar(select(func.count()).select_from(VideoProject)) or 0)

    async def get_project(self, project_id: uuid.UUID, *, for_update: bool = False) -> VideoProject:
        statement = select(VideoProject).where(VideoProject.id == project_id)
        if for_update:
            statement = statement.with_for_update()
        project = await self.db.scalar(statement)
        if project is None:
            raise VideoWorkflowError("Video project not found.", status_code=404, code="not_found")
        return project

    async def create_project(self, payload: dict[str, Any]) -> VideoProject:
        title = str(payload.get("title") or "").strip()
        if not title:
            raise VideoWorkflowError("Project title is required.")
        script_id = payload.get("script_id")
        if not script_id:
            raise VideoWorkflowError("script_id is required: assembly is script-driven.")
        try:
            script_uuid = uuid.UUID(str(script_id))
        except ValueError:
            raise VideoWorkflowError("script_id must be a UUID.") from None
        script_project = await self.db.get(ScriptProject, script_uuid)
        if script_project is None:
            raise VideoWorkflowError("Linked script project does not exist.", status_code=404)

        script_version = await self._active_script_version(script_project)
        visual_project_id = payload.get("visual_project_id")
        audio_project_id = payload.get("audio_project_id")
        if visual_project_id:
            visual = await self.db.get(VisualProject, uuid.UUID(str(visual_project_id)))
            if visual is None:
                raise VideoWorkflowError("Linked visual project does not exist.", status_code=404)
        if audio_project_id:
            audio = await self.db.get(AudioProject, uuid.UUID(str(audio_project_id)))
            if audio is None:
                raise VideoWorkflowError("Linked audio project does not exist.", status_code=404)
        if not visual_project_id and not audio_project_id and script_version is not None:
            # resolve links from the script version when not supplied
            visual = await self.db.scalar(
                select(VisualProject).where(VisualProject.script_version_id == script_version.id)
            )
            audio = await self.db.scalar(
                select(AudioProject).where(AudioProject.script_version_id == script_version.id)
            )
            visual_project_id = str(visual.id) if visual else None
            audio_project_id = str(audio.id) if audio else None

        fps_num = int(payload.get("fps_num") or self.settings.video_default_fps_num)
        fps_den = int(payload.get("fps_den") or self.settings.video_default_fps_den)
        width = int(payload.get("width") or self.settings.video_default_width)
        height = int(payload.get("height") or self.settings.video_default_height)
        target = payload.get("target_duration_seconds")

        owner_value = payload.get("owner_id")
        project = VideoProject(
            id=uuid.uuid4(),
            title=title,
            script_project_id=script_uuid,
            visual_project_id=uuid.UUID(str(visual_project_id)) if visual_project_id else None,
            audio_project_id=uuid.UUID(str(audio_project_id)) if audio_project_id else None,
            owner_id=uuid.UUID(str(owner_value)) if owner_value else None,
            status="draft",
            script_version_id=script_version.id if script_version else None,
            output_profile={
                "profile_key": payload.get("profile_key"),
                "burn_subtitles": bool(payload.get("burn_subtitles", False)),
                "fps_num": fps_num,
                "fps_den": fps_den,
                "width": width,
                "height": height,
            },
            project_metadata={
                "target_duration_seconds": float(target) if target else None,
                "created_from": "api",
            },
        )
        self.db.add(project)
        await self.db.flush()

        initial = TimelineDocument(fps_num=fps_num, fps_den=fps_den, width=width, height=height)
        version = self._build_version(
            project,
            document=initial.to_dict(),
            note="Initial empty timeline",
            actor="system",
            status="draft",
        )
        self.db.add(version)
        await self.db.flush()
        project.active_timeline_version_id = version.id
        await self.db.commit()
        await self.db.refresh(project)
        return project

    async def _active_script_version(self, script_project: ScriptProject) -> ScriptVersion | None:
        if script_project.active_version_id:
            version = await self.db.get(ScriptVersion, script_project.active_version_id)
            if version is not None:
                return version
        return cast(
            ScriptVersion | None,
            await self.db.scalar(
                select(ScriptVersion)
                .where(ScriptVersion.project_id == script_project.id)
                .order_by(ScriptVersion.version_number.desc())
                .limit(1)
            ),
        )

    # ------------------------------------------------------------ readiness
    async def readiness(self, project_id: uuid.UUID) -> dict[str, Any]:
        project = await self.get_project(project_id)
        checks: list[dict[str, Any]] = []

        def add(check_id: str, label: str, status_: str, detail: str, blocking: bool) -> None:
            checks.append(
                {
                    "id": check_id,
                    "label": label,
                    "status": status_,  # passed | failed | warning
                    "detail": detail,
                    "blocking": blocking and status_ == "failed",
                }
            )

        # script
        script_project = await self.db.get(ScriptProject, project.script_project_id)
        version = await self._active_script_version(script_project) if script_project else None
        if version is None:
            add("script", "Phase 4 script", "failed", "No script version available.", True)
        elif str(version.status) != "approved":
            add(
                "script",
                "Phase 4 script",
                "failed",
                f"Script version status is '{version.status}', not approved.",
                True,
            )
        else:
            add(
                "script",
                "Phase 4 script",
                "passed",
                f"Approved version v{version.version_number}.",
                True,
            )

        # visual
        visual = (
            await self.db.get(VisualProject, project.visual_project_id)
            if project.visual_project_id
            else None
        )
        if project.visual_project_id is None:
            add("visual_project", "Phase 5 visual project", "warning", "Not linked.", False)
        elif visual is None:
            add(
                "visual_project",
                "Phase 5 visual project",
                "failed",
                "Linked project missing.",
                True,
            )
        elif str(visual.status) in {"approved", "completed", "ready", "delivered"}:
            add(
                "visual_project",
                "Phase 5 visual project",
                "passed",
                f"Status '{visual.status}'.",
                True,
            )
        else:
            # Rendering a cut before the final visual sign-off is the reviewer's call.
            add(
                "visual_project",
                "Phase 5 visual project",
                "warning",
                f"Status '{visual.status}' is not approved yet.",
                False,
            )

        asset_count = 0
        if visual is not None:
            asset_count = int(
                await self.db.scalar(
                    select(func.count())
                    .select_from(VisualAsset)
                    .where(
                        VisualAsset.visual_project_id == visual.id,
                        VisualAsset.storage_key.is_not(None),
                    )
                )
                or 0
            )
        if visual is not None:
            if asset_count == 0:
                add(
                    "visual_assets",
                    "Phase 5 media",
                    "failed",
                    "No rendered assets with files.",
                    True,
                )
            else:
                add(
                    "visual_assets",
                    "Phase 5 media",
                    "passed",
                    f"{asset_count} asset file(s) ready.",
                    True,
                )

        # audio
        audio = (
            await self.db.get(AudioProject, project.audio_project_id)
            if project.audio_project_id
            else None
        )
        if project.audio_project_id is None:
            add("audio_project", "Phase 6 audio project", "warning", "Not linked.", False)
        elif audio is None:
            add(
                "audio_project",
                "Phase 6 audio project",
                "failed",
                "Linked project missing.",
                True,
            )
        elif str(audio.status) == "approved":
            add(
                "audio_project",
                "Phase 6 audio project",
                "passed",
                "Audio project approved.",
                True,
            )
        else:
            add(
                "audio_project",
                "Phase 6 audio project",
                "warning",
                f"Status '{audio.status}', not approved yet.",
                False,
            )

        narration_count = 0
        if audio is not None:
            narration_count = int(
                await self.db.scalar(
                    select(func.count())
                    .select_from(AudioNarration)
                    .where(
                        AudioNarration.audio_project_id == audio.id,
                        AudioNarration.approved_asset_id.is_not(None),
                    )
                )
                or 0
            )
            if narration_count == 0:
                add(
                    "narration",
                    "Approved narration",
                    "failed",
                    "No approved narration assets.",
                    True,
                )
            else:
                add(
                    "narration",
                    "Approved narration",
                    "passed",
                    f"{narration_count} approved narration(s).",
                    True,
                )
            mix = await self.db.scalar(
                select(AudioMixSession)
                .where(
                    AudioMixSession.audio_project_id == audio.id,
                    AudioMixSession.output_asset_id.is_not(None),
                )
                .order_by(AudioMixSession.created_at.desc())
                .limit(1)
            )
            add(
                "music_mix",
                "Music / mix bed",
                "passed" if mix else "warning",
                "Master mix available." if mix else "No completed audio mix yet.",
                False,
            )

        # tooling
        caps = self.processor.capabilities()
        add(
            "ffmpeg",
            "FFmpeg renderer",
            "passed" if caps.get("ffmpeg") else "failed",
            "FFmpeg available." if caps.get("ffmpeg") else "FFmpeg missing on this host.",
            True,
        )
        add(
            "ffprobe",
            "FFprobe validation",
            "passed" if caps.get("ffprobe") else "failed",
            "FFprobe available."
            if caps.get("ffprobe")
            else "FFprobe missing; outputs cannot be validated.",
            True,
        )
        add(
            "font",
            "On-screen text font",
            "passed" if caps.get("font_file") else "warning",
            "Font found." if caps.get("font_file") else "No font file for drawtext graphics.",
            False,
        )

        # timeline state
        version_row, document, findings = await self._load_current_timeline(project)
        if version_row is None:
            add("timeline", "Timeline", "warning", "No timeline saved yet.", False)
        else:
            critical = [f for f in findings if f.severity == "critical"]
            if critical:
                codes = ", ".join(sorted({f.code for f in critical})[:6])
                add(
                    "timeline",
                    "Timeline",
                    "failed",
                    f"{len(critical)} critical finding(s): {codes}",
                    True,
                )
            else:
                add(
                    "timeline",
                    "Timeline",
                    "passed",
                    f"Version {version_row.version_number} valid "
                    f"({document.duration_frames if document else 0} frames).",
                    True,
                )

        blocking_failed = [c for c in checks if c["blocking"]]
        warnings = [c for c in checks if c["status"] == "warning"]
        status_ = (
            "blocked" if blocking_failed else ("ready" if not warnings else "ready_with_warnings")
        )
        project.readiness_report = {
            "status": status_,
            "checks": checks,
            "critical_gaps": [c["id"] for c in blocking_failed],
            "checked_at": utcnow().isoformat(),
        }
        await self.db.commit()
        return {
            "project_id": str(project.id),
            "status": status_,
            "checks": checks,
            "critical_gaps": [c["id"] for c in blocking_failed],
            "warning_count": len(warnings),
            "checked_at": utcnow().isoformat(),
        }

    # ------------------------------------------------------------- timeline
    def _build_version(
        self,
        project: VideoProject,
        *,
        document: dict[str, Any],
        note: str,
        actor: str,
        status: str,
    ) -> VideoTimelineVersion:
        compiled = compile_timeline(TimelineDocument.from_dict(document))
        payload = _json(document)
        checksum = hashlib.sha256(
            json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()
        next_number = 1  # create_project only ever writes the first version
        version = VideoTimelineVersion(
            id=uuid.uuid4(),
            video_project_id=project.id,
            version_number=next_number,
            document=payload,
            status=status,
            source_hash=checksum,
            created_by=actor,
            note=str(note or ""),
            compile_report={
                "findings": [f.to_dict() for f in compiled.findings],
                "duration_frames": compiled.duration_frames,
                "renderable": compiled.renderable,
            },
            created_at=utcnow(),
        )
        return version

    async def _next_version_number(self, project_id: uuid.UUID) -> int:
        current = await self.db.scalar(
            select(func.max(VideoTimelineVersion.version_number)).where(
                VideoTimelineVersion.video_project_id == project_id
            )
        )
        return int(current or 0) + 1

    async def _load_current_timeline(
        self, project: VideoProject
    ) -> tuple[VideoTimelineVersion | None, TimelineDocument | None, list[Any]]:
        version: VideoTimelineVersion | None = None
        if project.active_timeline_version_id:
            version = await self.db.get(VideoTimelineVersion, project.active_timeline_version_id)
        if version is None:
            version = await self.db.scalar(
                select(VideoTimelineVersion)
                .where(VideoTimelineVersion.video_project_id == project.id)
                .order_by(VideoTimelineVersion.version_number.desc())
                .limit(1)
            )
        if version is None:
            return None, None, []
        document = TimelineDocument.from_dict(version.document or {})
        findings = compile_timeline(document).findings
        return version, document, findings

    async def get_timeline(self, project_id: uuid.UUID) -> dict[str, Any]:
        project = await self.get_project(project_id)
        version, document, findings = await self._load_current_timeline(project)
        return {
            "project": _project_dict(project),
            "version": _version_dict(version) if version else None,
            "document": _json(version.document) if version else None,
            "findings": [f.to_dict() for f in findings],
            "renderable": not any(f.severity == "critical" for f in findings),
        }

    async def put_timeline(
        self,
        project_id: uuid.UUID,
        document: dict[str, Any],
        *,
        note: str = "",
        actor: str = "user",
    ) -> dict[str, Any]:
        project = await self.get_project(project_id, for_update=True)
        if not isinstance(document, dict) or "tracks" not in document:
            raise VideoWorkflowError(
                "Timeline document must be an object with a 'tracks' array.",
                code="invalid_timeline_document",
            )
        try:
            doc = TimelineDocument.from_dict(document)
        except (TypeError, ValueError, TimelineError) as exc:
            raise VideoWorkflowError(
                f"Timeline document could not be parsed: {exc}",
                code="invalid_timeline_document",
            ) from None
        findings = compile_timeline(doc).findings
        critical = [f for f in findings if f.severity == "critical"]
        version = await self._persist_document(
            project,
            doc,
            note=note or "Timeline edit",
            actor=actor,
            status="draft" if critical else "validated",
        )
        await self._record_revision(
            project,
            kind="timeline_edit",
            summary=note or "Timeline saved",
            actor=actor,
            before_version_id=project.active_timeline_version_id,
            after_version_id=version.id,
            details={
                "critical_findings": [f.code for f in critical],
                "duration_frames": doc.duration_frames,
            },
        )
        project.active_timeline_version_id = version.id
        await self.db.commit()
        return {
            "version": _version_dict(version),
            "findings": [f.to_dict() for f in findings],
            "renderable": not critical,
        }

    async def _persist_document(
        self,
        project: VideoProject,
        doc: TimelineDocument,
        *,
        note: str,
        actor: str,
        status: str,
    ) -> VideoTimelineVersion:
        findings = compile_timeline(doc).findings
        payload = _json(doc.to_dict())
        checksum = hashlib.sha256(
            json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()
        version = VideoTimelineVersion(
            id=uuid.uuid4(),
            video_project_id=project.id,
            version_number=await self._next_version_number(project.id),
            document=payload,
            status=status,
            source_hash=checksum,
            created_by=actor,
            note=str(note or ""),
            compile_report={
                "findings": [f.to_dict() for f in findings],
                "duration_frames": doc.duration_frames,
                "renderable": not any(f.severity == "critical" for f in findings),
            },
            created_at=utcnow(),
        )
        self.db.add(version)
        await self.db.flush()
        await self._sync_subtitle_rows(version, doc)
        await self._sync_track_rows(version, doc)
        return version

    async def _sync_subtitle_rows(
        self, version: VideoTimelineVersion, doc: TimelineDocument
    ) -> None:
        """Mirror subtitle segments of an immutable version into queryable rows."""
        old_tracks = list(
            await self.db.scalars(
                select(VideoSubtitleTrack).where(
                    VideoSubtitleTrack.timeline_version_id == version.id
                )
            )
        )
        for track_row in old_tracks:
            segments = await self.db.scalars(
                select(VideoSubtitleSegment).where(
                    VideoSubtitleSegment.subtitle_track_id == track_row.id
                )
            )
            for row in segments:
                await self.db.delete(row)
            await self.db.delete(track_row)
        await self.db.flush()
        if not doc.subtitles:
            return
        track_row = VideoSubtitleTrack(
            id=uuid.uuid4(),
            timeline_version_id=version.id,
            track_key="main",
            language="en",
            label="Subtitles",
            created_at=utcnow(),
        )
        self.db.add(track_row)
        await self.db.flush()
        for index, segment in enumerate(
            sorted(doc.subtitles, key=lambda s: (s.start_frame, s.order_index))
        ):
            self.db.add(
                VideoSubtitleSegment(
                    id=uuid.uuid4(),
                    subtitle_track_id=track_row.id,
                    start_frame=segment.start_frame,
                    end_frame=segment.end_frame,
                    text=segment.text,
                    speaker=segment.speaker,
                    source=segment.source,
                    confidence=segment.confidence,
                    order_index=int(segment.order_index or index),
                    segment_metadata=_json(segment.metadata),
                    updated_at=utcnow(),
                )
            )
        await self.db.flush()

    async def _sync_track_rows(self, version: VideoTimelineVersion, doc: TimelineDocument) -> None:
        """Mirror tracks/clips of an immutable version into queryable rows."""
        old_tracks = list(
            await self.db.scalars(
                select(VideoTimelineTrack).where(
                    VideoTimelineTrack.timeline_version_id == version.id
                )
            )
        )
        for track_row in old_tracks:
            clips = await self.db.scalars(
                select(VideoTimelineClip).where(VideoTimelineClip.timeline_track_id == track_row.id)
            )
            for clip_row in clips:
                await self.db.delete(clip_row)
            await self.db.delete(track_row)
        await self.db.flush()
        for track in sorted(doc.tracks, key=lambda t: t.order_index):
            track_row = VideoTimelineTrack(
                id=uuid.uuid4(),
                timeline_version_id=version.id,
                track_key=track.track_key,
                kind=track.kind,
                label=track.label,
                order_index=track.order_index,
                muted=track.muted,
                locked=track.locked,
                track_metadata=_json(track.metadata),
            )
            self.db.add(track_row)
            await self.db.flush()
            for clip in track.clips:
                self.db.add(
                    VideoTimelineClip(
                        id=uuid.uuid4(),
                        timeline_version_id=version.id,
                        timeline_track_id=track_row.id,
                        source_kind=clip.source_kind,
                        source_asset_id=uuid.UUID(str(clip.source_asset_id))
                        if clip.source_asset_id
                        else None,
                        source_uri=clip.source_uri,
                        label=clip.label,
                        start_frame=clip.start_frame,
                        end_frame=clip.end_frame,
                        source_in_frame=clip.source_in_frame,
                        source_out_frame=clip.source_out_frame,
                        playback_rate=clip.playback_rate,
                        transform=_json(clip.transform),
                        effects=_json(clip.effects),
                        opacity=clip.opacity,
                        transition_in=_json(clip.transition_in),
                        transition_out=_json(clip.transition_out),
                        audio_gain_db=clip.audio_gain_db,
                        audio_fade_in_ms=clip.audio_fade_in_ms,
                        audio_fade_out_ms=clip.audio_fade_out_ms,
                        scene_id=uuid.UUID(str(clip.scene_id)) if clip.scene_id else None,
                        chapter_id=uuid.UUID(str(clip.chapter_id)) if clip.chapter_id else None,
                        narration_id=uuid.UUID(str(clip.narration_id))
                        if clip.narration_id
                        else None,
                        cue_id=uuid.UUID(str(clip.cue_id)) if clip.cue_id else None,
                        clip_metadata=_json(clip.metadata),
                        created_at=utcnow(),
                    )
                )
        await self.db.flush()

    async def _record_revision(
        self,
        project: VideoProject,
        *,
        kind: str,
        summary: str,
        actor: str,
        before_version_id: uuid.UUID | None,
        after_version_id: uuid.UUID | None,
        details: dict[str, Any] | None = None,
    ) -> VideoEditorialRevision:
        revision = VideoEditorialRevision(
            id=uuid.uuid4(),
            video_project_id=project.id,
            timeline_version_id=after_version_id,
            change_kind=kind,
            change_summary=str(summary or kind),
            author=actor,
            change_metadata={
                "before_version_id": str(before_version_id) if before_version_id else None,
                "after_version_id": str(after_version_id) if after_version_id else None,
                **(details or {}),
            },
            created_at=utcnow(),
        )
        self.db.add(revision)
        await self.db.flush()
        return revision

    async def list_versions(
        self, project_id: uuid.UUID, *, limit: int = 50, offset: int = 0
    ) -> dict[str, Any]:
        await self.get_project(project_id)
        total = int(
            await self.db.scalar(
                select(func.count())
                .select_from(VideoTimelineVersion)
                .where(VideoTimelineVersion.video_project_id == project_id)
            )
            or 0
        )
        rows = list(
            await self.db.scalars(
                select(VideoTimelineVersion)
                .where(VideoTimelineVersion.video_project_id == project_id)
                .order_by(VideoTimelineVersion.version_number.desc())
                .limit(limit)
                .offset(offset)
            )
        )
        return {
            "items": [_version_dict(row) for row in rows],
            "total": total,
            "revisions": [
                _revision_dict(row)
                for row in await self.db.scalars(
                    select(VideoEditorialRevision)
                    .where(VideoEditorialRevision.video_project_id == project_id)
                    .order_by(VideoEditorialRevision.created_at.desc())
                    .limit(20)
                )
            ],
        }

    async def get_version(self, project_id: uuid.UUID, version_id: uuid.UUID) -> dict[str, Any]:
        await self.get_project(project_id)
        version = await self.db.scalar(
            select(VideoTimelineVersion).where(
                VideoTimelineVersion.id == version_id,
                VideoTimelineVersion.video_project_id == project_id,
            )
        )
        if version is None:
            raise VideoWorkflowError("Timeline version not found.", status_code=404)
        document = TimelineDocument.from_dict(version.document or {})
        findings = compile_timeline(document).findings
        return {
            "version": _version_dict(version),
            "document": _json(version.document),
            "findings": [f.to_dict() for f in findings],
        }

    async def restore_version(
        self, project_id: uuid.UUID, version_id: uuid.UUID, *, actor: str = "user"
    ) -> dict[str, Any]:
        project = await self.get_project(project_id, for_update=True)
        source = await self.db.scalar(
            select(VideoTimelineVersion).where(
                VideoTimelineVersion.id == version_id,
                VideoTimelineVersion.video_project_id == project_id,
            )
        )
        if source is None:
            raise VideoWorkflowError("Timeline version not found.", status_code=404)
        doc = TimelineDocument.from_dict(source.document or {})
        version = await self._persist_document(
            project,
            doc,
            note=f"Restored from v{source.version_number}",
            actor=actor,
            status="validated",
        )
        await self._record_revision(
            project,
            kind="restore",
            summary=f"Restored timeline from v{source.version_number}",
            actor=actor,
            before_version_id=project.active_timeline_version_id,
            after_version_id=version.id,
            details={"restored_from_version_id": str(source.id)},
        )
        project.active_timeline_version_id = version.id
        await self.db.commit()
        return {"version": _version_dict(version), "restored_from": _version_dict(source)}

    async def list_revisions(self, project_id: uuid.UUID) -> list[dict[str, Any]]:
        await self.get_project(project_id)
        rows = await self.db.scalars(
            select(VideoEditorialRevision)
            .where(VideoEditorialRevision.video_project_id == project_id)
            .order_by(VideoEditorialRevision.created_at.desc())
        )
        return [_revision_dict(row) for row in rows]

    # ------------------------------------------------------ scenes and clips
    async def list_scenes(self, project_id: uuid.UUID) -> dict[str, Any]:
        project = await self.get_project(project_id)
        script_project = await self.db.get(ScriptProject, project.script_project_id)
        version = await self._active_script_version(script_project) if script_project else None
        if version is None:
            return {"items": [], "total": 0}
        scenes = list(
            await self.db.scalars(
                select(ScriptScene)
                .join(ScriptChapter, ScriptChapter.id == ScriptScene.chapter_id)
                .where(ScriptScene.version_id == version.id)
                .order_by(ScriptChapter.order_index, ScriptScene.order_index)
            )
        )
        visual_assets: dict[str, VisualAsset] = {}
        if project.visual_project_id:
            rows = await self.db.scalars(
                select(VisualAsset).where(
                    VisualAsset.visual_project_id == project.visual_project_id,
                    VisualAsset.script_scene_id.is_not(None),
                    VisualAsset.storage_key.is_not(None),
                )
            )
            for vis_asset in rows:
                if vis_asset.script_scene_id:
                    visual_assets[str(vis_asset.script_scene_id)] = vis_asset
        _, document, _ = await self._load_current_timeline(project)
        on_timeline: set[str] = set()
        if document:
            for track in document.tracks:
                for clip in track.clips:
                    if clip.scene_id:
                        on_timeline.add(str(clip.scene_id))
        items = []
        for scene in scenes:
            asset = visual_assets.get(str(scene.id))
            items.append(
                {
                    "id": str(scene.id),
                    "scene_key": scene.scene_key,
                    "title": scene.title,
                    "order_index": scene.order_index,
                    "estimated_duration_seconds": scene.estimated_duration_seconds,
                    "visual_category": scene.visual_category,
                    "visual_asset_id": str(asset.id) if asset else None,
                    "visual_asset_type": asset.asset_type if asset else None,
                    "has_media": asset is not None,
                    "on_timeline": str(scene.id) in on_timeline,
                }
            )
        return {"items": items, "total": len(items)}

    async def _current_document(
        self, project: VideoProject
    ) -> tuple[VideoTimelineVersion, TimelineDocument]:
        version, document, _ = await self._load_current_timeline(project)
        if version is None or document is None:
            raise VideoWorkflowError("No timeline exists yet.", status_code=409)
        return version, document

    async def list_clips(
        self, project_id: uuid.UUID, *, version_id: uuid.UUID | None = None
    ) -> dict[str, Any]:
        project = await self.get_project(project_id)
        if version_id:
            version = await self.db.get(VideoTimelineVersion, version_id)
            if version is None:
                raise VideoWorkflowError("Timeline version not found.", status_code=404)
            document = TimelineDocument.from_dict(version.document or {})
        else:
            version, document = await self._current_document(project)
        clips = [
            {**clip.to_dict(), "track_kind": track.kind, "track_label": track.label}
            for track in document.tracks
            for clip in track.clips
        ]
        clips.sort(key=lambda c: (c["start_frame"], c["track_key"]))
        return {
            "items": clips,
            "total": len(clips),
            "version_id": str(version.id) if version else None,
        }

    async def add_clip(
        self, project_id: uuid.UUID, payload: dict[str, Any], *, actor: str = "user"
    ) -> dict[str, Any]:
        project = await self.get_project(project_id, for_update=True)
        version, document = await self._current_document(project)
        track_key = str(payload.get("track_key") or "").strip()
        if not track_key:
            raise VideoWorkflowError("track_key is required.")
        track = document.track(track_key)
        if track is None:
            kind = str(payload.get("track_kind") or "video")
            if kind not in {
                "video",
                "b_roll",
                "graphics",
                "overlay",
                "narration",
                "music",
                "sfx",
                "ambience",
            }:
                raise VideoWorkflowError(f"Unknown track kind '{kind}'.")
            track = TrackSpec(
                track_key=track_key,
                kind=kind,
                label=str(payload.get("track_label") or track_key),
                order_index=len(document.tracks),
            )
            document.tracks.append(track)
        clip_data = dict(payload.get("clip") or payload)
        clip = ClipSpec.from_dict(clip_data, {"track_key": track.track_key, "kind": track.kind})
        if clip.end_frame <= clip.start_frame:
            raise VideoWorkflowError("clip end_frame must be greater than start_frame.")
        if any(existing.id == clip.id for existing in track.clips):
            raise VideoWorkflowError("Clip id already exists on this track.", code="duplicate_clip")
        track.clips.append(clip)
        new_version = await self._persist_document(
            project,
            document,
            note=f"Added clip '{clip.label or clip.id}'",
            actor=actor,
            status="validated",
        )
        await self._record_revision(
            project,
            kind="clip_add",
            summary=f"Added clip {clip.id}",
            actor=actor,
            before_version_id=version.id,
            after_version_id=new_version.id,
            details={"clip_id": clip.id, "track_key": track.track_key},
        )
        project.active_timeline_version_id = new_version.id
        await self.db.commit()
        return {"clip": clip.to_dict(), "version": _version_dict(new_version)}

    async def update_clip(
        self,
        project_id: uuid.UUID,
        clip_id: uuid.UUID,
        payload: dict[str, Any],
        *,
        actor: str = "user",
    ) -> dict[str, Any]:
        project = await self.get_project(project_id, for_update=True)
        version, document = await self._current_document(project)
        target: ClipSpec | None = None
        target_track: TrackSpec | None = None
        for track in document.tracks:
            for clip in track.clips:
                if str(clip.id) == str(clip_id):
                    target, target_track = clip, track
        if target is None or target_track is None:
            raise VideoWorkflowError("Clip not found.", status_code=404)
        allowed = {
            "label",
            "start_frame",
            "end_frame",
            "source_in_frame",
            "source_out_frame",
            "playback_rate",
            "opacity",
            "transform",
            "effects",
            "transition_in",
            "transition_out",
            "audio_gain_db",
            "audio_fade_in_ms",
            "audio_fade_out_ms",
            "chapter_id",
            "scene_id",
            "metadata",
        }
        for key, value in (payload.get("clip") or payload).items():
            if key in {"id", "track_key", "kind"}:
                continue
            if key not in allowed:
                raise VideoWorkflowError(f"Field '{key}' cannot be updated.")
            setattr(target, key, value)
        if target.end_frame <= target.start_frame:
            raise VideoWorkflowError("clip end_frame must be greater than start_frame.")
        new_version = await self._persist_document(
            project, document, note=f"Updated clip {clip_id}", actor=actor, status="validated"
        )
        await self._record_revision(
            project,
            kind="clip_update",
            summary=f"Updated clip {clip_id}",
            actor=actor,
            before_version_id=version.id,
            after_version_id=new_version.id,
            details={"clip_id": str(clip_id)},
        )
        project.active_timeline_version_id = new_version.id
        await self.db.commit()
        return {"clip": target.to_dict(), "version": _version_dict(new_version)}

    async def delete_clip(
        self, project_id: uuid.UUID, clip_id: uuid.UUID, *, actor: str = "user"
    ) -> dict[str, Any]:
        project = await self.get_project(project_id, for_update=True)
        version, document = await self._current_document(project)
        removed = False
        for track in document.tracks:
            before = len(track.clips)
            track.clips = [c for c in track.clips if str(c.id) != str(clip_id)]
            removed = removed or len(track.clips) != before
        if not removed:
            raise VideoWorkflowError("Clip not found.", status_code=404)
        new_version = await self._persist_document(
            project, document, note=f"Deleted clip {clip_id}", actor=actor, status="validated"
        )
        await self._record_revision(
            project,
            kind="clip_delete",
            summary=f"Deleted clip {clip_id}",
            actor=actor,
            before_version_id=version.id,
            after_version_id=new_version.id,
            details={"clip_id": str(clip_id)},
        )
        project.active_timeline_version_id = new_version.id
        await self.db.commit()
        return {"deleted": True, "version": _version_dict(new_version)}

    # ------------------------------------------------------------- subtitles
    async def get_subtitles(
        self, project_id: uuid.UUID, *, version_id: uuid.UUID | None = None
    ) -> dict[str, Any]:
        project = await self.get_project(project_id)
        if version_id:
            version = await self.db.get(VideoTimelineVersion, version_id)
            if version is None:
                raise VideoWorkflowError("Timeline version not found.", status_code=404)
            document = TimelineDocument.from_dict(version.document or {})
        else:
            version, document = await self._current_document(project)
        segments = sorted(document.subtitles, key=lambda s: (s.start_frame, s.order_index))
        validation = validate_segments(
            segments,
            fps_num=document.fps_num,
            fps_den=document.fps_den,
            settings=self.settings,
        )
        return {
            "segments": [s.to_dict() for s in segments],
            "fps_num": document.fps_num,
            "fps_den": document.fps_den,
            "validation": validation.to_dict(),
            "version_id": str(version.id) if version else None,
        }

    async def generate_subtitles(
        self, project_id: uuid.UUID, *, actor: str = "user"
    ) -> dict[str, Any]:
        """Generate subtitle segments from real Phase 6 narration placement."""
        project = await self.get_project(project_id, for_update=True)
        if not project.audio_project_id:
            raise VideoWorkflowError(
                "No audio project linked; there is no approved narration to subtitle.",
                status_code=409,
                code="no_audio_project",
            )
        version, document = await self._current_document(project)
        entries = list(
            await self.db.scalars(
                select(AudioTimelineEntry).where(
                    AudioTimelineEntry.audio_project_id == project.audio_project_id,
                    AudioTimelineEntry.status == "active",
                    AudioTimelineEntry.narration_id.is_not(None),
                )
            )
        )
        if not entries:
            raise VideoWorkflowError(
                "No narration entries on the approved audio timeline.",
                status_code=409,
                code="no_narration_timeline",
            )

        segments: list[SubtitleSegmentSpec] = []
        sources: dict[str, int] = {"word_alignment": 0, "narration_span": 0}
        warnings: list[str] = []
        for entry in sorted(entries, key=lambda e: e.start_seconds):
            narration = await self.db.get(AudioNarration, entry.narration_id)
            if narration is None:
                continue
            text = spoken_text(narration.text or narration.prepared_text or "")
            if not text:
                continue
            start_seconds = float(entry.start_seconds or 0)
            end_seconds = float(
                entry.end_seconds or (start_seconds + float(narration.duration_seconds or 0))
            )
            if end_seconds <= start_seconds:
                continue
            words: list[dict[str, Any]] = []
            if narration.alignment_data:
                words = list(narration.alignment_data)
            else:
                record = await self.db.scalar(
                    select(AudioAlignmentRecord)
                    .where(AudioAlignmentRecord.narration_id == narration.id)
                    .order_by(AudioAlignmentRecord.created_at.desc())
                    .limit(1)
                )
                if record is not None and record.word_alignments:
                    words = list(record.word_alignments)
            produced: list[SubtitleSegmentSpec] = []
            if words:
                produced = segments_from_word_alignments(
                    word_alignments=words,
                    narration_start_seconds=start_seconds,
                    narration_text=text,
                    narration_id=str(narration.id),
                    fps_num=document.fps_num,
                    fps_den=document.fps_den,
                    max_chars=min(self.settings.video_subtitle_max_line_chars, 34),
                    max_words=5,
                    max_seconds=3.5,
                )
                if produced:
                    sources["word_alignment"] += len(produced)
            if not produced:
                produced = segments_from_narration_span(
                    narration_id=str(narration.id),
                    narration_text=text,
                    start_seconds=start_seconds,
                    end_seconds=end_seconds,
                    fps_num=document.fps_num,
                    fps_den=document.fps_den,
                    max_chars=min(self.settings.video_subtitle_max_line_chars, 34),
                    max_words=5,
                )
                if produced:
                    sources["narration_span"] += len(produced)
                    warnings.append(
                        f"Narration {str(narration.id)[:8]}: timing estimated from "
                        "placement (no word alignment available)."
                    )
            segments.extend(produced)

        segments.sort(key=lambda s: (s.start_frame, s.order_index))
        for index, segment in enumerate(segments):
            segment.order_index = index
        document.subtitles = segments
        new_version = await self._persist_document(
            project,
            document,
            note=f"Generated {len(segments)} subtitle segment(s)",
            actor=actor,
            status="validated",
        )
        await self._record_revision(
            project,
            kind="subtitles_generate",
            summary=f"Generated {len(segments)} subtitle segment(s) from narration alignment",
            actor=actor,
            before_version_id=version.id,
            after_version_id=new_version.id,
            details={"sources": sources, "warnings": warnings[:10]},
        )
        project.active_timeline_version_id = new_version.id
        await self.db.commit()
        validation = validate_segments(
            segments,
            fps_num=document.fps_num,
            fps_den=document.fps_den,
            settings=self.settings,
        )
        return {
            "segments": [s.to_dict() for s in segments],
            "sources": sources,
            "warnings": warnings[:20],
            "validation": validation.to_dict(),
            "version": _version_dict(new_version),
        }

    async def update_subtitle_segment(
        self,
        project_id: uuid.UUID,
        segment_id: str,
        payload: dict[str, Any],
        *,
        actor: str = "user",
    ) -> dict[str, Any]:
        project = await self.get_project(project_id, for_update=True)
        version, document = await self._current_document(project)
        target = next((s for s in document.subtitles if s.id == segment_id), None)
        if target is None:
            raise VideoWorkflowError("Subtitle segment not found.", status_code=404)
        allowed = {"text", "start_frame", "end_frame", "speaker", "metadata"}
        for key, value in (payload.get("segment") or payload).items():
            if key not in allowed:
                raise VideoWorkflowError(f"Field '{key}' cannot be updated.")
            setattr(target, key, value)
        if target.end_frame <= target.start_frame:
            raise VideoWorkflowError("end_frame must be greater than start_frame.")
        new_version = await self._persist_document(
            project,
            document,
            note=f"Edited subtitle {segment_id}",
            actor=actor,
            status="validated",
        )
        await self._record_revision(
            project,
            kind="subtitle_edit",
            summary=f"Edited subtitle segment {segment_id}",
            actor=actor,
            before_version_id=version.id,
            after_version_id=new_version.id,
            details={"segment_id": segment_id},
        )
        project.active_timeline_version_id = new_version.id
        await self.db.commit()
        return {"segment": target.to_dict(), "version": _version_dict(new_version)}

    async def export_subtitles(self, project_id: uuid.UUID) -> dict[str, Any]:
        project = await self.get_project(project_id)
        _, document = await self._current_document(project)
        srt = build_srt(document.subtitles, fps_num=document.fps_num, fps_den=document.fps_den)
        vtt = build_vtt(document.subtitles, fps_num=document.fps_num, fps_den=document.fps_den)
        # persist export files as assets (object keys only in responses)
        srt_bytes = srt.encode("utf-8")
        vtt_bytes = vtt.encode("utf-8")
        srt_key = video_object_key(str(project.id), "subtitles", "subtitles.srt")
        vtt_key = video_object_key(str(project.id), "subtitles", "subtitles.vtt")
        await self.storage.put(srt_key, srt_bytes, "application/x-subrip")
        await self.storage.put(vtt_key, vtt_bytes, "text/vtt")
        return {
            "srt": srt,
            "vtt": vtt,
            "segment_count": len(document.subtitles),
            "assets": [
                {"format": "srt", "storage_key": srt_key, "size_bytes": len(srt_bytes)},
                {"format": "vtt", "storage_key": vtt_key, "size_bytes": len(vtt_bytes)},
            ],
        }

    # ---------------------------------------------------------------- renders
    def _resolve_profile(self, row: VideoRenderProfile | None, scope: str) -> RenderProfileSpec:
        if row is not None:
            return RenderProfileSpec.from_row(row)
        settings = self.settings
        if scope == "proxy":
            return RenderProfileSpec(
                key="proxy_preview",
                name="Proxy preview",
                scope="proxy",
                width=settings.video_proxy_width,
                height=settings.video_proxy_height,
                fps_num=settings.video_default_fps_num,
                fps_den=settings.video_default_fps_den,
                crf=28,
                preset="veryfast",
                pixel_format="yuv420p",
            )
        return RenderProfileSpec(
            key="review_1080p",
            name="Review 1080p",
            scope=scope,
            width=settings.video_default_width,
            height=settings.video_default_height,
            fps_num=settings.video_default_fps_num,
            fps_den=settings.video_default_fps_den,
            crf=settings.video_default_crf,
            preset=settings.video_render_preset,
            pixel_format="yuv420p",
        )

    async def _resolve_profile_row(self, profile_key: str | None) -> VideoRenderProfile | None:
        if not profile_key:
            return None
        row = await self.db.scalar(
            select(VideoRenderProfile).where(VideoRenderProfile.key == str(profile_key))
        )
        if row is None:
            raise VideoWorkflowError(f"Render profile '{profile_key}' not found.", status_code=404)
        return row

    async def list_profiles(self) -> list[dict[str, Any]]:
        rows = await self.db.scalars(
            select(VideoRenderProfile).order_by(VideoRenderProfile.scope, VideoRenderProfile.key)
        )
        return [
            {
                "key": row.key,
                "name": row.name,
                "scope": row.scope,
                "width": row.width,
                "height": row.height,
                "fps_num": row.fps_num,
                "fps_den": row.fps_den,
                "video_codec": row.video_codec,
                "audio_codec": row.audio_codec,
                "container": row.container,
                "crf": row.crf,
                "preset": row.preset,
                "burn_subtitles": bool((row.profile_settings or {}).get("burn_subtitles")),
                "is_default": bool(row.is_default),
            }
            for row in rows
        ]

    async def enqueue_render(
        self,
        project_id: uuid.UUID,
        payload: dict[str, Any],
        *,
        idempotency_key: str | None = None,
        actor: str = "user",
    ) -> dict[str, Any]:
        project = await self.get_project(project_id, for_update=True)
        scope = str(payload.get("scope") or "final")
        if scope not in {"proxy", "preview", "scene", "chapter", "review", "final"}:
            raise VideoWorkflowError(f"Unknown render scope '{scope}'.")
        profile_key = payload.get("profile_key")
        profile_row = await self._resolve_profile_row(profile_key)
        if profile_row is None and scope == "final":
            profile_row = await self.db.scalar(
                select(VideoRenderProfile).where(
                    VideoRenderProfile.scope == "final", VideoRenderProfile.is_default.is_(True)
                )
            )
        profile = self._resolve_profile(profile_row, scope)

        # idempotency: same project+scope+profile+version already active
        version_id = payload.get("timeline_version_id")
        if version_id:
            version = await self.db.get(VideoTimelineVersion, uuid.UUID(str(version_id)))
            if version is None:
                raise VideoWorkflowError("Timeline version not found.", status_code=404)
        else:
            version, _, _ = await self._load_current_timeline(project)
            if version is None:
                raise VideoWorkflowError("No timeline to render.", status_code=409)
        if version.status != "validated" and scope in {"review", "final"}:
            raise VideoWorkflowError(
                "Timeline version has critical findings and cannot be rendered for "
                "review/final delivery.",
                status_code=409,
                code="timeline_not_renderable",
            )

        if scope in {"review", "final"}:
            existing = await self.db.scalar(
                select(VideoRenderJob).where(
                    VideoRenderJob.video_project_id == project.id,
                    VideoRenderJob.status.in_(RENDERABLE_STATUSES),
                    VideoRenderJob.job_type == scope,
                )
            )
            if existing is not None:
                if idempotency_key and existing.idempotency_key == idempotency_key:
                    return {"job": _job_dict(existing), "deduplicated": True}
                if idempotency_key is None:
                    return {"job": _job_dict(existing), "deduplicated": True}
                raise VideoWorkflowError(
                    "Another final/review render is already active.",
                    status_code=409,
                    code="active_render_exists",
                )

        frame_range = payload.get("frame_range")
        frame_start = frame_end = None
        if frame_range:
            if not isinstance(frame_range, (list, tuple)) or len(frame_range) != 2:
                raise VideoWorkflowError("frame_range must be [start_frame, end_frame].")
            frame_start, frame_end = int(frame_range[0]), int(frame_range[1])
            if frame_end <= frame_start:
                raise VideoWorkflowError("frame_range must be non-empty.")

        readiness = await self.readiness(project.id)
        if readiness["status"] == "blocked" and scope in {"review", "final"}:
            gaps = ", ".join(readiness["critical_gaps"])
            raise VideoWorkflowError(
                f"Project readiness is blocked: {gaps}",
                status_code=409,
                code="readiness_blocked",
            )

        job = VideoRenderJob(
            id=uuid.uuid4(),
            video_project_id=project.id,
            timeline_version_id=version.id,
            render_profile_id=profile_row.id if profile_row else None,
            job_type=scope,
            status="queued",
            progress=0.0,
            config={
                "scope": scope,
                "requested_by": actor,
                "frame_start": frame_start,
                "frame_end": frame_end,
                "burn_subtitles": bool(payload.get("burn_subtitles", profile.burn_subtitles)),
                "title": str(payload.get("title") or project.title),
                "profile_key": profile.key,
            },
            idempotency_key=idempotency_key,
            requested_by=actor,
            created_at=utcnow(),
        )
        self.db.add(job)
        await self.db.flush()
        if scope in {"final", "review"}:
            project.status = "rendering"
        await self.db.commit()
        await self.db.refresh(job)
        return {"job": _job_dict(job), "deduplicated": False}

    async def list_renders(
        self, project_id: uuid.UUID, *, limit: int = 30, offset: int = 0
    ) -> dict[str, Any]:
        await self.get_project(project_id)
        total = int(
            await self.db.scalar(
                select(func.count())
                .select_from(VideoRenderJob)
                .where(VideoRenderJob.video_project_id == project_id)
            )
            or 0
        )
        jobs = list(
            await self.db.scalars(
                select(VideoRenderJob)
                .where(VideoRenderJob.video_project_id == project_id)
                .order_by(VideoRenderJob.created_at.desc())
                .limit(limit)
                .offset(offset)
            )
        )
        outputs: dict[str, list[dict[str, Any]]] = {}
        if jobs:
            rows = await self.db.scalars(
                select(VideoRenderOutput).where(
                    VideoRenderOutput.render_job_id.in_([job.id for job in jobs])
                )
            )
            for row in rows:
                outputs.setdefault(str(row.render_job_id), []).append(_output_dict(row))
        return {
            "items": [{**_job_dict(job), "outputs": outputs.get(str(job.id), [])} for job in jobs],
            "total": total,
        }

    async def _get_job(self, project_id: uuid.UUID, job_id: uuid.UUID) -> VideoRenderJob:
        job = await self.db.scalar(
            select(VideoRenderJob).where(
                VideoRenderJob.id == job_id,
                VideoRenderJob.video_project_id == project_id,
            )
        )
        if job is None:
            raise VideoWorkflowError("Render job not found.", status_code=404)
        return job

    async def get_render(self, project_id: uuid.UUID, job_id: uuid.UUID) -> dict[str, Any]:
        await self.get_project(project_id)
        job = await self._get_job(project_id, job_id)
        outputs = list(
            await self.db.scalars(
                select(VideoRenderOutput).where(VideoRenderOutput.render_job_id == job.id)
            )
        )
        return {
            "job": _job_dict(job),
            "outputs": [_output_dict(row) for row in outputs],
        }

    async def cancel_render(self, project_id: uuid.UUID, job_id: uuid.UUID) -> dict[str, Any]:
        project = await self.get_project(project_id, for_update=True)
        job = await self._get_job(project_id, job_id)
        if job.status in {"completed", "failed", "cancelled"}:
            raise VideoWorkflowError(
                f"Job is already {job.status}.", status_code=409, code="job_finished"
            )
        job.cancel_requested = True
        job.status = "cancelling" if job.status == "running" else "cancel_requested"
        job.error_code = None
        await self.db.commit()
        if project.status == "rendering" and job.job_type in {"final", "review"}:
            project.status = "draft"
            await self.db.commit()
        return {"job": _job_dict(job)}

    async def retry_render(
        self, project_id: uuid.UUID, job_id: uuid.UUID, *, actor: str = "user"
    ) -> dict[str, Any]:
        await self.get_project(project_id, for_update=True)
        job = await self._get_job(project_id, job_id)
        if job.status in RENDERABLE_STATUSES:
            raise VideoWorkflowError(
                "Job is still active; cancel it first.", status_code=409, code="job_active"
            )
        if job.status == "completed":
            raise VideoWorkflowError(
                "Job already completed; enqueue a new render instead.",
                status_code=409,
                code="job_completed",
            )
        if job.attempts >= job.max_attempts:
            raise VideoWorkflowError(
                "Retry limit reached for this render.", status_code=409, code="retry_limit"
            )
        payload = dict(job.config or {})
        payload["requested_by"] = actor
        payload["retry_of_job_id"] = str(job.id)
        result = await self.enqueue_render(
            project_id,
            {
                "scope": job.job_type,
                "profile_key": payload.get("profile_key"),
                "timeline_version_id": str(job.timeline_version_id)
                if job.timeline_version_id
                else None,
                "frame_range": [payload["frame_start"], payload["frame_end"]]
                if payload.get("frame_start") is not None and payload.get("frame_end") is not None
                else None,
                "burn_subtitles": payload.get("burn_subtitles"),
                "title": payload.get("title"),
            },
            actor=actor,
        )
        # mark original as superseded to keep history honest
        job.status = "superseded"
        await self.db.commit()
        result["superseded_job_id"] = str(job.id)
        return result

    # --------------------------------------------------------------- quality
    async def get_quality(self, project_id: uuid.UUID) -> dict[str, Any]:
        await self.get_project(project_id)
        reports = list(
            await self.db.scalars(
                select(VideoQaReport)
                .where(VideoQaReport.video_project_id == project_id)
                .order_by(VideoQaReport.created_at.desc())
                .limit(10)
            )
        )
        findings = list(
            await self.db.scalars(
                select(VideoQcFinding)
                .where(VideoQcFinding.video_project_id == project_id)
                .order_by(VideoQcFinding.created_at.desc())
                .limit(100)
            )
        )
        return {
            "reports": [_qa_report_dict(row) for row in reports],
            "findings": [_finding_dict(row) for row in findings],
            "latest": _qa_report_dict(reports[0]) if reports else None,
        }

    async def create_finding(
        self, project_id: uuid.UUID, payload: dict[str, Any], *, actor: str = "user"
    ) -> dict[str, Any]:
        project = await self.get_project(project_id)
        severity = str(payload.get("severity") or "warning")
        if severity not in {"critical", "warning", "info"}:
            raise VideoWorkflowError("severity must be critical, warning or info.")
        finding = VideoQcFinding(
            id=uuid.uuid4(),
            video_project_id=project.id,
            qa_report_id=uuid.UUID(str(payload["qa_report_id"]))
            if payload.get("qa_report_id")
            else None,
            severity=severity,
            category=str(payload.get("category") or "editorial"),
            code=str(payload.get("code") or "manual_note"),
            message=str(payload.get("message") or "").strip(),
            start_frame=int(payload["start_frame"])
            if payload.get("start_frame") is not None
            else None,
            end_frame=int(payload["end_frame"]) if payload.get("end_frame") is not None else None,
            evidence=_json(payload.get("evidence") or {}),
            finding_type=str(payload.get("finding_type") or "manual"),
            raised_by=actor,
            status="open",
            created_at=utcnow(),
        )
        if not finding.message:
            raise VideoWorkflowError("message is required.")
        self.db.add(finding)
        await self.db.commit()
        await self.db.refresh(finding)
        return {"finding": _finding_dict(finding)}

    async def update_finding(
        self, project_id: uuid.UUID, finding_id: uuid.UUID, payload: dict[str, Any]
    ) -> dict[str, Any]:
        await self.get_project(project_id)
        finding = await self.db.scalar(
            select(VideoQcFinding).where(
                VideoQcFinding.id == finding_id,
                VideoQcFinding.video_project_id == project_id,
            )
        )
        if finding is None:
            raise VideoWorkflowError("Finding not found.", status_code=404)
        status_ = payload.get("status")
        if status_ is not None:
            if status_ not in {"open", "acknowledged", "resolved"}:
                raise VideoWorkflowError("Invalid finding status.")
            finding.status = str(status_)
        resolution_note = payload.get("resolution_note")
        if resolution_note:
            finding.evidence = {**(finding.evidence or {}), "resolution_note": str(resolution_note)}
        await self.db.commit()
        return {"finding": _finding_dict(finding)}

    # ----------------------------------------------------------- deliverables
    async def list_packages(self, project_id: uuid.UUID) -> dict[str, Any]:
        await self.get_project(project_id)
        rows = list(
            await self.db.scalars(
                select(VideoDeliveryPackage)
                .where(VideoDeliveryPackage.video_project_id == project_id)
                .order_by(VideoDeliveryPackage.created_at.desc())
            )
        )
        return {"items": [_package_dict(row) for row in rows], "total": len(rows)}

    async def create_package(
        self,
        project_id: uuid.UUID,
        *,
        render_job_id: uuid.UUID | None = None,
        actor: str = "user",
        require_completed: bool = True,
    ) -> dict[str, Any]:
        project = await self.get_project(project_id, for_update=True)
        job: VideoRenderJob | None
        if render_job_id:
            job = await self._get_project_job(project_id, render_job_id)
        else:
            job = await self.db.scalar(
                select(VideoRenderJob)
                .where(
                    VideoRenderJob.video_project_id == project.id,
                    VideoRenderJob.job_type == "final",
                    VideoRenderJob.status == "completed",
                )
                .order_by(VideoRenderJob.created_at.desc())
                .limit(1)
            )
        if job is None or (require_completed and str(job.status) != "completed"):
            raise VideoWorkflowError(
                "A completed final render is required to build the delivery package.",
                status_code=409,
                code="no_completed_render",
            )
        output = await self.db.scalar(
            select(VideoRenderOutput).where(
                VideoRenderOutput.render_job_id == job.id,
                VideoRenderOutput.output_kind == "master",
            )
        )
        if output is None:
            raise VideoWorkflowError("Render has no master output.", status_code=409)

        version, document, _ = await self._load_current_timeline(project)
        if version is None or document is None:
            raise VideoWorkflowError("No timeline exists to package.", status_code=409)
        qa_report = await self.db.scalar(
            select(VideoQaReport)
            .where(
                VideoQaReport.video_project_id == project.id,
                VideoQaReport.render_job_id == job.id,
            )
            .order_by(VideoQaReport.created_at.desc())
            .limit(1)
        )
        files: list[dict[str, Any]] = []
        srt = build_srt(document.subtitles, fps_num=document.fps_num, fps_den=document.fps_den)
        vtt = build_vtt(document.subtitles, fps_num=document.fps_num, fps_den=document.fps_den)
        chapters_text = self.processor.youtube_chapters_text(document.chapters, fps=document.fps)
        manifest = {
            "package_version": 1,
            "project": {"id": str(project.id), "title": project.title},
            "render_job_id": str(job.id),
            "timeline_version_id": str(version.id) if version else None,
            "created_at": utcnow().isoformat(),
            "files": [],
            "deliverables": {},
        }
        payload_files: dict[str, bytes] = {
            "subtitles.srt": srt.encode("utf-8"),
            "subtitles.vtt": vtt.encode("utf-8"),
            "chapters.txt": chapters_text.encode("utf-8"),
            "timeline.json": json.dumps(_json(document.to_dict()), indent=2, default=str).encode(
                "utf-8"
            ),
            "metadata.json": json.dumps(
                {
                    "title": project.title,
                    "duration_frames": document.duration_frames,
                    "fps": f"{document.fps_num}/{document.fps_den}",
                    "resolution": f"{document.width}x{document.height}",
                },
                indent=2,
            ).encode("utf-8"),
        }
        if qa_report is not None:
            payload_files["qc_report.json"] = json.dumps(
                _qa_report_dict(qa_report), indent=2, default=str
            ).encode("utf-8")

        package_key_prefix = video_object_key(str(project.id), "packages", str(job.id))
        for filename, data in payload_files.items():
            key = f"{package_key_prefix}/{safe_filename(filename)}"
            await self.storage.put(key, data, _content_type_for(filename))
            entry = {
                "filename": filename,
                "storage_key": key,
                "size_bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
            files.append(entry)
            manifest["files"].append(entry)

        manifest_bytes = json.dumps(manifest, indent=2, default=str).encode("utf-8")
        manifest_key = f"{package_key_prefix}/manifest.json"
        await self.storage.put(manifest_key, manifest_bytes, "application/json")

        asset_keys = {
            "manifest": manifest_key,
            "master": output.storage_key,
            "srt": next(f["storage_key"] for f in files if f["filename"] == "subtitles.srt"),
            "vtt": next(f["storage_key"] for f in files if f["filename"] == "subtitles.vtt"),
        }
        package = VideoDeliveryPackage(
            id=uuid.uuid4(),
            video_project_id=project.id,
            render_job_id=job.id,
            package_name=f"{str(job.job_type)} delivery",
            status="ready",
            manifest={
                **manifest,
                "manifest_storage_key": manifest_key,
                "asset_storage_keys": asset_keys,
                "created_by": actor,
            },
            created_at=utcnow(),
        )
        self.db.add(package)
        await self.db.commit()
        await self.db.refresh(package)
        return {"package": _package_dict(package)}

    async def read_render_output(
        self, project_id: uuid.UUID, job_id: uuid.UUID, output_id: uuid.UUID
    ) -> tuple[bytes, str, str]:
        """Read one stored render output (bytes, content_type, filename)."""
        await self.get_project(project_id)
        job = await self._get_job(project_id, job_id)
        output = await self.db.scalar(
            select(VideoRenderOutput).where(
                VideoRenderOutput.id == output_id,
                VideoRenderOutput.render_job_id == job.id,
            )
        )
        if output is None:
            raise VideoWorkflowError("Render output not found.", status_code=404)
        data = await self.storage.read(output.storage_key)
        filename = safe_filename(Path(output.storage_key).name or "output.mp4")
        return data, output.content_type or "application/octet-stream", filename

    async def _get_project_job(self, project_id: uuid.UUID, job_id: uuid.UUID) -> VideoRenderJob:
        return await self._get_job(project_id, job_id)

    async def read_package_file(
        self, project_id: uuid.UUID, package_id: uuid.UUID, filename: str
    ) -> tuple[bytes, str, str]:
        await self.get_project(project_id)
        package = await self.db.scalar(
            select(VideoDeliveryPackage).where(
                VideoDeliveryPackage.id == package_id,
                VideoDeliveryPackage.video_project_id == project_id,
            )
        )
        if package is None:
            raise VideoWorkflowError("Package not found.", status_code=404)
        safe = safe_filename(filename)
        manifest = dict(package.manifest or {})
        keys = dict(manifest.get("asset_storage_keys") or {})
        known = {f.get("filename"): f.get("storage_key") for f in manifest.get("files", [])}
        key = keys.get(safe) or known.get(safe)
        if safe == "manifest.json":
            key = keys.get("manifest")
        if not key:
            raise VideoWorkflowError("File not found in package.", status_code=404)
        data = await self.storage.read(key)
        return data, _content_type_for(safe), safe

    # --------------------------------------------------------------- approvals
    async def list_approvals(self, project_id: uuid.UUID) -> dict[str, Any]:
        await self.get_project(project_id)
        rows = list(
            await self.db.scalars(
                select(VideoApproval)
                .where(VideoApproval.video_project_id == project_id)
                .order_by(VideoApproval.created_at.desc())
            )
        )
        return {"items": [_approval_dict(row) for row in rows], "total": len(rows)}

    async def create_approval(
        self, project_id: uuid.UUID, payload: dict[str, Any], *, actor: str = "user"
    ) -> dict[str, Any]:
        """Record an explicit human approval decision (never automated)."""
        project = await self.get_project(project_id, for_update=True)
        decision = str(payload.get("decision") or "")
        if decision not in {"approved", "changes_requested"}:
            raise VideoWorkflowError(
                "decision must be 'approved' or 'changes_requested'.",
                code="invalid_decision",
            )
        note = str(payload.get("note") or "").strip()
        if decision == "approved" and not note:
            raise VideoWorkflowError(
                "An approval note is required: automated checks never approve by themselves.",
                code="approval_note_required",
            )
        # approvals attach to the latest completed final render when present
        job = await self.db.scalar(
            select(VideoRenderJob)
            .where(
                VideoRenderJob.video_project_id == project.id,
                VideoRenderJob.job_type == "final",
                VideoRenderJob.status == "completed",
            )
            .order_by(VideoRenderJob.created_at.desc())
            .limit(1)
        )
        qa_report = None
        if job is not None:
            qa_report = await self.db.scalar(
                select(VideoQaReport)
                .where(
                    VideoQaReport.video_project_id == project.id,
                    VideoQaReport.render_job_id == job.id,
                )
                .order_by(VideoQaReport.created_at.desc())
                .limit(1)
            )
        if decision == "approved":
            if job is None:
                raise VideoWorkflowError(
                    "No completed final render exists to approve.",
                    status_code=409,
                    code="no_final_render",
                )
            advisories: list[str] = []
            # QA and packaging findings are advisory: the reviewer sees why and decides.
            if qa_report is None or str(qa_report.status) not in {"passed", "needs_attention"}:
                advisories.append(
                    "final QA " + (str(qa_report.status) if qa_report is not None else "not run")
                )
            package = await self.db.scalar(
                select(VideoDeliveryPackage).where(
                    VideoDeliveryPackage.video_project_id == project.id,
                    VideoDeliveryPackage.render_job_id == job.id,
                )
            )
            if package is None:
                advisories.append("delivery package not built")
            if advisories:
                note = (
                    (note or "").strip()
                    + "\n[Approved with advisories: "
                    + "; ".join(advisories)
                    + "]"
                ).strip()
        approval = VideoApproval(
            id=uuid.uuid4(),
            video_project_id=project.id,
            timeline_version_id=None,
            render_job_id=job.id if job else None,
            action=decision,
            reviewer_id=actor,
            note=note,
            checks={
                "qa_report_id": str(qa_report.id) if qa_report else None,
                "explicit_human_decision": True,
                "automated_checks_never_approve": True,
            },
            created_at=utcnow(),
        )
        self.db.add(approval)
        project.status = "approved" if decision == "approved" else "changes_requested"
        shorts_project_id: str | None = None
        if decision == "approved":
            # An approved film goes straight to Shorts, ready to be cut into clips.
            from app.models import ShortFormProject

            existing = await self.db.scalar(
                select(ShortFormProject).where(ShortFormProject.video_project_id == project.id)
            )
            if existing is None:
                existing = ShortFormProject(
                    id=uuid.uuid4(),
                    video_project_id=project.id,
                    title=f"Shorts — {project.title}"[:300],
                    status="discovering",
                    config={
                        "target_platforms": ["youtube_shorts", "tiktok", "instagram_reels"],
                        "duration_band_seconds": [15.0, 60.0],
                        "scoring_weights": self.settings.shorts_opportunity_weights,
                        "candidate_count": int(self.settings.shorts_max_candidates),
                        "caption_style": "auto",
                        "created_from": "final_approval",
                    },
                    created_by=actor,
                )
                self.db.add(existing)
            shorts_project_id = str(existing.id)
        await self.db.commit()
        await self.db.refresh(approval)
        return {
            "approval": _approval_dict(approval),
            "project_status": project.status,
            "shorts_project_id": shorts_project_id,
        }

    # ------------------------------------------------- thumbnails and captions
    async def build_presentation(self, project_id: uuid.UUID) -> dict[str, Any]:
        """Draw thumbnail options and write upload captions for the finished film."""
        from app.models import NarrationBlock
        from app.video.presentation import build_kit

        project = await self.get_project(project_id, for_update=True)
        job = await self.db.scalar(
            select(VideoRenderJob)
            .where(
                VideoRenderJob.video_project_id == project.id,
                VideoRenderJob.job_type == "final",
                VideoRenderJob.status == "completed",
            )
            .order_by(VideoRenderJob.created_at.desc())
            .limit(1)
        )
        if job is None:
            raise VideoWorkflowError(
                "Render the final video first; thumbnails are cut from it.",
                status_code=409,
                code="no_final_render",
            )
        output = await self.db.scalar(
            select(VideoRenderOutput)
            .where(
                VideoRenderOutput.render_job_id == job.id,
                VideoRenderOutput.content_type.like("video/%"),
            )
            .limit(1)
        )
        rows = (
            await self.db.execute(
                select(NarrationBlock, ScriptChapter)
                .join(ScriptChapter, ScriptChapter.id == NarrationBlock.chapter_id)
                .where(ScriptChapter.version_id == project.script_version_id)
                .order_by(ScriptChapter.order_index, NarrationBlock.order_index)
            )
        ).all()
        script = " ".join(str(block.text) for block, _ in rows)
        # Chapter marks: each chapter starts where its share of the words begins.
        length = float((output.duration_seconds if output else 0) or 0)
        total_words = max(len(script.split()), 1)
        chapters: list[dict[str, Any]] = []
        spoken = 0
        for block, chapter in rows:
            if not chapters or chapters[-1]["id"] != str(chapter.id):
                chapters.append(
                    {
                        "id": str(chapter.id),
                        "title": str(chapter.title),
                        "start_seconds": round(length * spoken / total_words, 1),
                    }
                )
            spoken += len(str(block.text).split())
        # Scene films and pictures carry no burned captions, so thumbnails are built on
        # them first; the finished film is the fallback.
        clean_sources: list[str] = []
        if project.visual_project_id is not None:
            rows = await self.db.scalars(
                select(VisualAsset)
                .where(
                    VisualAsset.visual_project_id == project.visual_project_id,
                    VisualAsset.storage_key.is_not(None),
                    VisualAsset.asset_type.in_(("video", "image")),
                )
                .order_by(VisualAsset.created_at)
                .limit(24)
            )
            root = Path(str(self.settings.visual_storage_root))
            clean_sources = [
                str(root / str(row.storage_key))
                for row in rows
                if (root / str(row.storage_key)).is_file()
            ]
        work_dir = local_work_dir(self.settings, f"presentation-{project.id}")
        video_path: Path | None = None
        try:
            if output is not None:
                video_path = work_dir / "final.mp4"
                data = await self.storage.read(output.storage_key)
                await asyncio.to_thread(video_path.write_bytes, data)
            kit = await asyncio.to_thread(
                build_kit,
                video_path=video_path,
                duration=length,
                title=str(project.title),
                script=script,
                chapters=chapters,
                sources=clean_sources,
            )
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)
        thumbnails = []
        for item in kit["thumbnails"]:
            key = f"{project.id}/presentation/{item['name']}"
            await self.storage.put(key, item["data"], "image/png")
            thumbnails.append({k: v for k, v in item.items() if k != "data"} | {"storage_key": key})
        metadata = dict(project.project_metadata or {})
        earlier = dict(metadata.get("presentation") or {})
        presentation = {
            "render_job_id": str(job.id),
            "created_at": utcnow().isoformat(),
            "thumbnails": thumbnails,
            "captions": kit["captions"],
            "chosen": dict(earlier.get("chosen") or {}),
        }
        project.project_metadata = {
            **dict(project.project_metadata or {}),
            "presentation": presentation,
        }
        await self.db.commit()
        return presentation

    async def get_presentation(self, project_id: uuid.UUID) -> dict[str, Any]:
        project = await self.get_project(project_id)
        return dict((project.project_metadata or {}).get("presentation") or {})

    async def choose_presentation(
        self, project_id: uuid.UUID, choice: dict[str, Any]
    ) -> dict[str, Any]:
        """Remember which thumbnail, title and caption the user picked."""
        project = await self.get_project(project_id, for_update=True)
        presentation = dict((project.project_metadata or {}).get("presentation") or {})
        if not presentation:
            raise VideoWorkflowError("No thumbnails have been made yet.", status_code=404)
        allowed = {"long_thumbnail", "short_thumbnail", "title", "short_caption"}
        chosen = dict(presentation.get("chosen") or {})
        chosen.update({k: str(v)[:300] for k, v in choice.items() if k in allowed and v})
        presentation["chosen"] = chosen
        project.project_metadata = {
            **dict(project.project_metadata or {}),
            "presentation": presentation,
        }
        await self.db.commit()
        return presentation

    async def read_presentation_file(self, project_id: uuid.UUID, name: str) -> bytes:
        presentation = await self.get_presentation(project_id)
        for item in presentation.get("thumbnails") or []:
            if item.get("name") == name:
                return await self.storage.read(str(item["storage_key"]))
        raise VideoWorkflowError("Thumbnail not found.", status_code=404)

    # ------------------------------------------------------------ agent context
    async def _load_agent_context(self, project_id: uuid.UUID) -> AgentContext:
        project = await self.get_project(project_id)
        script_project = await self.db.get(ScriptProject, project.script_project_id)
        version = await self._active_script_version(script_project) if script_project else None
        scenes: list[ScriptScene] = []
        if version is not None:
            scenes = list(
                await self.db.scalars(
                    select(ScriptScene)
                    .join(ScriptChapter, ScriptChapter.id == ScriptScene.chapter_id)
                    .where(ScriptScene.version_id == version.id)
                    .order_by(ScriptChapter.order_index, ScriptScene.order_index)
                )
            )
        visual_project = (
            await self.db.get(VisualProject, project.visual_project_id)
            if project.visual_project_id
            else None
        )
        scene_images: dict[str, VisualAsset] = {}
        if visual_project is not None:
            rows = await self.db.scalars(
                select(VisualAsset).where(
                    VisualAsset.visual_project_id == visual_project.id,
                    VisualAsset.storage_key.is_not(None),
                )
            )
            for vis_asset in rows:
                if vis_asset.script_scene_id:
                    scene_images[str(vis_asset.script_scene_id)] = vis_asset

        audio_project = (
            await self.db.get(AudioProject, project.audio_project_id)
            if project.audio_project_id
            else None
        )
        narrations: list[AudioNarration] = []
        audio_timeline: list[AudioTimelineEntry] = []
        audio_cues: list[AudioCue] = []
        audio_assets: dict[str, AudioAsset] = {}
        if audio_project is not None:
            narrations = list(
                await self.db.scalars(
                    select(AudioNarration)
                    .where(AudioNarration.audio_project_id == audio_project.id)
                    .order_by(AudioNarration.sequence_order)
                )
            )
            audio_timeline = list(
                await self.db.scalars(
                    select(AudioTimelineEntry).where(
                        AudioTimelineEntry.audio_project_id == audio_project.id,
                        AudioTimelineEntry.status == "active",
                    )
                )
            )
            audio_cues = list(
                await self.db.scalars(
                    select(AudioCue).where(AudioCue.audio_project_id == audio_project.id)
                )
            )
            asset_rows = await self.db.scalars(
                select(AudioAsset).where(AudioAsset.audio_project_id == audio_project.id)
            )
            audio_assets = {str(row.id): row for row in asset_rows}

        timeline_version, document, _ = await self._load_current_timeline(project)
        plan = compile_timeline(document) if document is not None else None
        latest_render = await self.db.scalar(
            select(VideoRenderJob)
            .where(VideoRenderJob.video_project_id == project.id)
            .order_by(VideoRenderJob.created_at.desc())
            .limit(1)
        )
        latest_output = None
        latest_qa = None
        if latest_render is not None:
            latest_output = await self.db.scalar(
                select(VideoRenderOutput)
                .where(VideoRenderOutput.render_job_id == latest_render.id)
                .order_by(VideoRenderOutput.created_at.desc())
                .limit(1)
            )
            latest_qa = await self.db.scalar(
                select(VideoQaReport)
                .where(VideoQaReport.render_job_id == latest_render.id)
                .order_by(VideoQaReport.created_at.desc())
                .limit(1)
            )
        target = (project.project_metadata or {}).get("target_duration_seconds")
        if not target and version is not None and version.intended_runtime_minutes:
            target = float(version.intended_runtime_minutes) * 60.0
        return AgentContext(
            project=project,
            settings=self.settings,
            processor=self.processor,
            script_version=version,
            scenes=scenes,
            scene_images=scene_images,
            visual_project=visual_project,
            audio_project=audio_project,
            narrations=narrations,
            audio_timeline=audio_timeline,
            audio_assets=audio_assets,
            audio_cues=audio_cues,
            timeline=document,
            plan=plan,
            latest_render=latest_render,
            latest_output=latest_output,
            latest_qa=latest_qa,
            target_duration_seconds=float(target) if target else None,
        )

    async def _persist_agent_findings(
        self, project: VideoProject, findings: list[Any], agent_data: dict[str, Any]
    ) -> None:
        project.assembly_plan = {
            **(project.assembly_plan or {}),
            "findings": [f.to_dict() for f in findings],
            "agents": agent_data,
            "analysed_at": utcnow().isoformat(),
        }
        # persist open warning/critical agent findings as rows (deduplicated)
        existing = list(
            await self.db.scalars(
                select(VideoQcFinding).where(
                    VideoQcFinding.video_project_id == project.id,
                    VideoQcFinding.finding_type == "agent",
                    VideoQcFinding.status == "open",
                )
            )
        )
        seen = {(row.code, row.message) for row in existing}
        for finding in findings:
            if finding.severity == "info":
                continue
            if (finding.code, finding.message) in seen:
                continue
            seen.add((finding.code, finding.message))
            self.db.add(
                VideoQcFinding(
                    id=uuid.uuid4(),
                    video_project_id=project.id,
                    qa_report_id=None,
                    severity=finding.severity,
                    category=finding.category,
                    code=finding.code,
                    message=finding.message,
                    start_frame=finding.start_frame,
                    end_frame=finding.end_frame,
                    evidence=_json(finding.evidence),
                    finding_type="agent",
                    raised_by="video_agent_workflow",
                    status="open",
                    created_at=utcnow(),
                )
            )

    # ------------------------------------------------------------- the workflow
    def build_workflow(self) -> VideoEditingWorkflow:
        return VideoEditingWorkflow(self)

    async def run_analysis(self, project_id: uuid.UUID) -> dict[str, Any]:
        workflow = self.build_workflow()
        state = await workflow.execute(project_id)
        project = await self.get_project(project_id)
        findings = state.get("findings") or []
        # findings already persisted inside workflow nodes
        return {
            "project_id": str(project.id),
            "status": state.get("status"),
            "blocked_reason": state.get("blocked_reason", ""),
            "agents": state.get("agent_results", {}),
            "findings": findings,
            "summary": state.get("summary", {}),
            "analysed_at": utcnow().isoformat(),
        }

    # ------------------------------------------------------------ worker steps
    async def claim_next_render_job(self, worker_id: str) -> dict[str, Any] | None:
        now = utcnow()
        candidate = await self.db.scalar(
            select(VideoRenderJob.id)
            .where(
                VideoRenderJob.status == "queued",
                VideoRenderJob.cancel_requested.is_(False),
                (VideoRenderJob.available_at.is_(None)) | (VideoRenderJob.available_at <= now),
                (VideoRenderJob.lease_until.is_(None)) | (VideoRenderJob.lease_until < now),
            )
            .order_by(VideoRenderJob.created_at)
            .limit(1)
        )
        if candidate is None:
            return None
        job = await self.db.get(VideoRenderJob, candidate, with_for_update=True)
        if job is None or str(job.status) != "queued":
            return None
        if job.cancel_requested:
            job.status = "cancelled"
            job.completed_at = now
            job.updated_at = now
            await self.db.commit()
            return None
        if int(job.attempts or 0) >= job.max_attempts:
            job.status = "failed"
            job.error_code = "retry_limit"
            job.error_report = {"message": "Retry limit reached before execution."}
            job.completed_at = now
            job.updated_at = now
            await self.db.commit()
            return None
        job.status = "running"
        job.attempts = int(job.attempts or 0) + 1
        job.worker_id = worker_id[:120]
        job.lease_until = utcnow() + timedelta(seconds=self.settings.video_worker_lease_seconds)
        job.started_at = job.started_at or utcnow()
        job.updated_at = utcnow()
        await self.db.commit()
        return {
            "job_id": str(job.id),
            "attempts": job.attempts,
            "max_attempts": job.max_attempts,
        }

    async def maintain_render_lease(
        self, job_id: uuid.UUID, progress: float | None = None
    ) -> dict[str, Any]:
        job = await self.db.get(VideoRenderJob, job_id, with_for_update=True)
        if job is None:
            return {"cancel": True, "missing": True}
        job.lease_until = utcnow() + timedelta(seconds=self.settings.video_worker_lease_seconds)
        if progress is not None:
            job.progress = max(0.0, min(1.0, float(progress)))
        job.updated_at = utcnow()
        await self.db.commit()
        return {"cancel": bool(job.cancel_requested), "progress": job.progress}

    async def recover_stale_render_jobs(self) -> int:
        stale_before = utcnow() - timedelta(seconds=self.settings.video_worker_lease_seconds)
        rows = list(
            await self.db.scalars(
                select(VideoRenderJob).where(
                    VideoRenderJob.status == "running",
                    (VideoRenderJob.lease_until.is_(None))
                    | (VideoRenderJob.lease_until < stale_before),
                )
            )
        )
        for job in rows:
            if int(job.attempts or 0) >= job.max_attempts:
                job.status = "failed"
                job.error_code = "lease_expired"
                job.error_report = {"message": "Worker lease expired and retry limit was reached."}
            else:
                job.status = "queued"
                job.worker_id = None
                job.error_code = "requeued_after_lease_loss"
            job.updated_at = utcnow()
        if rows:
            await self.db.commit()
        return len(rows)

    async def execute_render_job(
        self,
        job_id: uuid.UUID,
        *,
        cancellation_event: Any | None = None,
        progress_callback: Callable[[float], None] | None = None,
    ) -> dict[str, Any]:
        job = await self.db.get(VideoRenderJob, job_id)
        if job is None:
            raise VideoWorkflowError("Render job not found.", status_code=404)
        project = await self.get_project(job.video_project_id)
        try:
            result = await self._run_render(
                job,
                project,
                cancellation_event=cancellation_event,
                progress_callback=progress_callback,
            )
        except (VideoProcessCancelledError, VideoProcessCancelled):
            await self.db.rollback()
            await self._finish_job(
                job_id,
                status="cancelled",
                error_code="cancelled_by_operator",
                error_report={"message": "Render cancelled by operator."},
            )
            return {"status": "cancelled"}
        except (VideoProcessingError, TimelineError) as exc:
            # The reason goes in the log line itself: structured extras are not shown by
            # the platform log view, and an unexplained failure cannot be fixed.
            logger.warning("video_render_failed job=%s: %s", job_id, str(exc)[:1500])
            await self.db.rollback()
            await self._finish_job(
                job_id,
                status="failed",
                error_code="render_failed",
                error_report={"message": str(exc)[:2000]},
            )
            return {"status": "failed", "error": str(exc)}
        except Exception as exc:  # noqa: BLE001 - worker must never crash silently
            logger.exception("video_render_unexpected_failure", extra={"job_id": str(job_id)})
            await self.db.rollback()
            await self._finish_job(
                job_id,
                status="failed",
                error_code="internal_error",
                error_report={"message": f"{type(exc).__name__}: {exc}"[:1000]},
            )
            return {"status": "failed"}
        await self._finish_job(
            job_id,
            status="completed",
            progress=1.0,
            result=result,
        )
        return result

    async def _finish_job(
        self,
        job_id: uuid.UUID,
        *,
        status: str,
        error_code: str | None = None,
        error_report: dict[str, Any] | None = None,
        progress: float | None = None,
        result: dict[str, Any] | None = None,
    ) -> None:
        job = await self.db.get(VideoRenderJob, job_id, with_for_update=True)
        if job is None:
            return
        job.status = status
        job.error_code = error_code
        job.error_report = error_report or job.error_report or {}
        if progress is not None:
            job.progress = progress
        if status in {"completed", "failed", "cancelled"}:
            job.completed_at = utcnow()
        if result is not None:
            job.result = result
        job.updated_at = utcnow()
        await self.db.commit()

    async def _with_caption_style(
        self, project: VideoProject, profile: RenderProfileSpec
    ) -> RenderProfileSpec:
        """Carry the production profile's caption look into the render, if one applies."""
        if "caption_style" in profile.settings:
            return profile
        try:
            from app.reference.service import resolve_in_session

            resolved = await resolve_in_session(self.db, project.visual_project_id)
        except Exception:  # noqa: BLE001 - captions fall back to the house style
            return profile
        if not resolved:
            return profile
        from dataclasses import replace as _replace

        captions = dict(resolved.get("captions") or {})
        burn = profile.burn_subtitles or bool(captions.get("burn_in"))
        return _replace(
            profile,
            burn_subtitles=burn,
            settings={
                **profile.settings,
                "caption_style": captions,
                # What QC compares the finished render against (measurements only).
                "style_profile": {
                    "name": resolved.get("name"),
                    "version": resolved.get("version"),
                    "observed": resolved.get("observed") or {},
                },
            },
        )

    async def _run_render(
        self,
        job: VideoRenderJob,
        project: VideoProject,
        *,
        cancellation_event: Any | None,
        progress_callback: Callable[[float], None] | None,
    ) -> dict[str, Any]:
        if job.timeline_version_id:
            version = await self.db.get(VideoTimelineVersion, job.timeline_version_id)
        else:
            version, _, _ = await self._load_current_timeline(project)
        if version is None:
            raise VideoProcessingError("Render job has no timeline version.")
        document = TimelineDocument.from_dict(version.document or {})

        payload = dict(job.config or {})
        frame_start = payload.get("frame_start")
        frame_end = payload.get("frame_end")
        scoped_document = document
        if frame_start is not None and frame_end is not None:
            scoped_document = rebase_range(document, int(frame_start), int(frame_end))

        # resolve asset:// URIs to real files for this render only
        scoped_document = await self._resolve_document_media(scoped_document)
        plan = compile_timeline(scoped_document)
        if not plan.renderable:
            codes = ", ".join(f.code for f in plan.critical_findings)
            raise VideoProcessingError(f"Timeline has critical findings: {codes}")

        profile_row = (
            await self.db.get(VideoRenderProfile, job.render_profile_id)
            if job.render_profile_id
            else None
        )
        profile = self._resolve_profile(profile_row, str(job.job_type))
        burn = bool(payload.get("burn_subtitles", profile.burn_subtitles))
        if burn != profile.burn_subtitles:
            from dataclasses import replace as _replace

            profile = _replace(profile, burn_subtitles=burn)
        profile = await self._with_caption_style(project, profile)
        work_dir = local_work_dir(self.settings, str(job.id))
        try:
            # subtitles for burn-in / soft-subtitle attachment
            subtitle_path = None
            if scoped_document.subtitles:
                written = write_subtitle_files(
                    scoped_document.subtitles,
                    fps_num=scoped_document.fps_num,
                    fps_den=scoped_document.fps_den,
                    output_dir=work_dir,
                )
                subtitle_path = written["srt"]

            def _progress(value: float) -> None:
                if progress_callback:
                    progress_callback(value)

            output_path = work_dir / f"output.{profile.container or 'mp4'}"
            validation = await asyncio.to_thread(
                self._render_blocking,
                plan,
                output_path,
                profile,
                work_dir,
                str(payload.get("title") or project.title),
                subtitle_path,
                burn,
                _progress,
                cancellation_event,
            )

            chapters = [
                {
                    "title": str(ch.get("title") or "Chapter"),
                    "start_seconds": scoped_document.frames_to_seconds(
                        int(ch.get("start_frame") or 0)
                    ),
                    "end_seconds": scoped_document.frames_to_seconds(
                        int(ch.get("end_frame") or (scoped_document.duration_frames))
                    )
                    if ch.get("end_frame")
                    else scoped_document.frames_to_seconds(scoped_document.duration_frames),
                }
                for ch in plan.chapters
            ]
            final_path = output_path
            if str(job.job_type) == "final" and chapters:
                final_path = work_dir / "with_chapters.mp4"
                await asyncio.to_thread(
                    self.processor.attach_chapters_and_subtitles,
                    output_path,
                    chapters=chapters,
                    subtitle_path=subtitle_path,
                    output_path=final_path,
                    metadata={"title": str(payload.get("title") or project.title)},
                    fps=plan.fps,
                )
                validation = await asyncio.to_thread(
                    self.processor.validate_output,
                    final_path,
                    expect={
                        "width": profile.width,
                        "height": profile.height,
                        "fps": profile.fps,
                        "duration_seconds": plan.duration_seconds,
                        "duration_tolerance_seconds": 1.0,
                    },
                )
                if not validation.get("ok"):
                    raise VideoProcessingError(
                        "Post-chapter output failed validation: "
                        + "; ".join(validation.get("errors", [])[:5])
                    )

            if cancellation_event is not None and cancellation_event.is_set():
                raise VideoProcessCancelledError("cancelled")

            # QA for review/final scopes
            qa_report_row = None
            if str(job.job_type) in {"review", "final"}:
                subtitle_validation = validate_segments(
                    scoped_document.subtitles,
                    fps_num=scoped_document.fps_num,
                    fps_den=scoped_document.fps_den,
                    settings=self.settings,
                )
                analysis = await asyncio.to_thread(
                    analyze_render,
                    processor=self.processor,
                    output_path=final_path,
                    profile=profile,
                    plan=plan,
                    validation=validation,
                    subtitle_validation=subtitle_validation,
                    settings=self.settings,
                    full_decode=True,
                    cancellation_event=cancellation_event,
                )
                report_payload = build_qa_report_payload(
                    analysis=analysis, plan=plan, profile=profile, validation=validation
                )
                critical_count = report_payload.get("finding_counts", {}).get("critical", 0)
                warning_count = report_payload.get("finding_counts", {}).get("warning", 0)
                qa_report_row = VideoQaReport(
                    id=uuid.uuid4(),
                    video_project_id=project.id,
                    render_job_id=job.id,
                    timeline_version_id=version.id,
                    status=report_payload["status"],
                    score=max(0, 100 - int(critical_count) * 25 - int(warning_count) * 5),
                    summary=(
                        "Automated QC passed; human approval still required."
                        if report_payload["status"] == "passed"
                        else "Automated QC found blocking issues."
                    ),
                    checks=report_payload,
                    reviewer_type="automated",
                    created_at=utcnow(),
                )
                self.db.add(qa_report_row)
                await self.db.flush()
                for finding in analysis.findings:
                    self.db.add(
                        VideoQcFinding(
                            id=uuid.uuid4(),
                            video_project_id=project.id,
                            qa_report_id=qa_report_row.id,
                            severity=finding.severity,
                            category=finding.category,
                            code=finding.code,
                            message=finding.message,
                            start_frame=finding.start_frame,
                            end_frame=finding.end_frame,
                            evidence=_json(finding.evidence),
                            finding_type="automated_qa",
                            raised_by="video_qa_agent",
                            status="open"
                            if finding.severity in {"critical", "warning"}
                            else "acknowledged",
                            created_at=utcnow(),
                        )
                    )

            # upload outputs
            master_bytes = await asyncio.to_thread(final_path.read_bytes)
            if len(master_bytes) > self.settings.video_max_output_bytes:
                raise VideoProcessingError("Rendered output exceeds the configured size limit.")
            output_key = video_object_key(
                str(project.id),
                "renders",
                f"{profile.key}.{profile.container or 'mp4'}",
                job_id=str(job.id),
            )
            content_type = (
                "video/mp4" if (profile.container or "mp4") == "mp4" else "video/quicktime"
            )
            await self.storage.put(output_key, master_bytes, content_type)
            sha = hashlib.sha256(master_bytes).hexdigest()
            probe_info = validation.get("probe") or {}
            video_info = probe_info.get("video") or {}
            audio_info = probe_info.get("audio") or {}
            # never persist absolute filesystem paths from ffprobe
            sanitized_probe = {k: v for k, v in probe_info.items() if k != "path"}
            sanitized_validation = {**validation, "probe": sanitized_probe}
            output_row = VideoRenderOutput(
                id=uuid.uuid4(),
                render_job_id=job.id,
                video_project_id=job.video_project_id,
                output_kind="master" if str(job.job_type) == "final" else str(job.job_type),
                storage_key=output_key,
                content_type=content_type,
                size_bytes=len(master_bytes),
                sha256=sha,
                validation_report=sanitized_validation,
                duration_seconds=video_info.get("duration_seconds")
                or probe_info.get("duration_seconds"),
                width=video_info.get("width"),
                height=video_info.get("height"),
                fps=video_info.get("fps"),
                video_codec=video_info.get("codec"),
                audio_codec=audio_info.get("codec"),
                validated=bool(validation.get("ok")),
                created_at=utcnow(),
            )
            self.db.add(output_row)
            await self.db.flush()

            # proxy sidecar for review/final
            if str(job.job_type) in {"review", "final"}:
                proxy_profile = self._resolve_profile(None, "proxy")
                proxy_path = work_dir / "proxy.mp4"
                await asyncio.to_thread(
                    self._render_blocking,
                    plan,
                    proxy_path,
                    proxy_profile,
                    work_dir,
                    str(payload.get("title") or project.title),
                    None,
                    False,
                    lambda _value: None,
                    cancellation_event,
                )
                proxy_bytes = await asyncio.to_thread(proxy_path.read_bytes)
                proxy_key = video_object_key(
                    str(project.id), "renders", "proxy.mp4", job_id=str(job.id)
                )
                await self.storage.put(proxy_key, proxy_bytes, "video/mp4")
                self.db.add(
                    VideoRenderOutput(
                        id=uuid.uuid4(),
                        render_job_id=job.id,
                        video_project_id=job.video_project_id,
                        output_kind="proxy",
                        storage_key=proxy_key,
                        content_type="video/mp4",
                        size_bytes=len(proxy_bytes),
                        sha256=hashlib.sha256(proxy_bytes).hexdigest(),
                        created_at=utcnow(),
                    )
                )

            # delivery package for final scope
            package_id = None
            if str(job.job_type) == "final":
                await self.db.flush()
                package_result = await self.create_package(
                    project.id,
                    render_job_id=job.id,
                    actor="render_worker",
                    require_completed=False,
                )
                package_id = package_result["package"]["id"]

            # project status transitions
            if str(job.job_type) == "final":
                qa_status = qa_report_row.status if qa_report_row else "unknown"
                project.status = "review" if qa_status == "passed" else "changes_requested"
                project.updated_at = utcnow()

            result = {
                "output_id": str(output_row.id),
                "output_key": output_key,
                "sha256": sha,
                "size_bytes": len(master_bytes),
                "qa_status": qa_report_row.status if qa_report_row else None,
                "package_id": package_id,
            }
            await self.db.commit()
            return {"status": "completed", **result}
        finally:
            # clean scratch space; failure reports live in job.error_report only
            shutil.rmtree(work_dir, ignore_errors=True)

    def _render_blocking(
        self,
        plan: Any,
        output_path: Any,
        profile: RenderProfileSpec,
        work_dir: Any,
        title: str,
        subtitle_path: Any,
        burn: bool,
        progress: Callable[[float], None],
        cancellation_event: Any | None,
    ) -> dict[str, Any]:
        from app.video.processing import VideoProcessCancelled

        try:
            return self.processor.render_plan(
                plan,
                output_path=output_path,
                profile=profile,
                work_dir=work_dir,
                title=title,
                subtitle_path=subtitle_path,
                progress=progress,
                cancellation_event=cancellation_event,
            )
        except VideoProcessCancelled as exc:
            raise VideoProcessCancelledError(str(exc)) from None

    async def _resolve_document_media(self, document: TimelineDocument) -> TimelineDocument:
        """Return a render-only copy of the document with asset:// URIs resolved.

        Absolute filesystem paths never touch the persisted timeline.
        """
        resolved = copy.deepcopy(document)
        cache: dict[tuple[str, str], str] = {}
        for track in resolved.tracks:
            for clip in track.clips:
                if clip.source_uri.startswith("builtin://sound-design/"):
                    # Synthesised on demand from the recipe saved with the clip, so the
                    # stem survives a redeploy that wiped local storage.
                    from app.audio.sfx import ensure_stem

                    recipe = dict(clip.metadata.get("recipe") or {})
                    path = await asyncio.to_thread(
                        ensure_stem, recipe, self.settings.audio_storage_root
                    )
                    clip.source_uri = str(path)
                    continue
                if not clip.source_uri.startswith("asset://"):
                    continue
                is_audio = clip.kind in {"narration", "music", "sfx", "ambience"} or (
                    clip.source_kind == "audio_asset"
                )
                asset_kind = "audio" if is_audio else "visual"
                key = (asset_kind, clip.source_uri[8:])
                if key not in cache:
                    resolved_path = await self._resolve_asset_path(*key)
                    if not resolved_path:
                        raise VideoProcessingError(
                            f"Source media for clip '{clip.label or clip.id}' is missing."
                        )
                    cache[key] = resolved_path
                clip.source_uri = cache[key]
        return resolved

    async def _resolve_asset_path(self, asset_kind: str, asset_id: str) -> str | None:
        try:
            asset_uuid = uuid.UUID(asset_id)
        except ValueError:
            return None
        if asset_kind == "visual":
            asset = await self.db.get(VisualAsset, asset_uuid)
            if asset is None or not asset.storage_key:
                return None
            root = str(self.settings.visual_storage_root).rstrip("/")
            return f"{root}/{asset.storage_key}"
        audio_asset = await self.db.scalar(select(AudioAsset).where(AudioAsset.id == asset_uuid))
        if audio_asset is None or not audio_asset.storage_key:
            return None
        root = str(self.settings.audio_storage_root).rstrip("/")
        return f"{root}/{audio_asset.storage_key}"


class VideoProcessCancelledError(RuntimeError):
    """Raised inside the service when a render cancellation is observed."""


# ------------------------------------------------------------------- dict helpers


def _project_dict(project: VideoProject) -> dict[str, Any]:
    return {
        "id": str(project.id),
        "title": project.title,
        "status": project.status,
        "script_id": str(project.script_project_id) if project.script_project_id else None,
        "script_version_id": str(project.script_version_id) if project.script_version_id else None,
        "visual_project_id": str(project.visual_project_id) if project.visual_project_id else None,
        "audio_project_id": str(project.audio_project_id) if project.audio_project_id else None,
        "active_timeline_version_id": str(project.active_timeline_version_id)
        if project.active_timeline_version_id
        else None,
        "output_profile": _json(project.output_profile),
        "project_metadata": _json(project.project_metadata),
        "readiness": _json(project.readiness_report),
        "assembly_plan": _json(project.assembly_plan),
        "last_error": _json(project.last_error),
        "created_at": _iso(project.created_at),
        "updated_at": _iso(project.updated_at),
    }


def _version_dict(version: VideoTimelineVersion | None) -> dict[str, Any] | None:
    if version is None:
        return None
    return {
        "id": str(version.id),
        "version_number": version.version_number,
        "status": version.status,
        "fps_num": version.fps_num,
        "fps_den": version.fps_den,
        "time_base_num": version.time_base_num,
        "time_base_den": version.time_base_den,
        "width": version.width,
        "height": version.height,
        "duration_frames": version.duration_frames,
        "source_hash": version.source_hash,
        "created_by": version.created_by,
        "note": version.note,
        "parent_version_id": str(version.parent_version_id) if version.parent_version_id else None,
        "compile_report": _json(version.compile_report),
        "created_at": _iso(version.created_at),
    }


def _revision_dict(revision: VideoEditorialRevision) -> dict[str, Any]:
    meta = dict(revision.change_metadata or {})
    return {
        "id": str(revision.id),
        "kind": revision.change_kind,
        "summary": revision.change_summary,
        "before_version_id": meta.get("before_version_id"),
        "after_version_id": meta.get("after_version_id"),
        "changed_by": revision.author,
        "details": meta,
        "created_at": _iso(revision.created_at),
    }


def _job_dict(job: VideoRenderJob) -> dict[str, Any]:
    return {
        "id": str(job.id),
        "video_project_id": str(job.video_project_id),
        "timeline_version_id": str(job.timeline_version_id) if job.timeline_version_id else None,
        "scope": job.job_type,
        "status": job.status,
        "progress": float(job.progress or 0),
        "attempts": job.attempts,
        "max_attempts": job.max_attempts,
        "cancel_requested": bool(job.cancel_requested),
        "worker_id": job.worker_id,
        "error_code": job.error_code,
        "error_report": _json(job.error_report),
        "config": _json(job.config),
        "idempotency_key": job.idempotency_key,
        "requested_by": job.requested_by or "operator",
        "created_at": _iso(job.created_at),
        "started_at": _iso(job.started_at),
        "completed_at": _iso(job.completed_at),
    }


def _output_dict(output: VideoRenderOutput) -> dict[str, Any]:
    return {
        "id": str(output.id),
        "output_kind": output.output_kind,
        "storage_key": output.storage_key,
        "content_type": output.content_type,
        "size_bytes": output.size_bytes,
        "sha256": output.sha256,
        "validation": _json(output.validation_report),
        "probe": _json((output.validation_report or {}).get("probe")),
        "created_at": _iso(output.created_at),
    }


def _qa_report_dict(report: VideoQaReport) -> dict[str, Any]:
    return {
        "id": str(report.id),
        "render_job_id": str(report.render_job_id) if report.render_job_id else None,
        "timeline_version_id": str(report.timeline_version_id)
        if report.timeline_version_id
        else None,
        "status": report.status,
        "score": report.score,
        "summary": report.summary,
        "reviewer_type": report.reviewer_type,
        "report": _json(report.checks),
        "created_at": _iso(report.created_at),
    }


def _finding_dict(finding: VideoQcFinding) -> dict[str, Any]:
    return {
        "id": str(finding.id),
        "qa_report_id": str(finding.qa_report_id) if finding.qa_report_id else None,
        "video_project_id": str(finding.video_project_id) if finding.video_project_id else None,
        "severity": finding.severity,
        "category": finding.category,
        "code": finding.code,
        "message": finding.message,
        "start_frame": finding.start_frame,
        "end_frame": finding.end_frame,
        "evidence": _json(finding.evidence),
        "finding_type": finding.finding_type,
        "raised_by": finding.raised_by,
        "status": finding.status,
        "created_at": _iso(finding.created_at),
    }


def _package_dict(package: Any) -> dict[str, Any]:
    manifest = dict(package.manifest or {})
    return {
        "id": str(package.id),
        "render_job_id": str(package.render_job_id) if package.render_job_id else None,
        "package_name": package.package_name,
        "package_type": manifest.get("package_type", "final"),
        "status": package.status,
        "manifest": _json(manifest),
        "asset_storage_keys": _json(manifest.get("asset_storage_keys", {})),
        "created_by": manifest.get("created_by"),
        "created_at": _iso(package.created_at),
    }


def _approval_dict(approval: VideoApproval) -> dict[str, Any]:
    checks = dict(approval.checks or {})
    return {
        "id": str(approval.id),
        "render_job_id": str(approval.render_job_id) if approval.render_job_id else None,
        "qa_report_id": checks.get("qa_report_id"),
        "decision": approval.action,
        "note": approval.note,
        "human_approved_by": approval.reviewer_id,
        "human_approved_at": _iso(approval.created_at),
        "checks": checks,
        "created_at": _iso(approval.created_at),
    }


def _content_type_for(filename: str) -> str:
    lowered = filename.lower()
    if lowered.endswith(".srt"):
        return "application/x-subrip"
    if lowered.endswith(".vtt"):
        return "text/vtt"
    if lowered.endswith(".json"):
        return "application/json"
    if lowered.endswith(".txt"):
        return "text/plain"
    if lowered.endswith(".mp4"):
        return "video/mp4"
    return "application/octet-stream"


# ------------------------------------------------------------------- LangGraph


class VideoWorkflowState(TypedDict, total=False):
    project_id: str
    context: AgentContext
    status: str
    blocked_reason: str
    agent_results: dict[str, dict[str, Any]]
    findings: list[dict[str, Any]]
    summary: dict[str, Any]


class VideoEditingWorkflow:
    """Eight sequential LangGraph agent nodes over one shared context."""

    def __init__(self, service: VideoEditingService) -> None:
        self.service = service
        graph = StateGraph(VideoWorkflowState)
        graph.add_node("editorial_assembly_director", self._node_editorial)
        graph.add_node("timeline_synchronisation", self._node_sync)
        graph.add_node("scene_editing", self._node_scenes)
        graph.add_node("graphics_captions", self._node_graphics)
        graph.add_node("audio_visual_integration", self._node_audio_visual)
        graph.add_node("pacing_continuity", self._node_pacing)
        graph.add_node("rendering_delivery", self._node_rendering)
        graph.add_node("final_video_qa", self._node_qa)
        graph.add_edge(START, "editorial_assembly_director")
        graph.add_conditional_edges(
            "editorial_assembly_director",
            lambda state: "stop" if state.get("status") == "blocked" else "continue",
            {"continue": "timeline_synchronisation", "stop": END},
        )
        graph.add_edge("timeline_synchronisation", "scene_editing")
        graph.add_edge("scene_editing", "graphics_captions")
        graph.add_edge("graphics_captions", "audio_visual_integration")
        graph.add_edge("audio_visual_integration", "pacing_continuity")
        graph.add_edge("pacing_continuity", "rendering_delivery")
        graph.add_edge("rendering_delivery", "final_video_qa")
        graph.add_edge("final_video_qa", END)
        self.graph = graph.compile()

    async def execute(self, project_id: uuid.UUID) -> VideoWorkflowState:
        context = await self.service._load_agent_context(project_id)
        initial: VideoWorkflowState = {
            "project_id": str(project_id),
            "context": context,
            "status": "analysing",
            "blocked_reason": "",
            "agent_results": {},
            "findings": [],
            "summary": {},
        }
        result = cast(VideoWorkflowState, await self.graph.ainvoke(initial))
        return result

    def _agent_node(
        self, agent_class: type[BaseAgent], key: str
    ) -> Callable[[VideoWorkflowState], VideoWorkflowState]:
        def run(state: VideoWorkflowState) -> VideoWorkflowState:
            agent = agent_class()
            ctx = state["context"]
            result = agent.run(ctx)
            payload = {
                "agent_id": agent.agent_id,
                "label": agent.label,
                "blocked": result.blocked,
                "block_reason": result.block_reason,
                "data": _json(result.data),
                "finding_count": len(result.findings),
                "critical_count": sum(1 for f in result.findings if f.severity == "critical"),
            }
            results = dict(state.get("agent_results") or {})
            results[key] = payload
            findings = list(state.get("findings") or [])
            findings.extend(f.to_dict() for f in result.findings)
            return {**state, "agent_results": results, "findings": findings}

        return run

    async def _persist(self, state: VideoWorkflowState) -> VideoWorkflowState:
        project_id = uuid.UUID(state["project_id"])
        project = await self.service.get_project(project_id, for_update=True)
        findings = aggregate_from_dicts(state.get("findings") or [])
        await self.service._persist_agent_findings(
            project, findings, state.get("agent_results") or {}
        )
        if state.get("status") == "blocked":
            project.assembly_plan = {
                **(project.assembly_plan or {}),
                "status": "blocked",
                "blocked_reason": state.get("blocked_reason", ""),
            }
        await self.db_commit()
        summary = {
            "total_findings": len(findings),
            "critical": sum(1 for f in findings if f.severity == "critical"),
            "warning": sum(1 for f in findings if f.severity == "warning"),
            "info": sum(1 for f in findings if f.severity == "info"),
            "agents_run": list(state.get("agent_results", {}).keys()),
        }
        return {**state, "summary": summary}

    async def db_commit(self) -> None:
        await self.service.db.commit()

    async def _node_editorial(self, state: VideoWorkflowState) -> VideoWorkflowState:
        run = self._agent_node(EditorialAssemblyDirectorAgent, "editorial_assembly_director")
        out = run(state)
        if out.get("status") != "blocked":
            result = out["agent_results"]["editorial_assembly_director"]
            if result["blocked"]:
                out = {
                    **out,
                    "status": "blocked",
                    "blocked_reason": result["block_reason"],
                }
        return out

    async def _node_sync(self, state: VideoWorkflowState) -> VideoWorkflowState:
        return self._agent_node(TimelineSynchronisationAgent, "timeline_synchronisation")(state)

    async def _node_scenes(self, state: VideoWorkflowState) -> VideoWorkflowState:
        return self._agent_node(SceneEditingAgent, "scene_editing")(state)

    async def _node_graphics(self, state: VideoWorkflowState) -> VideoWorkflowState:
        return self._agent_node(GraphicsCaptionAgent, "graphics_captions")(state)

    async def _node_audio_visual(self, state: VideoWorkflowState) -> VideoWorkflowState:
        return self._agent_node(AudioVisualIntegrationAgent, "audio_visual_integration")(state)

    async def _node_pacing(self, state: VideoWorkflowState) -> VideoWorkflowState:
        return self._agent_node(PacingContinuityAgent, "pacing_continuity")(state)

    async def _node_rendering(self, state: VideoWorkflowState) -> VideoWorkflowState:
        return self._agent_node(RenderingDeliveryAgent, "rendering_delivery")(state)

    async def _node_qa(self, state: VideoWorkflowState) -> VideoWorkflowState:
        out = self._agent_node(FinalVideoQAAgent, "final_video_qa")(state)
        qa = out.get("agent_results", {}).get("final_video_qa", {})
        data = qa.get("data", {})
        if data.get("qa_status") == "failed":
            out = {**out, "status": "failed", "blocked_reason": qa.get("block_reason", "")}
        elif out.get("status") != "blocked":
            out = {**out, "status": "passed"}
        out = await self._persist(out)
        # mark final status in persistence
        return out


def aggregate_from_dicts(items: list[dict[str, Any]]) -> list[Any]:
    """Rehydrate finding dicts for persistence dedup (severity/code/message keys)."""
    from app.video.timeline import Finding as FindingModel

    findings = [
        FindingModel(
            severity=str(item.get("severity") or "info"),
            category=str(item.get("category") or "general"),
            code=str(item.get("code") or "note"),
            message=str(item.get("message") or ""),
            start_frame=item.get("start_frame"),
            end_frame=item.get("end_frame"),
            evidence=dict(item.get("evidence") or {}),
        )
        for item in items
    ]
    severity_order = {"critical": 0, "warning": 1, "info": 2}
    findings.sort(key=lambda f: (severity_order.get(f.severity, 3), f.code))
    return findings

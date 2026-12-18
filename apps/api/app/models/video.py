from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.foundation import Base


def utc_now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class VideoProject(Base):
    """Phase 7 editing project linking one approved Phase 4/5/6 production package."""

    __tablename__ = "video_projects"
    __table_args__ = (
        UniqueConstraint("script_version_id", name="uq_video_project_script_version"),
        Index("ix_video_projects_status_updated", "status", "updated_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # Null for a film that came from the Production Studio with a pasted script.
    script_project_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("script_projects.id", ondelete="RESTRICT"), nullable=True
    )
    script_version_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("script_versions.id", ondelete="RESTRICT"), nullable=True
    )
    visual_project_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("visual_projects.id", ondelete="SET NULL"), nullable=True
    )
    audio_project_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("audio_projects.id", ondelete="SET NULL"), nullable=True
    )
    owner_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="draft")
    active_timeline_version_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), nullable=True
    )
    assembly_plan: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    readiness_report: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    output_profile: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    project_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utc_now, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)


class VideoTimelineVersion(Base):
    """One immutable-once-approved revision of the structured documentary timeline."""

    __tablename__ = "video_timeline_versions"
    __table_args__ = (
        UniqueConstraint(
            "video_project_id", "version_number", name="uq_video_timeline_version_number"
        ),
        Index("ix_video_timeline_versions_project", "video_project_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    video_project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("video_projects.id", ondelete="CASCADE"), nullable=False
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="draft")
    # Frame-accurate time base: all clip positions are integer frames at fps_num/fps_den.
    time_base_num: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    time_base_den: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    fps_num: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    fps_den: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    width: Mapped[int] = mapped_column(Integer, nullable=False, default=1920)
    height: Mapped[int] = mapped_column(Integer, nullable=False, default=1080)
    duration_frames: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    document: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    compile_report: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    source_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    parent_version_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    created_by: Mapped[str] = mapped_column(String(120), nullable=False, default="system")
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utc_now, index=True
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    tracks: Mapped[list[VideoTimelineTrack]] = relationship(
        back_populates="version",
        cascade="all, delete-orphan",
        order_by="VideoTimelineTrack.order_index",
    )


class VideoTimelineTrack(Base):
    __tablename__ = "video_timeline_tracks"
    __table_args__ = (
        UniqueConstraint("timeline_version_id", "track_key", name="uq_video_track_key"),
        Index("ix_video_timeline_tracks_version", "timeline_version_id", "order_index"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    timeline_version_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("video_timeline_versions.id", ondelete="CASCADE"),
        nullable=False,
    )
    track_key: Mapped[str] = mapped_column(String(80), nullable=False)
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    label: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    order_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    muted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    locked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    track_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)

    version: Mapped[VideoTimelineVersion] = relationship(back_populates="tracks")
    clips: Mapped[list[VideoTimelineClip]] = relationship(
        back_populates="track",
        cascade="all, delete-orphan",
        order_by="VideoTimelineClip.start_frame",
    )


class VideoTimelineClip(Base):
    """Non-destructive clip: integer frame placement plus source in/out points."""

    __tablename__ = "video_timeline_clips"
    __table_args__ = (
        Index("ix_video_timeline_clips_track_frames", "timeline_track_id", "start_frame"),
        Index("ix_video_timeline_clips_version_scene", "timeline_version_id", "scene_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    timeline_version_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("video_timeline_versions.id", ondelete="CASCADE"),
        nullable=False,
    )
    timeline_track_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("video_timeline_tracks.id", ondelete="CASCADE"),
        nullable=False,
    )
    source_kind: Mapped[str] = mapped_column(String(40), nullable=False, default="visual_asset")
    source_asset_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    source_uri: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    label: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    start_frame: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    end_frame: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    source_in_frame: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    source_out_frame: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    playback_rate: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    transform: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    effects: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    opacity: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    transition_in: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    transition_out: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    audio_gain_db: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    audio_fade_in_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    audio_fade_out_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    scene_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    chapter_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    narration_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    cue_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    clip_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)

    track: Mapped[VideoTimelineTrack] = relationship(back_populates="clips")

    @property
    def duration_frames(self) -> int:
        return max(0, self.end_frame - self.start_frame)


class VideoTransitionPreset(Base):
    __tablename__ = "video_transition_presets"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    key: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    default_duration_frames: Mapped[int] = mapped_column(Integer, nullable=False, default=12)
    parameters: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    builtin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)


class VideoSubtitleTrack(Base):
    __tablename__ = "video_subtitle_tracks"
    __table_args__ = (
        UniqueConstraint("timeline_version_id", "track_key", name="uq_video_subtitle_track_key"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    timeline_version_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("video_timeline_versions.id", ondelete="CASCADE"),
        nullable=False,
    )
    track_key: Mapped[str] = mapped_column(String(80), nullable=False, default="main")
    language: Mapped[str] = mapped_column(String(16), nullable=False, default="en")
    label: Mapped[str] = mapped_column(String(200), nullable=False, default="Main subtitles")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)

    segments: Mapped[list[VideoSubtitleSegment]] = relationship(
        back_populates="track",
        cascade="all, delete-orphan",
        order_by="VideoSubtitleSegment.start_frame",
    )


class VideoSubtitleSegment(Base):
    __tablename__ = "video_subtitle_segments"
    __table_args__ = (
        Index(
            "ix_video_subtitle_segments_track_frames",
            "subtitle_track_id",
            "start_frame",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    subtitle_track_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("video_subtitle_tracks.id", ondelete="CASCADE"),
        nullable=False,
    )
    start_frame: Mapped[int] = mapped_column(Integer, nullable=False)
    end_frame: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    speaker: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    source: Mapped[str] = mapped_column(String(40), nullable=False, default="alignment")
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    order_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    segment_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)

    track: Mapped[VideoSubtitleTrack] = relationship(back_populates="segments")


class VideoRenderProfile(Base):
    __tablename__ = "video_render_profiles"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    key: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    scope: Mapped[str] = mapped_column(String(40), nullable=False, default="final")
    width: Mapped[int] = mapped_column(Integer, nullable=False, default=1920)
    height: Mapped[int] = mapped_column(Integer, nullable=False, default=1080)
    fps_num: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    fps_den: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    video_codec: Mapped[str] = mapped_column(String(40), nullable=False, default="libx264")
    audio_codec: Mapped[str] = mapped_column(String(40), nullable=False, default="aac")
    container: Mapped[str] = mapped_column(String(20), nullable=False, default="mp4")
    pixel_format: Mapped[str] = mapped_column(String(40), nullable=False, default="yuv420p")
    video_bitrate_kbps: Mapped[int | None] = mapped_column(Integer, nullable=True)
    crf: Mapped[int | None] = mapped_column(Integer, nullable=True)
    preset: Mapped[str] = mapped_column(String(40), nullable=False, default="medium")
    profile_settings: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    builtin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)


class VideoRenderWorker(Base):
    __tablename__ = "video_render_workers"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    worker_id: Mapped[str] = mapped_column(String(120), nullable=False, unique=True)
    hostname: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="idle")
    capabilities: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    current_job_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    jobs_completed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)


class VideoRenderJob(Base):
    __tablename__ = "video_render_jobs"
    __table_args__ = (
        Index("ix_video_render_jobs_claim", "status", "available_at", "lease_until"),
        Index("ix_video_render_jobs_project_created", "video_project_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    video_project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("video_projects.id", ondelete="CASCADE"), nullable=False
    )
    timeline_version_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("video_timeline_versions.id", ondelete="SET NULL"),
        nullable=True,
    )
    render_profile_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("video_render_profiles.id", ondelete="SET NULL"),
        nullable=True,
    )
    job_type: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="queued")
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    progress: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=2)
    available_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    worker_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(180), nullable=True)
    requested_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    config: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    result: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    error_code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_report: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utc_now, index=True
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)


class VideoRenderOutput(Base):
    __tablename__ = "video_render_outputs"
    __table_args__ = (Index("ix_video_render_outputs_job", "render_job_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    render_job_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("video_render_jobs.id", ondelete="CASCADE"), nullable=False
    )
    video_project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("video_projects.id", ondelete="CASCADE"), nullable=False
    )
    output_kind: Mapped[str] = mapped_column(String(40), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(1000), nullable=False)
    content_type: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fps: Mapped[float | None] = mapped_column(Float, nullable=True)
    video_codec: Mapped[str | None] = mapped_column(String(40), nullable=True)
    audio_codec: Mapped[str | None] = mapped_column(String(40), nullable=True)
    validated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    validation_report: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    output_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utc_now, index=True
    )


class VideoQaReport(Base):
    __tablename__ = "video_qa_reports"
    __table_args__ = (Index("ix_video_qa_reports_project", "video_project_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    video_project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("video_projects.id", ondelete="CASCADE"), nullable=False
    )
    timeline_version_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    render_job_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("video_render_jobs.id", ondelete="SET NULL"),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="requires_human_review")
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    checks: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    reviewer_type: Mapped[str] = mapped_column(String(60), nullable=False, default="automated")
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utc_now, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)

    findings: Mapped[list[VideoQcFinding]] = relationship(
        back_populates="report", cascade="all, delete-orphan"
    )


class VideoQcFinding(Base):
    __tablename__ = "video_qc_findings"
    __table_args__ = (
        Index("ix_video_qc_findings_report_severity", "qa_report_id", "severity"),
        Index("ix_video_qc_findings_project_status", "video_project_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    video_project_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("video_projects.id", ondelete="CASCADE"), nullable=True
    )
    qa_report_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("video_qa_reports.id", ondelete="CASCADE"), nullable=True
    )
    finding_type: Mapped[str] = mapped_column(String(24), nullable=False, default="manual")
    raised_by: Mapped[str] = mapped_column(String(120), nullable=False, default="operator")
    severity: Mapped[str] = mapped_column(String(20), nullable=False, default="warning")
    category: Mapped[str] = mapped_column(String(40), nullable=False, default="technical")
    code: Mapped[str] = mapped_column(String(80), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    start_frame: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_frame: Mapped[int | None] = mapped_column(Integer, nullable=True)
    timestamp_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="open")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)

    report: Mapped[VideoQaReport] = relationship(back_populates="findings")


class VideoEditorialRevision(Base):
    __tablename__ = "video_editorial_revisions"
    __table_args__ = (
        Index(
            "ix_video_editorial_revisions_project",
            "video_project_id",
            "created_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    video_project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("video_projects.id", ondelete="CASCADE"), nullable=False
    )
    timeline_version_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    change_kind: Mapped[str] = mapped_column(String(60), nullable=False, default="timeline_edit")
    change_summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    author: Mapped[str] = mapped_column(String(120), nullable=False, default="operator")
    change_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utc_now, index=True
    )


class VideoApproval(Base):
    __tablename__ = "video_approvals"
    __table_args__ = (
        Index("ix_video_approvals_project_created", "video_project_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    video_project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("video_projects.id", ondelete="CASCADE"), nullable=False
    )
    timeline_version_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    render_job_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("video_render_jobs.id", ondelete="SET NULL"),
        nullable=True,
    )
    action: Mapped[str] = mapped_column(String(40), nullable=False)
    reviewer_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    checks: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utc_now, index=True
    )


class VideoDeliveryPackage(Base):
    __tablename__ = "video_delivery_packages"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    video_project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("video_projects.id", ondelete="CASCADE"), nullable=False
    )
    render_job_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("video_render_jobs.id", ondelete="SET NULL"),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="draft")
    package_name: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    manifest: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utc_now, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)

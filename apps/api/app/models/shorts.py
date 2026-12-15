"""Phase 8 short-form content production models.

Frame-based timing with explicit time bases; UUID identity; source references
into Phase 4/5/6/7 records are preserved on candidates, stories and clips.
Media binaries live in object storage (never in PostgreSQL).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.foundation import Base

SHORT_PROJECT_STATUSES = (
    "draft",
    "discovering",
    "storyboarding",
    "adapting",
    "rendering",
    "qa",
    "review",
    "approved",
    "failed",
    "archived",
)

CANDIDATE_STATUSES = (
    "discovered",
    "approved",
    "rejected",
    "story_ready",
    "adapting",
    "rendered",
    "failed",
)

CLIP_STATUSES = (
    "draft",
    "rendered",
    "validated",
    "needs_correction",
    "human_review",
    "approved",
    "rejected",
)

RENDER_JOB_STATUSES = (
    "queued",
    "running",
    "completed",
    "failed",
    "cancelled",
    "cancel_requested",
    "superseded",
)


class ShortFormProject(Base):
    """A short-form production project derived from one approved Phase 7 film."""

    __tablename__ = "short_projects"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    video_project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("video_projects.id", ondelete="CASCADE"), nullable=False
    )
    source_render_job_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("video_render_jobs.id", ondelete="SET NULL"), nullable=True
    )
    source_output_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("video_render_outputs.id", ondelete="SET NULL"),
        nullable=True,
    )
    source_timeline_version_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), nullable=True
    )
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="draft")
    config: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    editorial_config: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    progress: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[str] = mapped_column(String(120), nullable=False, default="system")
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (Index("ix_short_projects_status_updated", "status", "updated_at"),)


class ShortDiscoveryRun(Base):
    """One discovery pass over a documentary with its scoring configuration."""

    __tablename__ = "short_discovery_runs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    short_project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("short_projects.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="queued")
    config: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    weights: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    report: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    candidate_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    __table_args__ = (Index("ix_short_discovery_project", "short_project_id", "created_at"),)


class ShortClipCandidate(Base):
    """A discovered short-form moment with explainable scoring metadata."""

    __tablename__ = "short_candidates"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    short_project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("short_projects.id", ondelete="CASCADE"), nullable=False
    )
    discovery_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("short_discovery_runs.id", ondelete="SET NULL"),
        nullable=True,
    )
    dedup_key: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    category: Mapped[str] = mapped_column(String(80), nullable=False, default="educational")
    clip_type: Mapped[str] = mapped_column(String(80), nullable=False, default="explanation")
    # frame-anchored range inside the source documentary master
    start_frame: Mapped[int] = mapped_column(Integer, nullable=False)
    end_frame: Mapped[int] = mapped_column(Integer, nullable=False)
    fps_num: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    fps_den: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    time_base_num: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    time_base_den: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    duration_seconds: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    transcript_excerpt: Mapped[str] = mapped_column(Text, nullable=False, default="")
    narration_block_ids: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    scene_ids: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    chapter_ids: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    claim_ids: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    source_sentence_keys: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    hook_concept: Mapped[str] = mapped_column(Text, nullable=False, default="")
    opportunity_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    score_breakdown: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    context_issues: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    diversity_group: Mapped[str] = mapped_column(String(160), nullable=False, default="")
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="discovered")
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (
        Index("ix_short_candidates_project_status", "short_project_id", "status"),
        Index("ix_short_candidates_project_score", "short_project_id", "opportunity_score"),
        Index("ix_short_candidates_dedup", "short_project_id", "dedup_key"),
    )


class ShortClipStory(Base):
    """Standalone mini-documentary narrative for a candidate (versioned)."""

    __tablename__ = "short_clip_stories"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    candidate_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("short_candidates.id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    narrative_approach: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    structure: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    hooks: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    selected_hook_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    narration_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    narration_sentences: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    traceability: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    runtime_target_band: Mapped[str] = mapped_column(String(40), nullable=False, default="short")
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="draft")
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (Index("ix_short_stories_candidate", "candidate_id", "version"),)


class ShortPlatformProfile(Base):
    """Versioned, editable platform specification (configuration data)."""

    __tablename__ = "short_platform_profiles"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    platform_key: Mapped[str] = mapped_column(String(60), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    spec: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    documentation_url: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    last_verified: Mapped[date | None] = mapped_column(Date, nullable=True)
    spec_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    is_builtin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    warnings: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )


class ShortClip(Base):
    """A produced short-form clip (story + variants + assets + approvals)."""

    __tablename__ = "short_clips"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    short_project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("short_projects.id", ondelete="CASCADE"), nullable=False
    )
    candidate_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("short_candidates.id", ondelete="CASCADE"), nullable=False
    )
    story_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("short_clip_stories.id", ondelete="SET NULL"), nullable=True
    )
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="draft")
    duration_seconds: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    integrity_status: Mapped[str] = mapped_column(String(40), nullable=False, default="pending")
    package: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (Index("ix_short_clips_project_status", "short_project_id", "status"),)


class ShortPlatformVariant(Base):
    """One platform's version of a clip: composition, metadata, render state."""

    __tablename__ = "short_variants"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    clip_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("short_clips.id", ondelete="CASCADE"), nullable=False
    )
    platform_key: Mapped[str] = mapped_column(String(60), nullable=False)
    composition: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    caption_style: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    shared_master_group: Mapped[str | None] = mapped_column(String(80), nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="planned")
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )

    __table_args__ = (Index("ix_short_variants_clip_platform", "clip_id", "platform_key"),)


class ShortClipAsset(Base):
    """Stored deliverable file for a clip/variant (storage key, never a path)."""

    __tablename__ = "short_clip_assets"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    clip_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("short_clips.id", ondelete="CASCADE"), nullable=False
    )
    variant_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("short_variants.id", ondelete="CASCADE"), nullable=True
    )
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    platform_key: Mapped[str | None] = mapped_column(String(60), nullable=True)
    storage_key: Mapped[str] = mapped_column(String(500), nullable=False)
    content_type: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    validated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    validation: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )

    __table_args__ = (Index("ix_short_assets_clip_kind", "clip_id", "kind"),)


class ShortCaptionSegment(Base):
    """Caption/subtitle cue anchored in frames (source = real alignment data)."""

    __tablename__ = "short_caption_segments"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    clip_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("short_clips.id", ondelete="CASCADE"), nullable=False
    )
    variant_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("short_variants.id", ondelete="CASCADE"), nullable=True
    )
    start_frame: Mapped[int] = mapped_column(Integer, nullable=False)
    end_frame: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    speaker: Mapped[str | None] = mapped_column(String(120), nullable=True)
    emphasis: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    order_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    source: Mapped[str] = mapped_column(String(40), nullable=False, default="alignment")
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )

    __table_args__ = (Index("ix_short_captions_clip_frames", "clip_id", "start_frame"),)


class ShortRenderJob(Base):
    """Leased short-form render job (preview / final / cover)."""

    __tablename__ = "short_render_jobs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    short_project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("short_projects.id", ondelete="CASCADE"), nullable=False
    )
    clip_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("short_clips.id", ondelete="CASCADE"), nullable=True
    )
    variant_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("short_variants.id", ondelete="SET NULL"), nullable=True
    )
    job_type: Mapped[str] = mapped_column(String(40), nullable=False, default="final")
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="queued")
    progress: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=2)
    available_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )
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
        DateTime, nullable=False, server_default=func.now()
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (
        Index("ix_short_render_jobs_claim", "status", "available_at", "lease_until"),
        Index("ix_short_render_jobs_project_created", "short_project_id", "created_at"),
    )


class ShortQaReport(Base):
    """Automated or human QA report for one clip."""

    __tablename__ = "short_qa_reports"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    clip_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("short_clips.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="pending")
    score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    checks: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    reviewer_type: Mapped[str] = mapped_column(String(40), nullable=False, default="automated")
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )

    __table_args__ = (Index("ix_short_qa_clip_created", "clip_id", "created_at"),)


class ShortQcFinding(Base):
    """Individual QA/integrity/rights finding (agent- or human-raised)."""

    __tablename__ = "short_qc_findings"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    clip_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("short_clips.id", ondelete="CASCADE"), nullable=False
    )
    qa_report_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("short_qa_reports.id", ondelete="SET NULL"), nullable=True
    )
    severity: Mapped[str] = mapped_column(String(20), nullable=False, default="warning")
    category: Mapped[str] = mapped_column(String(60), nullable=False, default="other")
    code: Mapped[str] = mapped_column(String(80), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="open")
    finding_type: Mapped[str] = mapped_column(String(30), nullable=False, default="agent")
    raised_by: Mapped[str] = mapped_column(String(120), nullable=False, default="system")
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (Index("ix_short_findings_clip_status", "clip_id", "status"),)


class ShortApproval(Base):
    """Explicit human approval decision for a short-form clip."""

    __tablename__ = "short_approvals"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    clip_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("short_clips.id", ondelete="CASCADE"), nullable=False
    )
    action: Mapped[str] = mapped_column(String(40), nullable=False)
    reviewer_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    checks: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )

    __table_args__ = (Index("ix_short_approvals_clip_created", "clip_id", "created_at"),)


class ShortRightsAssessment(Base):
    """Rights/attribution assessment for a clip across source assets."""

    __tablename__ = "short_rights_assessments"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    clip_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("short_clips.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="pending")
    sources: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    platform_flags: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )


class ShortRevision(Base):
    """Content revision history for candidates, stories, clips and metadata."""

    __tablename__ = "short_revisions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    short_project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("short_projects.id", ondelete="CASCADE"), nullable=False
    )
    clip_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("short_clips.id", ondelete="SET NULL"), nullable=True
    )
    candidate_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("short_candidates.id", ondelete="SET NULL"), nullable=True
    )
    kind: Mapped[str] = mapped_column(String(60), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    author: Mapped[str] = mapped_column(String(120), nullable=False, default="system")
    details: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )

    __table_args__ = (
        Index("ix_short_revisions_project_created", "short_project_id", "created_at"),
    )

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


class AudioProject(Base):
    __tablename__ = "audio_projects"
    __table_args__ = (
        UniqueConstraint("script_version_id", name="uq_audio_project_script_version"),
        Index("ix_audio_projects_status_updated", "status", "updated_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    script_project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("script_projects.id", ondelete="RESTRICT"), nullable=False
    )
    script_version_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("script_versions.id", ondelete="RESTRICT"), nullable=False
    )
    visual_project_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("visual_projects.id", ondelete="SET NULL"), nullable=True
    )
    owner_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="draft")
    active_style_version_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), nullable=True
    )
    selected_voice_profile_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), nullable=True
    )
    master_asset_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    settings: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    project_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    mix_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    timeline_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_project_cost_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    mix_requested_by: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    mix_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    mix_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    mix_completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    human_approved_by: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    human_approved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    narrations: Mapped[list[AudioNarration]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    timeline_entries: Mapped[list[AudioTimelineEntry]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    cues: Mapped[list[AudioCue]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    assets: Mapped[list[AudioAsset]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    voice_profiles: Mapped[list[AudioVoiceProfile]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    stems: Mapped[list[AudioStem]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )


class AudioStyleVersion(Base):
    __tablename__ = "audio_style_versions"
    __table_args__ = (
        UniqueConstraint("audio_project_id", "version_number", name="uq_audio_style_version"),
        Index("ix_audio_style_versions_project_created", "audio_project_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    audio_project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("audio_projects.id", ondelete="CASCADE"), nullable=False
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="draft")
    style_bible: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    revision_note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    style_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AudioVoiceProfile(Base):
    __tablename__ = "audio_voice_profiles"
    __table_args__ = (
        UniqueConstraint("audio_project_id", "version_number", name="uq_audio_voice_version"),
        Index("ix_audio_voice_profiles_project_status", "audio_project_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    audio_project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("audio_projects.id", ondelete="CASCADE"), nullable=False
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="active")
    provider: Mapped[str] = mapped_column(String(48), nullable=False)
    voice_id: Mapped[str] = mapped_column(String(240), nullable=False)
    model_id: Mapped[str] = mapped_column(String(180), nullable=False)
    name: Mapped[str] = mapped_column(String(240), nullable=False, default="")
    language: Mapped[str] = mapped_column(String(48), nullable=False, default="en")
    accent: Mapped[str] = mapped_column(String(120), nullable=False, default="unspecified")
    age_range: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    gender_description: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    direction: Mapped[str] = mapped_column(Text, nullable=False, default="")
    provenance: Mapped[str] = mapped_column(String(100), nullable=False, default="provider_voice")
    rights_status: Mapped[str] = mapped_column(String(40), nullable=False, default="unverified")
    consent_documented: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    likeness_rights_documented: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    rights_details: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    voice_parameters: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    intended_platforms: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    is_cloned: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    license_plan: Mapped[str] = mapped_column(String(160), nullable=False, default="unknown")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    project: Mapped[AudioProject] = relationship(back_populates="voice_profiles")


class AudioAsset(Base):
    __tablename__ = "audio_assets"
    __table_args__ = (
        UniqueConstraint("audio_project_id", "storage_key", name="uq_audio_asset_storage_key"),
        Index(
            "ix_audio_assets_project_type_created", "audio_project_id", "asset_type", "created_at"
        ),
        Index("ix_audio_assets_rights_status", "audio_project_id", "rights_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    audio_project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("audio_projects.id", ondelete="CASCADE"), nullable=False
    )
    job_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    asset_type: Mapped[str] = mapped_column(String(40), nullable=False)
    source: Mapped[str] = mapped_column(String(40), nullable=False, default="generated")
    provider: Mapped[str | None] = mapped_column(String(48), nullable=True)
    model_id: Mapped[str | None] = mapped_column(String(180), nullable=True)
    voice_id: Mapped[str | None] = mapped_column(String(240), nullable=True)
    content_type: Mapped[str] = mapped_column(String(120), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(800), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    sample_rate: Mapped[int | None] = mapped_column(Integer, nullable=True)
    channel_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    bit_depth: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rights_status: Mapped[str] = mapped_column(String(40), nullable=False, default="unverified")
    provenance: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="staging")
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    project: Mapped[AudioProject] = relationship(back_populates="assets")
    timeline_entries: Mapped[list[AudioTimelineEntry]] = relationship(back_populates="audio_asset")


class AudioNarration(Base):
    __tablename__ = "audio_narrations"
    __table_args__ = (
        UniqueConstraint(
            "audio_project_id", "source_narration_block_id", name="uq_audio_narration_source"
        ),
        Index("ix_audio_narrations_project_order", "audio_project_id", "sequence_order"),
        Index("ix_audio_narrations_project_status", "audio_project_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    audio_project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("audio_projects.id", ondelete="CASCADE"), nullable=False
    )
    source_narration_block_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("script_narration_blocks.id", ondelete="RESTRICT"),
        nullable=False,
    )
    chapter_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("script_chapters.id", ondelete="RESTRICT"), nullable=False
    )
    chapter_number: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    block_number: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    scene_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("script_scenes.id", ondelete="SET NULL"), nullable=True
    )
    text: Mapped[str] = mapped_column(Text, nullable=False)
    delivery_notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    prepared_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    source_asset_ids: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    sequence_order: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    generation_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    generated_asset_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("audio_assets.id", ondelete="SET NULL"), nullable=True
    )
    approved_asset_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("audio_assets.id", ondelete="SET NULL"), nullable=True
    )
    voice_profile_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("audio_voice_profiles.id", ondelete="SET NULL"),
        nullable=True,
    )
    provider: Mapped[str | None] = mapped_column(String(48), nullable=True)
    model_id: Mapped[str | None] = mapped_column(String(180), nullable=True)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    alignment_data: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    preparation_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    generation_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    last_error_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    project: Mapped[AudioProject] = relationship(back_populates="narrations")
    generated_asset: Mapped[AudioAsset | None] = relationship(foreign_keys=[generated_asset_id])
    approved_asset: Mapped[AudioAsset | None] = relationship(foreign_keys=[approved_asset_id])


class AudioCue(Base):
    __tablename__ = "audio_cues"
    __table_args__ = (
        UniqueConstraint("audio_project_id", "cue_key", name="uq_audio_cue_key"),
        Index("ix_audio_cues_project_type_start", "audio_project_id", "cue_type", "start_seconds"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    audio_project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("audio_projects.id", ondelete="CASCADE"), nullable=False
    )
    cue_key: Mapped[str] = mapped_column(String(140), nullable=False)
    scene_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("script_scenes.id", ondelete="SET NULL"), nullable=True
    )
    cue_type: Mapped[str] = mapped_column(String(24), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    start_seconds: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    duration_seconds: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    provider: Mapped[str | None] = mapped_column(String(48), nullable=True)
    generated_asset_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("audio_assets.id", ondelete="SET NULL"), nullable=True
    )
    approved_asset_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("audio_assets.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="draft")
    generation_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    last_error_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    project: Mapped[AudioProject] = relationship(back_populates="cues")


class AudioTimelineEntry(Base):
    __tablename__ = "audio_timeline_entries"
    __table_args__ = (
        Index("ix_audio_timeline_project_start", "audio_project_id", "start_seconds"),
        Index("ix_audio_timeline_asset", "audio_asset_id"),
        Index("ix_audio_timeline_track_position", "audio_project_id", "track_type", "position"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    audio_project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("audio_projects.id", ondelete="CASCADE"), nullable=False
    )
    audio_asset_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("audio_assets.id", ondelete="RESTRICT"), nullable=False
    )
    narration_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("audio_narrations.id", ondelete="SET NULL"), nullable=True
    )
    cue_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("audio_cues.id", ondelete="SET NULL"), nullable=True
    )
    track_type: Mapped[str] = mapped_column(String(24), nullable=False)
    start_seconds: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    end_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    gain_db: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    pan: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    fade_in_seconds: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    fade_out_seconds: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="active")
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    project: Mapped[AudioProject] = relationship(back_populates="timeline_entries")
    audio_asset: Mapped[AudioAsset] = relationship(back_populates="timeline_entries")


class AudioStem(Base):
    __tablename__ = "audio_stems"
    __table_args__ = (Index("ix_audio_stems_project_track", "audio_project_id", "track_type"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    audio_project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("audio_projects.id", ondelete="CASCADE"), nullable=False
    )
    audio_asset_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("audio_assets.id", ondelete="RESTRICT"), nullable=False
    )
    track_type: Mapped[str] = mapped_column(String(32), nullable=False)
    label: Mapped[str] = mapped_column(String(240), nullable=False)
    format: Mapped[str] = mapped_column(String(24), nullable=False)
    sample_rate: Mapped[int] = mapped_column(Integer, nullable=False)
    bit_depth: Mapped[int] = mapped_column(Integer, nullable=False)
    channel_count: Mapped[int] = mapped_column(Integer, nullable=False)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    editable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    project: Mapped[AudioProject] = relationship(back_populates="stems")


class AudioJob(Base):
    __tablename__ = "audio_jobs"
    __table_args__ = (
        Index("ix_audio_jobs_claim", "status", "scheduled_at", "locked_until"),
        Index("ix_audio_jobs_project_created", "audio_project_id", "created_at"),
        UniqueConstraint("idempotency_key", name="uq_audio_job_idempotency"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    audio_project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("audio_projects.id", ondelete="CASCADE"), nullable=False
    )
    job_type: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="queued")
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    result: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    idempotency_key: Mapped[str | None] = mapped_column(String(180), nullable=True)
    requested_by: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=2)
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    worker_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    error_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    error_message: Mapped[str | None] = mapped_column(String(500), nullable=True)
    estimated_cost_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    actual_cost_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class AudioVoiceAudition(Base):
    __tablename__ = "audio_voice_auditions"
    __table_args__ = (
        Index("ix_audio_auditions_project_created", "audio_project_id", "created_at"),
        Index("ix_audio_auditions_provider_voice", "provider", "voice_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    audio_project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("audio_projects.id", ondelete="CASCADE"), nullable=False
    )
    voice_profile_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("audio_voice_profiles.id", ondelete="SET NULL"),
        nullable=True,
    )
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("audio_jobs.id", ondelete="SET NULL"), nullable=True
    )
    asset_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("audio_assets.id", ondelete="SET NULL"), nullable=True
    )
    provider: Mapped[str] = mapped_column(String(48), nullable=False)
    voice_id: Mapped[str] = mapped_column(String(240), nullable=False)
    model_id: Mapped[str] = mapped_column(String(180), nullable=False)
    language: Mapped[str] = mapped_column(String(48), nullable=False, default="en")
    accent: Mapped[str] = mapped_column(String(120), nullable=False, default="unspecified")
    passage_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="queued")
    preview_duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AudioRightsRecord(Base):
    __tablename__ = "audio_rights_records"
    __table_args__ = (
        Index(
            "ix_audio_rights_project_scope", "audio_project_id", "asset_type", "use_type", "status"
        ),
        Index("ix_audio_rights_asset", "asset_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    audio_project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("audio_projects.id", ondelete="CASCADE"), nullable=False
    )
    asset_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("audio_assets.id", ondelete="SET NULL"), nullable=True
    )
    voice_profile_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("audio_voice_profiles.id", ondelete="SET NULL"),
        nullable=True,
    )
    asset_type: Mapped[str] = mapped_column(String(40), nullable=False, default="all_audio")
    use_type: Mapped[str] = mapped_column(String(40), nullable=False, default="all_audio")
    rights_holder: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    license_name: Mapped[str] = mapped_column(String(255), nullable=False, default="unknown")
    evidence_reference: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    source_url: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    terms: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending")
    effective_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    verification_notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class AudioPronunciation(Base):
    __tablename__ = "audio_pronunciations"
    __table_args__ = (
        UniqueConstraint(
            "audio_project_id", "term_normalized", "language", name="uq_audio_pronunciation_term"
        ),
        Index("ix_audio_pronunciations_project_approved", "audio_project_id", "approved"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    audio_project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("audio_projects.id", ondelete="CASCADE"), nullable=False
    )
    term: Mapped[str] = mapped_column(String(300), nullable=False)
    term_normalized: Mapped[str] = mapped_column(String(300), nullable=False)
    pronunciation: Mapped[str] = mapped_column(String(500), nullable=False)
    phonetic_spelling: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    ipa: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    language: Mapped[str] = mapped_column(String(48), nullable=False, default="en")
    notes: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    approved: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class AudioAlignmentRecord(Base):
    __tablename__ = "audio_alignment_records"
    __table_args__ = (Index("ix_audio_alignment_narration_created", "narration_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    audio_project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("audio_projects.id", ondelete="CASCADE"), nullable=False
    )
    narration_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("audio_narrations.id", ondelete="CASCADE"), nullable=False
    )
    asset_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("audio_assets.id", ondelete="CASCADE"), nullable=False
    )
    engine: Mapped[str] = mapped_column(String(64), nullable=False)
    granularity: Mapped[str] = mapped_column(String(24), nullable=False, default="word")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="completed")
    transcript_match: Mapped[str] = mapped_column(String(32), nullable=False, default="unverified")
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    word_alignments: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    transcript_diff: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class AudioMixSession(Base):
    __tablename__ = "audio_mix_sessions"
    __table_args__ = (Index("ix_audio_mix_project_created", "audio_project_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    audio_project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("audio_projects.id", ondelete="CASCADE"), nullable=False
    )
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("audio_jobs.id", ondelete="SET NULL"), nullable=True
    )
    output_asset_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("audio_assets.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="queued")
    config: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    report: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    stem_asset_ids: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AudioQualityReview(Base):
    __tablename__ = "audio_quality_reviews"
    __table_args__ = (Index("ix_audio_quality_project_created", "audio_project_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    audio_project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("audio_projects.id", ondelete="CASCADE"), nullable=False
    )
    job_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    review_type: Mapped[str] = mapped_column(
        String(40), nullable=False, default="automated_preflight"
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending_review")
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    findings: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    checks: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    measurements: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class AudioAgentRun(Base):
    __tablename__ = "audio_agent_runs"
    __table_args__ = (
        Index("ix_audio_agent_runs_project_created", "audio_project_id", "created_at"),
        Index(
            "ix_audio_agent_runs_project_agent_status", "audio_project_id", "agent_name", "status"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    audio_project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("audio_projects.id", ondelete="CASCADE"), nullable=False
    )
    job_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    agent_name: Mapped[str] = mapped_column(String(64), nullable=False)
    agent_version: Mapped[str] = mapped_column(String(80), nullable=False, default="1.0.0")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="completed")
    input_summary: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    output_summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    provider: Mapped[str | None] = mapped_column(String(48), nullable=True)
    model_id: Mapped[str | None] = mapped_column(String(180), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class AudioCostRecord(Base):
    __tablename__ = "audio_cost_records"
    __table_args__ = (Index("ix_audio_cost_project_created", "audio_project_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    audio_project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("audio_projects.id", ondelete="CASCADE"), nullable=False
    )
    job_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    asset_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("audio_assets.id", ondelete="SET NULL"), nullable=True
    )
    provider: Mapped[str] = mapped_column(String(48), nullable=False)
    model_id: Mapped[str] = mapped_column(String(180), nullable=False, default="")
    request_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    character_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    estimated_cost_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    actual_cost_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    cost_source: Mapped[str] = mapped_column(String(40), nullable=False, default="not_reported")
    provider_usage: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class AudioApprovalEvent(Base):
    __tablename__ = "audio_approval_events"
    __table_args__ = (Index("ix_audio_approval_project_created", "audio_project_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    audio_project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("audio_projects.id", ondelete="CASCADE"), nullable=False
    )
    asset_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("audio_assets.id", ondelete="SET NULL"), nullable=True
    )
    checkpoint: Mapped[str] = mapped_column(String(48), nullable=False)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    actor: Mapped[str] = mapped_column(String(80), nullable=False, default="human_admin")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class AudioProviderHealth(Base):
    __tablename__ = "audio_provider_health"
    __table_args__ = (
        UniqueConstraint("provider", "capability", name="uq_audio_provider_capability"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    provider: Mapped[str] = mapped_column(String(48), nullable=False)
    capability: Mapped[str] = mapped_column(String(32), nullable=False)
    configured: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="not_configured")
    model_id: Mapped[str] = mapped_column(String(180), nullable=False, default="")
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error_category: Mapped[str | None] = mapped_column(String(80), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class HouseVoice(Base):
    """The channel's own narrator voice, reused by every audio project and niche.

    A recorded sample of the owner's voice is stored with a consent attestation. When a
    cloning provider is configured, the provider voice ID is kept so narration can be
    synthesized in that voice; otherwise the owner records narration takes directly.
    """

    __tablename__ = "audio_house_voices"
    __table_args__ = (Index("ix_audio_house_voices_status", "status", "updated_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(240), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    provider: Mapped[str] = mapped_column(String(80), nullable=False, default="self_recorded")
    provider_voice_id: Mapped[str | None] = mapped_column(String(240), nullable=True)
    sample_storage_key: Mapped[str | None] = mapped_column(String(500), nullable=True)
    sample_content_type: Mapped[str | None] = mapped_column(String(120), nullable=True)
    sample_duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    language: Mapped[str] = mapped_column(String(48), nullable=False, default="en")
    consent_statement: Mapped[str] = mapped_column(Text, nullable=False, default="")
    consent_attested_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    clone_status: Mapped[str] = mapped_column(String(40), nullable=False, default="not_requested")
    clone_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)

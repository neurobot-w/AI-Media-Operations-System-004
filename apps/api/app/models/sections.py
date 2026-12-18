"""Section-by-section documentary production.

A production cuts an approved script into fixed windows (20 s by default). Each
section is produced as a complete audiovisual unit, checked, and shown to a person;
the next section starts only after the one before it is approved and locked.

Logical record -> where it lives:

* DocumentaryCreativeBrief      -> ``SectionProduction.creative_brief``
* SectionProductionJob          -> ``ProductionSection`` (leased like a job)
* SectionStoryboard/SectionShot -> ``SectionVersion.storyboard`` (shots inside)
* SectionAssetRequirement/Selection -> ``SectionVersion.assets`` + ``MediaAssetRecord``
* GeneratedScene                -> ``MediaAssetRecord`` with ``asset_type`` generated/map/3d
* SectionAudioCue               -> ``SectionVersion.audio_cues``
* SectionContinuitySnapshot     -> ``SectionVersion.continuity``
* SectionPreview                -> ``SectionVersion.preview_key`` (+ stems)
* SectionApproval/SectionRevision -> ``SectionEvent`` rows and new ``SectionVersion`` rows
* MediaAsset/Source/Licence/Usage/Verification -> ``MediaAssetRecord``
"""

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
from sqlalchemy.orm import Mapped, mapped_column

from app.models.foundation import Base


def utc_now() -> datetime:
    return datetime.now(UTC)


class SectionProduction(Base):
    """One documentary being produced section by section."""

    __tablename__ = "section_productions"
    __table_args__ = (Index("ix_section_productions_created", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    script_project_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    script_version_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    style_profile_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="in_production")
    section_seconds: Mapped[float] = mapped_column(Float, nullable=False, default=20.0)
    fps: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    width: Mapped[int] = mapped_column(Integer, nullable=False, default=1280)
    height: Mapped[int] = mapped_column(Integer, nullable=False, default=720)
    # The script as ordered sentences: [{index, text, chapter, scene, ...}]
    script: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    creative_brief: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    voice: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    rights_policy: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    # Spoken sentences laid end to end: [{index, start, end, key, words}]
    narration_timeline: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    music_plan: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    memory: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    final_key: Mapped[str | None] = mapped_column(String(500), nullable=True)
    final_report: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    final_approved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Titles, thumbnails and caption files offered once the film is compiled.
    package: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    # The finished film as the Short-Form and Publishing studios know it.
    video_project_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    error_message: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class ProductionSection(Base):
    """One window of the documentary and its place in the production state machine."""

    __tablename__ = "production_sections"
    __table_args__ = (
        UniqueConstraint("production_id", "index", name="uq_production_section_index"),
        Index("ix_production_sections_claim", "status", "available_at", "lease_until"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    production_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("section_productions.id", ondelete="CASCADE"), nullable=False
    )
    index: Mapped[int] = mapped_column(Integer, nullable=False)
    start_frame: Mapped[int] = mapped_column(Integer, nullable=False)
    end_frame: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="planned")
    stage: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    progress: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    current_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    approved_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    locked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_last: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    pending_instructions: Mapped[str] = mapped_column(Text, nullable=False, default="")
    continuity_stale: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    locked_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_category: Mapped[str | None] = mapped_column(String(80), nullable=True)
    error_message: Mapped[str | None] = mapped_column(String(800), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class SectionVersion(Base):
    """Everything needed to reproduce one rendered version of a section."""

    __tablename__ = "section_versions"
    __table_args__ = (UniqueConstraint("section_id", "version", name="uq_section_version"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    section_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("production_sections.id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="rendered")
    instructions: Mapped[str] = mapped_column(Text, nullable=False, default="")
    storyboard: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    assets: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    audio_cues: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    quality: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    continuity: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    continuity_in: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    renderer: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    preview_key: Mapped[str | None] = mapped_column(String(500), nullable=True)
    stems: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class SectionEvent(Base):
    """Approvals, revision requests and other decisions, in order."""

    __tablename__ = "section_events"
    __table_args__ = (Index("ix_section_events_section", "section_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    production_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("section_productions.id", ondelete="CASCADE"), nullable=False
    )
    section_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    action: Mapped[str] = mapped_column(String(40), nullable=False)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    actor: Mapped[str] = mapped_column(String(120), nullable=False, default="user")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class MediaAssetRecord(Base):
    """Provenance, licence and verification for every asset a section uses."""

    __tablename__ = "media_asset_records"
    __table_args__ = (
        Index("ix_media_asset_records_production", "production_id", "section_index"),
        Index("ix_media_asset_records_sha", "sha256"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    production_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("section_productions.id", ondelete="CASCADE"), nullable=False
    )
    section_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    shot_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    asset_type: Mapped[str] = mapped_column(String(32), nullable=False, default="other")
    media_kind: Mapped[str] = mapped_column(String(24), nullable=False, default="image")
    provider: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    title: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    creator: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    source_url: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    file_url: Mapped[str] = mapped_column(String(1500), nullable=False, default="")
    licence_name: Mapped[str] = mapped_column(String(160), nullable=False, default="")
    licence_url: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    attribution: Mapped[str] = mapped_column(Text, nullable=False, default="")
    commercial_use: Mapped[str] = mapped_column(String(24), nullable=False, default="unknown")
    rights_status: Mapped[str] = mapped_column(String(40), nullable=False, default="unknown")
    verification_status: Mapped[str] = mapped_column(
        String(40), nullable=False, default="unverified"
    )
    verification_notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    relevance: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    storage_key: Mapped[str | None] = mapped_column(String(500), nullable=True)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    content_type: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    selected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    rejected_reason: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    query: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    downloaded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class ProductionMaterial(Base):
    """A picture or clip a person added, with what the system understood it to show."""

    __tablename__ = "production_materials"
    __table_args__ = (Index("ix_production_materials_production", "production_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    production_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("section_productions.id", ondelete="CASCADE"), nullable=False
    )
    # The section being edited when it was added (the system may place it elsewhere).
    section_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    filename: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    media_kind: Mapped[str] = mapped_column(String(24), nullable=False, default="image")
    content_type: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    storage_key: Mapped[str] = mapped_column(String(500), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    # What the person said about it: what it shows, and their right to use it.
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    rights_statement: Mapped[str] = mapped_column(Text, nullable=False, default="")
    credit: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="analysing")
    # {kind, text_on_screen, speech, describes, methods, missing}
    understanding: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    # {decision, sentence, section, score, reason, ranked[]}
    placement: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    error_message: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

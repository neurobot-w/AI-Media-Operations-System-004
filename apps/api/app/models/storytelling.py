from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    DateTime,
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


class ScriptProject(Base):
    __tablename__ = "script_projects"
    __table_args__ = (
        UniqueConstraint("proposal_id", name="uq_script_projects_proposal"),
        Index("ix_script_projects_status_updated", "status", "updated_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    proposal_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("documentary_proposals.id", ondelete="RESTRICT"),
        nullable=False,
    )
    research_dossier_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("research_dossiers.id", ondelete="RESTRICT"),
        nullable=False,
    )
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="draft")
    current_node: Mapped[str | None] = mapped_column(String(80), nullable=True)
    progress: Mapped[float] = mapped_column(nullable=False, default=0.0)
    config: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    research_cutoff_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    active_run_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    active_version_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    integrity_status: Mapped[str] = mapped_column(String(48), nullable=False, default="not_run")
    error_summary: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class ScriptRun(Base):
    __tablename__ = "script_runs"
    __table_args__ = (
        Index("ix_script_runs_project_created", "project_id", "created_at"),
        Index("ix_script_runs_status_created", "status", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("script_projects.id", ondelete="CASCADE"), nullable=False
    )
    run_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued")
    current_node: Mapped[str | None] = mapped_column(String(80), nullable=True)
    progress: Mapped[float] = mapped_column(nullable=False, default=0.0)
    stage_status: Mapped[dict[str, str]] = mapped_column(JSON, nullable=False, default=dict)
    state_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    model_call_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_summary: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ScriptAgentRun(Base):
    __tablename__ = "script_agent_runs"
    __table_args__ = (
        Index("ix_script_agent_runs_run_agent", "run_id", "agent_name"),
        Index("ix_script_agent_runs_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("script_runs.id", ondelete="CASCADE"), nullable=False
    )
    agent_name: Mapped[str] = mapped_column(String(60), nullable=False)
    subtask: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="queued")
    analysis_method: Mapped[str] = mapped_column(String(24), nullable=False, default="rules")
    prompt_version: Mapped[str] = mapped_column(String(40), nullable=False, default="phase4-v1")
    provider: Mapped[str | None] = mapped_column(String(24), nullable=True)
    model: Mapped[str | None] = mapped_column(String(160), nullable=True)
    output: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    warning_codes: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ScriptVersion(Base):
    __tablename__ = "script_versions"
    __table_args__ = (
        UniqueConstraint("project_id", "version_number", name="uq_script_version_number"),
        Index("ix_script_versions_project_created", "project_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("script_projects.id", ondelete="CASCADE"), nullable=False
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="draft")
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    central_question: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    narrative_approach: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    intended_runtime_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=15)
    word_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    estimated_runtime_minutes: Mapped[float] = mapped_column(nullable=False, default=0.0)
    narrative_brief: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    architecture: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    retention_blueprint: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    integrity_report: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    revision_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ScriptChapter(Base):
    __tablename__ = "script_chapters"
    __table_args__ = (
        UniqueConstraint("version_id", "chapter_key", name="uq_script_chapter_key"),
        UniqueConstraint("version_id", "order_index", name="uq_script_chapter_order"),
        Index("ix_script_chapters_version_order", "version_id", "order_index"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    version_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("script_versions.id", ondelete="CASCADE"), nullable=False
    )
    chapter_key: Mapped[str] = mapped_column(String(80), nullable=False)
    order_index: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    purpose: Mapped[str] = mapped_column(Text, nullable=False, default="")
    opening_question: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    ending: Mapped[str] = mapped_column(Text, nullable=False, default="")
    estimated_duration_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    word_allocation: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    scene_ids: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)


class NarrationBlock(Base):
    __tablename__ = "script_narration_blocks"
    __table_args__ = (
        UniqueConstraint("chapter_id", "block_key", name="uq_script_narration_block_key"),
        UniqueConstraint("chapter_id", "order_index", name="uq_script_narration_block_order"),
        Index("ix_script_narration_blocks_chapter_order", "chapter_id", "order_index"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    chapter_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("script_chapters.id", ondelete="CASCADE"), nullable=False
    )
    block_key: Mapped[str] = mapped_column(String(100), nullable=False)
    order_index: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    delivery_notes: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    scene_ids: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    word_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class ScriptClaimReference(Base):
    __tablename__ = "script_claim_references"
    __table_args__ = (
        Index("ix_script_claim_references_version_claim", "version_id", "claim_id"),
        Index("ix_script_claim_references_block", "narration_block_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    version_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("script_versions.id", ondelete="CASCADE"), nullable=False
    )
    claim_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("research_claims.id", ondelete="RESTRICT"), nullable=False
    )
    chapter_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("script_chapters.id", ondelete="CASCADE"), nullable=True
    )
    narration_block_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("script_narration_blocks.id", ondelete="CASCADE"),
        nullable=True,
    )
    relationship: Mapped[str] = mapped_column(String(32), nullable=False, default="supports")
    qualification: Mapped[str] = mapped_column(Text, nullable=False, default="")


class ScriptScene(Base):
    __tablename__ = "script_scenes"
    __table_args__ = (
        UniqueConstraint("version_id", "scene_key", name="uq_script_scene_key"),
        UniqueConstraint("chapter_id", "order_index", name="uq_script_scene_order"),
        Index("ix_script_scenes_version_order", "version_id", "order_index"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    version_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("script_versions.id", ondelete="CASCADE"), nullable=False
    )
    chapter_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("script_chapters.id", ondelete="CASCADE"), nullable=False
    )
    scene_key: Mapped[str] = mapped_column(String(100), nullable=False)
    order_index: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    narration_block_ids: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    visual_intention: Mapped[str] = mapped_column(Text, nullable=False)
    visual_category: Mapped[str] = mapped_column(String(64), nullable=False)
    estimated_duration_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    claim_ids: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    factual_constraints: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    animation_opportunities: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    transition: Mapped[str] = mapped_column(Text, nullable=False, default="")


class ScriptEditorialReview(Base):
    __tablename__ = "script_editorial_reviews"
    __table_args__ = (Index("ix_script_editorial_reviews_version", "version_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    version_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("script_versions.id", ondelete="CASCADE"), nullable=False
    )
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    analysis_method: Mapped[str] = mapped_column(String(24), nullable=False, default="rules")
    issues: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class ScriptApprovalEvent(Base):
    __tablename__ = "script_approval_events"
    __table_args__ = (
        Index("ix_script_approval_events_project_created", "project_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("script_projects.id", ondelete="CASCADE"), nullable=False
    )
    version_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("script_versions.id", ondelete="SET NULL"), nullable=True
    )
    checkpoint: Mapped[str] = mapped_column(String(32), nullable=False)
    action: Mapped[str] = mapped_column(String(40), nullable=False)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class ScriptSupplementalResearchRequest(Base):
    __tablename__ = "script_supplemental_research_requests"
    __table_args__ = (
        Index("ix_script_research_requests_project_status", "project_id", "status"),
        Index("ix_script_research_requests_dossier", "dossier_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("script_projects.id", ondelete="CASCADE"), nullable=False
    )
    dossier_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("research_dossiers.id", ondelete="RESTRICT"), nullable=False
    )
    version_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("script_versions.id", ondelete="SET NULL"), nullable=True
    )
    claim_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("research_claims.id", ondelete="SET NULL"), nullable=True
    )
    chapter_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    request_text: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="open")
    resolution_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    related_claim_ids: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

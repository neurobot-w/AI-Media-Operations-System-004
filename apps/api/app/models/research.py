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


class ResearchDossier(Base):
    __tablename__ = "research_dossiers"
    __table_args__ = (
        UniqueConstraint("proposal_id", name="uq_research_dossier_proposal"),
        Index("ix_research_dossiers_status_updated", "status", "updated_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    proposal_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("documentary_proposals.id", ondelete="CASCADE"),
        nullable=False,
    )
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued")
    connector_selection: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    allow_model_processing: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    latest_run_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    current_node: Mapped[str | None] = mapped_column(String(80), nullable=True)
    progress: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    readiness: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    gaps: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    cost_controls: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_outcome: Mapped[str | None] = mapped_column(String(40), nullable=True)
    sensitive_handling_acknowledged: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class ResearchRun(Base):
    __tablename__ = "research_runs"
    __table_args__ = (
        Index("ix_research_runs_dossier_created", "dossier_id", "created_at"),
        Index("ix_research_runs_status_created", "status", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    dossier_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("research_dossiers.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued")
    current_node: Mapped[str | None] = mapped_column(String(80), nullable=True)
    progress: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    stage_status: Mapped[dict[str, str]] = mapped_column(JSON, nullable=False, default=dict)
    state_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_summary: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    external_request_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    model_call_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ResearchAgentRun(Base):
    __tablename__ = "research_agent_runs"
    __table_args__ = (
        UniqueConstraint("run_id", "agent_name", name="uq_research_agent_run_name"),
        Index("ix_research_agent_runs_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("research_runs.id", ondelete="CASCADE"), nullable=False
    )
    agent_name: Mapped[str] = mapped_column(String(48), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="queued")
    analysis_method: Mapped[str] = mapped_column(String(24), nullable=False, default="rules")
    output: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    evidence_source_ids: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    warning_codes: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ResearchSource(Base):
    __tablename__ = "research_sources"
    __table_args__ = (
        UniqueConstraint("dossier_id", "source_hash", name="uq_research_source_dossier_hash"),
        Index("ix_research_sources_dossier_date", "dossier_id", "published_at"),
        Index("ix_research_sources_independence", "dossier_id", "independence_group"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    dossier_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("research_dossiers.id", ondelete="CASCADE"), nullable=False
    )
    source_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(1000), nullable=False)
    url: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    publisher: Mapped[str] = mapped_column(String(300), nullable=False, default="Unknown")
    author: Mapped[str | None] = mapped_column(String(300), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    event_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    source_type: Mapped[str] = mapped_column(String(48), nullable=False, default="unverified")
    provider: Mapped[str] = mapped_column(String(100), nullable=False, default="user_source")
    access_level: Mapped[str] = mapped_column(String(40), nullable=False, default="metadata_only")
    license_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    excerpt: Mapped[str] = mapped_column(Text, nullable=False, default="")
    content_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    independence_group: Mapped[str] = mapped_column(String(300), nullable=False)
    independence_rationale: Mapped[str] = mapped_column(String(600), nullable=False)
    independence_user_set: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    evaluation_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    evaluation: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    retrieved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class ResearchClaim(Base):
    __tablename__ = "research_claims"
    __table_args__ = (
        UniqueConstraint("dossier_id", "fingerprint", name="uq_research_claim_dossier_fingerprint"),
        Index("ix_research_claims_dossier_status", "dossier_id", "review_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    dossier_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("research_dossiers.id", ondelete="CASCADE"), nullable=False
    )
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    claim_type: Mapped[str] = mapped_column(String(40), nullable=False, default="source_assertion")
    atomicity_status: Mapped[str] = mapped_column(String(24), nullable=False, default="candidate")
    review_status: Mapped[str] = mapped_column(String(32), nullable=False, default="unreviewed")
    is_material: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    scope_note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[str] = mapped_column(String(24), nullable=False, default="agent")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class ResearchCitation(Base):
    __tablename__ = "research_citations"
    __table_args__ = (
        UniqueConstraint("source_id", "citation_hash", name="uq_research_citation_source_hash"),
        Index("ix_research_citations_dossier", "dossier_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    dossier_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("research_dossiers.id", ondelete="CASCADE"), nullable=False
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("research_sources.id", ondelete="CASCADE"), nullable=False
    )
    citation_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    reference: Mapped[str] = mapped_column(Text, nullable=False)
    locator: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    quote: Mapped[str] = mapped_column(String(1200), nullable=False)
    quote_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class ResearchClaimEvidence(Base):
    __tablename__ = "research_claim_evidence"
    __table_args__ = (
        UniqueConstraint(
            "claim_id", "source_id", "citation_id", "relationship", name="uq_claim_evidence_link"
        ),
        Index("ix_research_claim_evidence_claim", "claim_id"),
        Index("ix_research_claim_evidence_source", "source_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    claim_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("research_claims.id", ondelete="CASCADE"), nullable=False
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("research_sources.id", ondelete="CASCADE"), nullable=False
    )
    citation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("research_citations.id", ondelete="CASCADE"), nullable=False
    )
    relationship: Mapped[str] = mapped_column(String(24), nullable=False, default="context")
    confidence: Mapped[str] = mapped_column(String(16), nullable=False, default="low")
    rationale: Mapped[str] = mapped_column(Text, nullable=False, default="")
    added_by: Mapped[str] = mapped_column(String(24), nullable=False, default="agent")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class ResearchChronologyEntry(Base):
    __tablename__ = "research_chronology_entries"
    __table_args__ = (Index("ix_research_chronology_dossier_date", "dossier_id", "date_start"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    dossier_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("research_dossiers.id", ondelete="CASCADE"), nullable=False
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("research_sources.id", ondelete="CASCADE"), nullable=False
    )
    citation_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("research_citations.id", ondelete="SET NULL"), nullable=True
    )
    date_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    date_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    date_label: Mapped[str] = mapped_column(String(80), nullable=False)
    entry_type: Mapped[str] = mapped_column(String(32), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    date_basis: Mapped[str] = mapped_column(String(32), nullable=False, default="source_metadata")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class ResearchReview(Base):
    __tablename__ = "research_reviews"
    __table_args__ = (Index("ix_research_reviews_dossier_created", "dossier_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    dossier_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("research_dossiers.id", ondelete="CASCADE"), nullable=False
    )
    outcome: Mapped[str] = mapped_column(String(40), nullable=False)
    reviewer_label: Mapped[str] = mapped_column(
        String(80), nullable=False, default="admin_reviewer"
    )
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    sensitive_handling_acknowledged: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    readiness_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

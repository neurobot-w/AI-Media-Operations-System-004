"""phase3 research dossier, evidence ledger, workflow and review tables

Revision ID: 5d0a9c47f2b1
Revises: 31ec5e21c84f
Create Date: 2026-12-10 14:30:00.000000
"""

from __future__ import annotations

from typing import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "5d0a9c47f2b1"
down_revision: str | Sequence[str] | None = "31ec5e21c84f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "research_dossiers",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("proposal_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("connector_selection", sa.JSON(), nullable=False),
        sa.Column("allow_model_processing", sa.Boolean(), nullable=False),
        sa.Column("latest_run_id", sa.Uuid(), nullable=True),
        sa.Column("current_node", sa.String(length=80), nullable=True),
        sa.Column("progress", sa.Float(), nullable=False),
        sa.Column("readiness", sa.JSON(), nullable=False),
        sa.Column("gaps", sa.JSON(), nullable=False),
        sa.Column("cost_controls", sa.JSON(), nullable=False),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_outcome", sa.String(length=40), nullable=True),
        sa.Column("sensitive_handling_acknowledged", sa.Boolean(), nullable=False),
        sa.Column("review_note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["proposal_id"], ["documentary_proposals.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("proposal_id", name="uq_research_dossier_proposal"),
    )
    op.create_index(
        "ix_research_dossiers_status_updated", "research_dossiers", ["status", "updated_at"]
    )

    op.create_table(
        "research_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("dossier_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("current_node", sa.String(length=80), nullable=True),
        sa.Column("progress", sa.Float(), nullable=False),
        sa.Column("stage_status", sa.JSON(), nullable=False),
        sa.Column("state_json", sa.JSON(), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("error_summary", sa.JSON(), nullable=False),
        sa.Column("external_request_count", sa.Integer(), nullable=False),
        sa.Column("model_call_count", sa.Integer(), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=False),
        sa.Column("output_tokens", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["dossier_id"], ["research_dossiers.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_research_runs_dossier_created", "research_runs", ["dossier_id", "created_at"]
    )
    op.create_index("ix_research_runs_status_created", "research_runs", ["status", "created_at"])

    op.create_table(
        "research_agent_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("agent_name", sa.String(length=48), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("analysis_method", sa.String(length=24), nullable=False),
        sa.Column("output", sa.JSON(), nullable=False),
        sa.Column("evidence_source_ids", sa.JSON(), nullable=False),
        sa.Column("warning_codes", sa.JSON(), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=False),
        sa.Column("output_tokens", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["run_id"], ["research_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_id", "agent_name", name="uq_research_agent_run_name"),
    )
    op.create_index("ix_research_agent_runs_status", "research_agent_runs", ["status"])

    op.create_table(
        "research_sources",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("dossier_id", sa.Uuid(), nullable=False),
        sa.Column("source_hash", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=1000), nullable=False),
        sa.Column("url", sa.String(length=2000), nullable=True),
        sa.Column("publisher", sa.String(length=300), nullable=False),
        sa.Column("author", sa.String(length=300), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("event_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_type", sa.String(length=48), nullable=False),
        sa.Column("provider", sa.String(length=100), nullable=False),
        sa.Column("access_level", sa.String(length=40), nullable=False),
        sa.Column("license_name", sa.String(length=160), nullable=True),
        sa.Column("excerpt", sa.Text(), nullable=False),
        sa.Column("content_sha256", sa.String(length=64), nullable=True),
        sa.Column("independence_group", sa.String(length=300), nullable=False),
        sa.Column("independence_rationale", sa.String(length=600), nullable=False),
        sa.Column("independence_user_set", sa.Boolean(), nullable=False),
        sa.Column("evaluation_score", sa.Float(), nullable=False),
        sa.Column("evaluation", sa.JSON(), nullable=False),
        sa.Column("retrieved_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["dossier_id"], ["research_dossiers.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("dossier_id", "source_hash", name="uq_research_source_dossier_hash"),
    )
    op.create_index(
        "ix_research_sources_dossier_date", "research_sources", ["dossier_id", "published_at"]
    )
    op.create_index(
        "ix_research_sources_independence", "research_sources", ["dossier_id", "independence_group"]
    )

    op.create_table(
        "research_claims",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("dossier_id", sa.Uuid(), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("claim_type", sa.String(length=40), nullable=False),
        sa.Column("atomicity_status", sa.String(length=24), nullable=False),
        sa.Column("review_status", sa.String(length=32), nullable=False),
        sa.Column("is_material", sa.Boolean(), nullable=False),
        sa.Column("scope_note", sa.Text(), nullable=False),
        sa.Column("review_note", sa.Text(), nullable=True),
        sa.Column("created_by", sa.String(length=24), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["dossier_id"], ["research_dossiers.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "dossier_id", "fingerprint", name="uq_research_claim_dossier_fingerprint"
        ),
    )
    op.create_index(
        "ix_research_claims_dossier_status", "research_claims", ["dossier_id", "review_status"]
    )

    op.create_table(
        "research_citations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("dossier_id", sa.Uuid(), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("citation_hash", sa.String(length=64), nullable=False),
        sa.Column("reference", sa.Text(), nullable=False),
        sa.Column("locator", sa.String(length=300), nullable=False),
        sa.Column("quote", sa.String(length=1200), nullable=False),
        sa.Column("quote_verified", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["dossier_id"], ["research_dossiers.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_id"], ["research_sources.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("source_id", "citation_hash", name="uq_research_citation_source_hash"),
    )
    op.create_index("ix_research_citations_dossier", "research_citations", ["dossier_id"])

    op.create_table(
        "research_claim_evidence",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("claim_id", sa.Uuid(), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("citation_id", sa.Uuid(), nullable=False),
        sa.Column("relationship", sa.String(length=24), nullable=False),
        sa.Column("confidence", sa.String(length=16), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("added_by", sa.String(length=24), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["claim_id"], ["research_claims.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_id"], ["research_sources.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["citation_id"], ["research_citations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "claim_id", "source_id", "citation_id", "relationship", name="uq_claim_evidence_link"
        ),
    )
    op.create_index("ix_research_claim_evidence_claim", "research_claim_evidence", ["claim_id"])
    op.create_index("ix_research_claim_evidence_source", "research_claim_evidence", ["source_id"])

    op.create_table(
        "research_chronology_entries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("dossier_id", sa.Uuid(), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("citation_id", sa.Uuid(), nullable=True),
        sa.Column("date_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("date_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("date_label", sa.String(length=80), nullable=False),
        sa.Column("entry_type", sa.String(length=32), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("date_basis", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["dossier_id"], ["research_dossiers.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_id"], ["research_sources.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["citation_id"], ["research_citations.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_research_chronology_dossier_date",
        "research_chronology_entries",
        ["dossier_id", "date_start"],
    )

    op.create_table(
        "research_reviews",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("dossier_id", sa.Uuid(), nullable=False),
        sa.Column("outcome", sa.String(length=40), nullable=False),
        sa.Column("reviewer_label", sa.String(length=80), nullable=False),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column("sensitive_handling_acknowledged", sa.Boolean(), nullable=False),
        sa.Column("readiness_snapshot", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["dossier_id"], ["research_dossiers.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_research_reviews_dossier_created", "research_reviews", ["dossier_id", "created_at"]
    )

    with op.batch_alter_table("intelligence_jobs") as batch_op:
        batch_op.add_column(sa.Column("research_dossier_id", sa.Uuid(), nullable=True))
        batch_op.create_foreign_key(
            "fk_intelligence_jobs_research_dossier_id",
            "research_dossiers",
            ["research_dossier_id"],
            ["id"],
            ondelete="SET NULL",
        )
    op.create_index(
        "ix_intelligence_jobs_research_dossier",
        "intelligence_jobs",
        ["research_dossier_id", "status"],
    )


def downgrade() -> None:
    op.drop_index("ix_intelligence_jobs_research_dossier", table_name="intelligence_jobs")
    with op.batch_alter_table("intelligence_jobs") as batch_op:
        batch_op.drop_constraint("fk_intelligence_jobs_research_dossier_id", type_="foreignkey")
        batch_op.drop_column("research_dossier_id")
    op.drop_index("ix_research_reviews_dossier_created", table_name="research_reviews")
    op.drop_table("research_reviews")
    op.drop_index("ix_research_chronology_dossier_date", table_name="research_chronology_entries")
    op.drop_table("research_chronology_entries")
    op.drop_index("ix_research_claim_evidence_source", table_name="research_claim_evidence")
    op.drop_index("ix_research_claim_evidence_claim", table_name="research_claim_evidence")
    op.drop_table("research_claim_evidence")
    op.drop_index("ix_research_citations_dossier", table_name="research_citations")
    op.drop_table("research_citations")
    op.drop_index("ix_research_claims_dossier_status", table_name="research_claims")
    op.drop_table("research_claims")
    op.drop_index("ix_research_sources_independence", table_name="research_sources")
    op.drop_index("ix_research_sources_dossier_date", table_name="research_sources")
    op.drop_table("research_sources")
    op.drop_index("ix_research_agent_runs_status", table_name="research_agent_runs")
    op.drop_table("research_agent_runs")
    op.drop_index("ix_research_runs_status_created", table_name="research_runs")
    op.drop_index("ix_research_runs_dossier_created", table_name="research_runs")
    op.drop_table("research_runs")
    op.drop_index("ix_research_dossiers_status_updated", table_name="research_dossiers")
    op.drop_table("research_dossiers")

"""phase4 documentary writing, scripts, scenes, approvals and integrity

Revision ID: 7b4b6f16c94a
Revises: 5d0a9c47f2b1
Create Date: 2026-12-11 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "7b4b6f16c94a"
down_revision: str | Sequence[str] | None = "5d0a9c47f2b1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "script_projects",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("proposal_id", sa.Uuid(), nullable=False),
        sa.Column("research_dossier_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("status", sa.String(length=40), nullable=False),
        sa.Column("current_node", sa.String(length=80), nullable=True),
        sa.Column("progress", sa.Float(), nullable=False),
        sa.Column("config", sa.JSON(), nullable=False),
        sa.Column("research_cutoff_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("active_run_id", sa.Uuid(), nullable=True),
        sa.Column("active_version_id", sa.Uuid(), nullable=True),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("integrity_status", sa.String(length=48), nullable=False),
        sa.Column("error_summary", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["proposal_id"], ["documentary_proposals.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["research_dossier_id"], ["research_dossiers.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("proposal_id", name="uq_script_projects_proposal"),
    )
    op.create_index(
        "ix_script_projects_status_updated", "script_projects", ["status", "updated_at"]
    )

    op.create_table(
        "script_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("run_number", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("current_node", sa.String(length=80), nullable=True),
        sa.Column("progress", sa.Float(), nullable=False),
        sa.Column("stage_status", sa.JSON(), nullable=False),
        sa.Column("state_json", sa.JSON(), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("model_call_count", sa.Integer(), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=False),
        sa.Column("output_tokens", sa.Integer(), nullable=False),
        sa.Column("error_summary", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["project_id"], ["script_projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_script_runs_project_created", "script_runs", ["project_id", "created_at"])
    op.create_index("ix_script_runs_status_created", "script_runs", ["status", "created_at"])

    op.create_table(
        "script_agent_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("agent_name", sa.String(length=60), nullable=False),
        sa.Column("subtask", sa.String(length=100), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("analysis_method", sa.String(length=24), nullable=False),
        sa.Column("prompt_version", sa.String(length=40), nullable=False),
        sa.Column("provider", sa.String(length=24), nullable=True),
        sa.Column("model", sa.String(length=160), nullable=True),
        sa.Column("output", sa.JSON(), nullable=False),
        sa.Column("warning_codes", sa.JSON(), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=False),
        sa.Column("output_tokens", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["run_id"], ["script_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_script_agent_runs_run_agent", "script_agent_runs", ["run_id", "agent_name"])
    op.create_index("ix_script_agent_runs_status", "script_agent_runs", ["status"])

    op.create_table(
        "script_versions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("central_question", sa.String(length=1000), nullable=False),
        sa.Column("narrative_approach", sa.String(length=64), nullable=False),
        sa.Column("intended_runtime_minutes", sa.Integer(), nullable=False),
        sa.Column("word_count", sa.Integer(), nullable=False),
        sa.Column("estimated_runtime_minutes", sa.Float(), nullable=False),
        sa.Column("narrative_brief", sa.JSON(), nullable=False),
        sa.Column("architecture", sa.JSON(), nullable=False),
        sa.Column("retention_blueprint", sa.JSON(), nullable=False),
        sa.Column("integrity_report", sa.JSON(), nullable=False),
        sa.Column("revision_notes", sa.Text(), nullable=True),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["project_id"], ["script_projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "version_number", name="uq_script_version_number"),
    )
    op.create_index(
        "ix_script_versions_project_created", "script_versions", ["project_id", "created_at"]
    )

    op.create_table(
        "script_chapters",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column("chapter_key", sa.String(length=80), nullable=False),
        sa.Column("order_index", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("purpose", sa.Text(), nullable=False),
        sa.Column("opening_question", sa.String(length=1000), nullable=False),
        sa.Column("ending", sa.Text(), nullable=False),
        sa.Column("estimated_duration_seconds", sa.Integer(), nullable=False),
        sa.Column("word_allocation", sa.Integer(), nullable=False),
        sa.Column("scene_ids", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["version_id"], ["script_versions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("version_id", "chapter_key", name="uq_script_chapter_key"),
        sa.UniqueConstraint("version_id", "order_index", name="uq_script_chapter_order"),
    )
    op.create_index(
        "ix_script_chapters_version_order", "script_chapters", ["version_id", "order_index"]
    )

    op.create_table(
        "script_narration_blocks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("chapter_id", sa.Uuid(), nullable=False),
        sa.Column("block_key", sa.String(length=100), nullable=False),
        sa.Column("order_index", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("delivery_notes", sa.String(length=500), nullable=False),
        sa.Column("scene_ids", sa.JSON(), nullable=False),
        sa.Column("word_count", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["chapter_id"], ["script_chapters.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("chapter_id", "block_key", name="uq_script_narration_block_key"),
        sa.UniqueConstraint("chapter_id", "order_index", name="uq_script_narration_block_order"),
    )
    op.create_index(
        "ix_script_narration_blocks_chapter_order",
        "script_narration_blocks",
        ["chapter_id", "order_index"],
    )

    op.create_table(
        "script_claim_references",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column("claim_id", sa.Uuid(), nullable=False),
        sa.Column("chapter_id", sa.Uuid(), nullable=True),
        sa.Column("narration_block_id", sa.Uuid(), nullable=True),
        sa.Column("relationship", sa.String(length=32), nullable=False),
        sa.Column("qualification", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["version_id"], ["script_versions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["claim_id"], ["research_claims.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["chapter_id"], ["script_chapters.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["narration_block_id"], ["script_narration_blocks.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_script_claim_references_version_claim",
        "script_claim_references",
        ["version_id", "claim_id"],
    )
    op.create_index(
        "ix_script_claim_references_block", "script_claim_references", ["narration_block_id"]
    )

    op.create_table(
        "script_scenes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column("chapter_id", sa.Uuid(), nullable=False),
        sa.Column("scene_key", sa.String(length=100), nullable=False),
        sa.Column("order_index", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("purpose", sa.Text(), nullable=False),
        sa.Column("narration_block_ids", sa.JSON(), nullable=False),
        sa.Column("visual_intention", sa.Text(), nullable=False),
        sa.Column("visual_category", sa.String(length=64), nullable=False),
        sa.Column("estimated_duration_seconds", sa.Integer(), nullable=False),
        sa.Column("claim_ids", sa.JSON(), nullable=False),
        sa.Column("factual_constraints", sa.JSON(), nullable=False),
        sa.Column("animation_opportunities", sa.JSON(), nullable=False),
        sa.Column("transition", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["version_id"], ["script_versions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["chapter_id"], ["script_chapters.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("version_id", "scene_key", name="uq_script_scene_key"),
        sa.UniqueConstraint("chapter_id", "order_index", name="uq_script_scene_order"),
    )
    op.create_index(
        "ix_script_scenes_version_order", "script_scenes", ["version_id", "order_index"]
    )

    op.create_table(
        "script_editorial_reviews",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("analysis_method", sa.String(length=24), nullable=False),
        sa.Column("issues", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["version_id"], ["script_versions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_script_editorial_reviews_version",
        "script_editorial_reviews",
        ["version_id", "created_at"],
    )

    op.create_table(
        "script_approval_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("version_id", sa.Uuid(), nullable=True),
        sa.Column("checkpoint", sa.String(length=32), nullable=False),
        sa.Column("action", sa.String(length=40), nullable=False),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["script_projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["version_id"], ["script_versions.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_script_approval_events_project_created",
        "script_approval_events",
        ["project_id", "created_at"],
    )

    op.create_table(
        "script_supplemental_research_requests",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("dossier_id", sa.Uuid(), nullable=False),
        sa.Column("version_id", sa.Uuid(), nullable=True),
        sa.Column("claim_id", sa.Uuid(), nullable=True),
        sa.Column("chapter_key", sa.String(length=80), nullable=True),
        sa.Column("request_text", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("resolution_type", sa.String(length=32), nullable=True),
        sa.Column("resolution_note", sa.Text(), nullable=True),
        sa.Column("related_claim_ids", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["script_projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["dossier_id"], ["research_dossiers.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["version_id"], ["script_versions.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["claim_id"], ["research_claims.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_script_research_requests_project_status",
        "script_supplemental_research_requests",
        ["project_id", "status"],
    )
    op.create_index(
        "ix_script_research_requests_dossier",
        "script_supplemental_research_requests",
        ["dossier_id", "created_at"],
    )

    with op.batch_alter_table("intelligence_jobs") as batch_op:
        batch_op.add_column(sa.Column("script_project_id", sa.Uuid(), nullable=True))
        batch_op.create_foreign_key(
            "fk_intelligence_jobs_script_project",
            "script_projects",
            ["script_project_id"],
            ["id"],
            ondelete="SET NULL",
        )
    op.create_index(
        "ix_intelligence_jobs_script_project", "intelligence_jobs", ["script_project_id", "status"]
    )


def downgrade() -> None:
    op.drop_index("ix_intelligence_jobs_script_project", table_name="intelligence_jobs")
    with op.batch_alter_table("intelligence_jobs") as batch_op:
        batch_op.drop_constraint("fk_intelligence_jobs_script_project", type_="foreignkey")
        batch_op.drop_column("script_project_id")
    op.drop_index(
        "ix_script_research_requests_dossier", table_name="script_supplemental_research_requests"
    )
    op.drop_index(
        "ix_script_research_requests_project_status",
        table_name="script_supplemental_research_requests",
    )
    op.drop_table("script_supplemental_research_requests")
    op.drop_index("ix_script_approval_events_project_created", table_name="script_approval_events")
    op.drop_table("script_approval_events")
    op.drop_index("ix_script_editorial_reviews_version", table_name="script_editorial_reviews")
    op.drop_table("script_editorial_reviews")
    op.drop_index("ix_script_scenes_version_order", table_name="script_scenes")
    op.drop_table("script_scenes")
    op.drop_index("ix_script_claim_references_block", table_name="script_claim_references")
    op.drop_index("ix_script_claim_references_version_claim", table_name="script_claim_references")
    op.drop_table("script_claim_references")
    op.drop_index("ix_script_narration_blocks_chapter_order", table_name="script_narration_blocks")
    op.drop_table("script_narration_blocks")
    op.drop_index("ix_script_chapters_version_order", table_name="script_chapters")
    op.drop_table("script_chapters")
    op.drop_index("ix_script_versions_project_created", table_name="script_versions")
    op.drop_table("script_versions")
    op.drop_index("ix_script_agent_runs_status", table_name="script_agent_runs")
    op.drop_index("ix_script_agent_runs_run_agent", table_name="script_agent_runs")
    op.drop_table("script_agent_runs")
    op.drop_index("ix_script_runs_status_created", table_name="script_runs")
    op.drop_index("ix_script_runs_project_created", table_name="script_runs")
    op.drop_table("script_runs")
    op.drop_index("ix_script_projects_status_updated", table_name="script_projects")
    op.drop_table("script_projects")

"""phase5 visual projects, assets, rights, render jobs and QA

Revision ID: a8f6c9d2e7b5
Revises: 7b4b6f16c94a
Create Date: 2026-12-10 00:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a8f6c9d2e7b5"
down_revision: str | Sequence[str] | None = "7b4b6f16c94a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "visual_projects",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("script_project_id", sa.Uuid(), nullable=False),
        sa.Column("script_version_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("status", sa.String(length=40), nullable=False),
        sa.Column("active_style_version_id", sa.Uuid(), nullable=True),
        sa.Column("config", sa.JSON(), nullable=False),
        sa.Column("error_summary", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["script_project_id"], ["script_projects.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["script_version_id"], ["script_versions.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("script_version_id", name="uq_visual_project_script_version"),
    )
    op.create_index(
        "ix_visual_projects_status_updated", "visual_projects", ["status", "updated_at"]
    )

    op.create_table(
        "visual_style_versions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("visual_project_id", sa.Uuid(), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("style_bible", sa.JSON(), nullable=False),
        sa.Column("revision_note", sa.Text(), nullable=False),
        sa.Column("prompt_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["visual_project_id"], ["visual_projects.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "visual_project_id", "version_number", name="uq_visual_style_version"
        ),
    )
    op.create_index(
        "ix_visual_style_versions_project_created",
        "visual_style_versions",
        ["visual_project_id", "created_at"],
    )

    op.create_table(
        "visual_assets",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("visual_project_id", sa.Uuid(), nullable=False),
        sa.Column("script_scene_id", sa.Uuid(), nullable=True),
        sa.Column("style_version_id", sa.Uuid(), nullable=True),
        sa.Column("asset_key", sa.String(length=180), nullable=False),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("asset_type", sa.String(length=40), nullable=False),
        sa.Column("production_method", sa.String(length=40), nullable=False),
        sa.Column("source_type", sa.String(length=40), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("rights_status", sa.String(length=48), nullable=False),
        sa.Column("qa_status", sa.String(length=32), nullable=False),
        sa.Column("approval_status", sa.String(length=24), nullable=False),
        sa.Column("storage_key", sa.String(length=500), nullable=True),
        sa.Column("content_type", sa.String(length=120), nullable=True),
        sa.Column("file_sha256", sa.String(length=64), nullable=True),
        sa.Column("file_size_bytes", sa.Integer(), nullable=True),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("duration_seconds", sa.Float(), nullable=True),
        sa.Column("frame_rate", sa.Float(), nullable=True),
        sa.Column("aspect_ratio", sa.String(length=24), nullable=True),
        sa.Column("source_url", sa.String(length=2000), nullable=True),
        sa.Column("provider", sa.String(length=80), nullable=True),
        sa.Column("model", sa.String(length=180), nullable=True),
        sa.Column("prompt_version", sa.String(length=48), nullable=True),
        sa.Column("prompt_hash", sa.String(length=64), nullable=True),
        sa.Column("claim_ids", sa.JSON(), nullable=False),
        sa.Column("asset_metadata", sa.JSON(), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["visual_project_id"], ["visual_projects.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["script_scene_id"], ["script_scenes.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["style_version_id"], ["visual_style_versions.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("visual_project_id", "asset_key", name="uq_visual_asset_key"),
    )
    op.create_index(
        "ix_visual_assets_project_scene", "visual_assets", ["visual_project_id", "script_scene_id"]
    )
    op.create_index(
        "ix_visual_assets_project_status", "visual_assets", ["visual_project_id", "status"]
    )
    op.create_index("ix_visual_assets_rights_qa", "visual_assets", ["rights_status", "qa_status"])

    op.create_table(
        "visual_asset_sources",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column("provider", sa.String(length=100), nullable=False),
        sa.Column("external_id", sa.String(length=500), nullable=True),
        sa.Column("title", sa.String(length=1000), nullable=False),
        sa.Column("creator", sa.String(length=500), nullable=True),
        sa.Column("source_url", sa.String(length=2000), nullable=False),
        sa.Column("file_url", sa.String(length=2000), nullable=True),
        sa.Column("license_name", sa.String(length=160), nullable=True),
        sa.Column("license_url", sa.String(length=2000), nullable=True),
        sa.Column("attribution_text", sa.Text(), nullable=False),
        sa.Column("modifications", sa.Text(), nullable=False),
        sa.Column("rights_status", sa.String(length=48), nullable=False),
        sa.Column("retrieved_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source_metadata", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["asset_id"], ["visual_assets.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_visual_asset_sources_asset", "visual_asset_sources", ["asset_id", "created_at"]
    )
    op.create_index(
        "ix_visual_asset_sources_provider_external",
        "visual_asset_sources",
        ["provider", "external_id"],
    )

    op.create_table(
        "visual_render_jobs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("visual_project_id", sa.Uuid(), nullable=False),
        sa.Column("asset_id", sa.Uuid(), nullable=True),
        sa.Column("job_type", sa.String(length=48), nullable=False),
        sa.Column("renderer", sa.String(length=48), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("progress", sa.Float(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("output_location", sa.String(length=1000), nullable=True),
        sa.Column("idempotency_key", sa.String(length=180), nullable=True),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("locked_by", sa.String(length=120), nullable=True),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False),
        sa.Column("error_category", sa.String(length=80), nullable=True),
        sa.Column("error_message", sa.String(length=500), nullable=True),
        sa.Column("estimated_cost_usd", sa.Float(), nullable=True),
        sa.Column("actual_cost_usd", sa.Float(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["visual_project_id"], ["visual_projects.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["asset_id"], ["visual_assets.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key"),
    )
    op.create_index(
        "ix_visual_render_jobs_claim",
        "visual_render_jobs",
        ["status", "available_at", "lease_until"],
    )
    op.create_index(
        "ix_visual_render_jobs_project_created",
        "visual_render_jobs",
        ["visual_project_id", "created_at"],
    )
    op.create_index(
        "ix_visual_render_jobs_asset", "visual_render_jobs", ["asset_id", "created_at"]
    )

    op.create_table(
        "visual_quality_reports",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("score", sa.Float(), nullable=True),
        sa.Column("checks", sa.JSON(), nullable=False),
        sa.Column("findings", sa.JSON(), nullable=False),
        sa.Column("reviewer_type", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["asset_id"], ["visual_assets.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_visual_quality_reports_asset_created",
        "visual_quality_reports",
        ["asset_id", "created_at"],
    )

    op.create_table(
        "visual_approval_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("visual_project_id", sa.Uuid(), nullable=False),
        sa.Column("asset_id", sa.Uuid(), nullable=True),
        sa.Column("style_version_id", sa.Uuid(), nullable=True),
        sa.Column("checkpoint", sa.String(length=40), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column("actor", sa.String(length=80), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["visual_project_id"], ["visual_projects.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["asset_id"], ["visual_assets.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["style_version_id"], ["visual_style_versions.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_visual_approval_events_project_created",
        "visual_approval_events",
        ["visual_project_id", "created_at"],
    )

    op.create_table(
        "visual_cost_records",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("visual_project_id", sa.Uuid(), nullable=False),
        sa.Column("asset_id", sa.Uuid(), nullable=True),
        sa.Column("render_job_id", sa.Uuid(), nullable=True),
        sa.Column("provider", sa.String(length=80), nullable=False),
        sa.Column("model", sa.String(length=180), nullable=True),
        sa.Column("request_count", sa.Integer(), nullable=False),
        sa.Column("image_count", sa.Integer(), nullable=False),
        sa.Column("render_seconds", sa.Float(), nullable=True),
        sa.Column("estimated_cost_usd", sa.Float(), nullable=True),
        sa.Column("actual_cost_usd", sa.Float(), nullable=True),
        sa.Column("currency", sa.String(length=8), nullable=False),
        sa.Column("cost_source", sa.String(length=32), nullable=False),
        sa.Column("cost_metadata", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["visual_project_id"], ["visual_projects.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["asset_id"], ["visual_assets.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["render_job_id"], ["visual_render_jobs.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_visual_cost_records_project_created",
        "visual_cost_records",
        ["visual_project_id", "created_at"],
    )

    op.create_table(
        "visual_render_workers",
        sa.Column("worker_id", sa.String(length=120), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("capabilities", sa.JSON(), nullable=False),
        sa.Column("active_jobs", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("worker_id"),
    )


def downgrade() -> None:
    op.drop_table("visual_render_workers")
    op.drop_index("ix_visual_cost_records_project_created", table_name="visual_cost_records")
    op.drop_table("visual_cost_records")
    op.drop_index("ix_visual_approval_events_project_created", table_name="visual_approval_events")
    op.drop_table("visual_approval_events")
    op.drop_index("ix_visual_quality_reports_asset_created", table_name="visual_quality_reports")
    op.drop_table("visual_quality_reports")
    op.drop_index("ix_visual_render_jobs_asset", table_name="visual_render_jobs")
    op.drop_index("ix_visual_render_jobs_project_created", table_name="visual_render_jobs")
    op.drop_index("ix_visual_render_jobs_claim", table_name="visual_render_jobs")
    op.drop_table("visual_render_jobs")
    op.drop_index("ix_visual_asset_sources_provider_external", table_name="visual_asset_sources")
    op.drop_index("ix_visual_asset_sources_asset", table_name="visual_asset_sources")
    op.drop_table("visual_asset_sources")
    op.drop_index("ix_visual_assets_rights_qa", table_name="visual_assets")
    op.drop_index("ix_visual_assets_project_status", table_name="visual_assets")
    op.drop_index("ix_visual_assets_project_scene", table_name="visual_assets")
    op.drop_table("visual_assets")
    op.drop_index("ix_visual_style_versions_project_created", table_name="visual_style_versions")
    op.drop_table("visual_style_versions")
    op.drop_index("ix_visual_projects_status_updated", table_name="visual_projects")
    op.drop_table("visual_projects")

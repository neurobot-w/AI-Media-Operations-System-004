"""Reference intelligence: reference videos, analysis jobs, style profiles.

Revision ID: b5d2f8a1c937
Revises: a7c3e9d1f204
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b5d2f8a1c937"
down_revision: str | Sequence[str] | None = "a7c3e9d1f204"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "reference_videos",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("title", sa.String(240), nullable=False),
        sa.Column("source_url", sa.String(500), nullable=True),
        sa.Column("input_kind", sa.String(32), nullable=False, server_default="video"),
        sa.Column("storage_key", sa.String(500), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=True),
        sa.Column("size_bytes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("probe", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("url_offset_seconds", sa.Float(), nullable=False, server_default="0"),
        sa.Column("usage_note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_reference_videos_created", "reference_videos", ["created_at"])
    op.create_table(
        "reference_analysis_jobs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "reference_video_id",
            sa.Uuid(),
            sa.ForeignKey("reference_videos.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("status", sa.String(24), nullable=False, server_default="queued"),
        sa.Column("start_seconds", sa.Float(), nullable=False, server_default="0"),
        sa.Column("end_seconds", sa.Float(), nullable=True),
        sa.Column("options", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("stage", sa.String(80), nullable=False, server_default="queued"),
        sa.Column("progress", sa.Float(), nullable=False, server_default="0"),
        sa.Column("artifact_prefix", sa.String(500), nullable=True),
        sa.Column("summary", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("analyzer_version", sa.String(40), nullable=True),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("locked_by", sa.String(120), nullable=True),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_category", sa.String(80), nullable=True),
        sa.Column("error_message", sa.String(500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_reference_jobs_claim",
        "reference_analysis_jobs",
        ["status", "available_at", "lease_until"],
    )
    op.create_index(
        "ix_reference_jobs_video", "reference_analysis_jobs", ["reference_video_id", "created_at"]
    )
    op.create_table(
        "style_profiles",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("status", sa.String(24), nullable=False, server_default="draft"),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column(
            "parent_id",
            sa.Uuid(),
            sa.ForeignKey("style_profiles.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "analysis_job_id",
            sa.Uuid(),
            sa.ForeignKey("reference_analysis_jobs.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("profile", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("notes", sa.Text(), nullable=False, server_default=""),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("name", "version", name="uq_style_profile_name_version"),
    )
    op.create_index("ix_style_profiles_status", "style_profiles", ["status", "is_default"])
    op.create_table(
        "project_style_assignments",
        sa.Column(
            "visual_project_id",
            sa.Uuid(),
            sa.ForeignKey("visual_projects.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "style_profile_id",
            sa.Uuid(),
            sa.ForeignKey("style_profiles.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("overrides", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("project_style_assignments")
    op.drop_index("ix_style_profiles_status", table_name="style_profiles")
    op.drop_table("style_profiles")
    op.drop_index("ix_reference_jobs_video", table_name="reference_analysis_jobs")
    op.drop_index("ix_reference_jobs_claim", table_name="reference_analysis_jobs")
    op.drop_table("reference_analysis_jobs")
    op.drop_index("ix_reference_videos_created", table_name="reference_videos")
    op.drop_table("reference_videos")

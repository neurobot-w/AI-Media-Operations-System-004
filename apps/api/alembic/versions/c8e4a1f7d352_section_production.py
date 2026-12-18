"""Section production, media asset rights records and worker heartbeats.

Revision ID: c8e4a1f7d352
Revises: b5d2f8a1c937
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c8e4a1f7d352"
down_revision: str | Sequence[str] | None = "b5d2f8a1c937"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "worker_heartbeats",
        sa.Column("worker_id", sa.String(120), primary_key=True),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.Column(
            "started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "last_seen_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("current_job_id", sa.String(64), nullable=True),
        sa.Column("info", sa.JSON(), nullable=False, server_default="{}"),
    )
    op.create_index("ix_worker_heartbeats_kind", "worker_heartbeats", ["kind", "last_seen_at"])
    op.create_table(
        "section_productions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column("script_project_id", sa.Uuid(), nullable=True),
        sa.Column("script_version_id", sa.Uuid(), nullable=True),
        sa.Column("style_profile_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(40), nullable=False, server_default="in_production"),
        sa.Column("section_seconds", sa.Float(), nullable=False, server_default="20.0"),
        sa.Column("fps", sa.Integer(), nullable=False, server_default="30"),
        sa.Column("width", sa.Integer(), nullable=False, server_default="1280"),
        sa.Column("height", sa.Integer(), nullable=False, server_default="720"),
        sa.Column("script", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("creative_brief", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("voice", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("rights_policy", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("narration_timeline", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("music_plan", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("memory", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("final_key", sa.String(500), nullable=True),
        sa.Column("final_report", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("final_approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_message", sa.String(500), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index("ix_section_productions_created", "section_productions", ["created_at"])
    op.create_table(
        "production_sections",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "production_id",
            sa.Uuid(),
            sa.ForeignKey("section_productions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("index", sa.Integer(), nullable=False),
        sa.Column("start_frame", sa.Integer(), nullable=False),
        sa.Column("end_frame", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(40), nullable=False, server_default="planned"),
        sa.Column("stage", sa.String(120), nullable=False, server_default=""),
        sa.Column("progress", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("current_version", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("approved_version", sa.Integer(), nullable=True),
        sa.Column("locked", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("is_last", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("pending_instructions", sa.Text(), nullable=False, server_default=""),
        sa.Column("continuity_stale", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="3"),
        sa.Column(
            "available_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("locked_by", sa.String(120), nullable=True),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_category", sa.String(80), nullable=True),
        sa.Column("error_message", sa.String(800), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("production_id", "index", name="uq_production_section_index"),
    )
    op.create_index(
        "ix_production_sections_claim",
        "production_sections",
        ["status", "available_at", "lease_until"],
    )
    op.create_table(
        "section_versions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "section_id",
            sa.Uuid(),
            sa.ForeignKey("production_sections.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(40), nullable=False, server_default="rendered"),
        sa.Column("instructions", sa.Text(), nullable=False, server_default=""),
        sa.Column("storyboard", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("assets", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("audio_cues", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("quality", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("continuity", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("continuity_in", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("renderer", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("preview_key", sa.String(500), nullable=True),
        sa.Column("stems", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("section_id", "version", name="uq_section_version"),
    )
    op.create_table(
        "section_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "production_id",
            sa.Uuid(),
            sa.ForeignKey("section_productions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("section_id", sa.Uuid(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=True),
        sa.Column("action", sa.String(40), nullable=False),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("actor", sa.String(120), nullable=False, server_default="user"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index("ix_section_events_section", "section_events", ["section_id", "created_at"])
    op.create_table(
        "media_asset_records",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "production_id",
            sa.Uuid(),
            sa.ForeignKey("section_productions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("section_index", sa.Integer(), nullable=True),
        sa.Column("shot_id", sa.String(40), nullable=True),
        sa.Column("asset_type", sa.String(32), nullable=False, server_default="other"),
        sa.Column("media_kind", sa.String(24), nullable=False, server_default="image"),
        sa.Column("provider", sa.String(80), nullable=False, server_default=""),
        sa.Column("title", sa.String(500), nullable=False, server_default=""),
        sa.Column("creator", sa.String(300), nullable=False, server_default=""),
        sa.Column("source_url", sa.String(1000), nullable=False, server_default=""),
        sa.Column("file_url", sa.String(1500), nullable=False, server_default=""),
        sa.Column("licence_name", sa.String(160), nullable=False, server_default=""),
        sa.Column("licence_url", sa.String(500), nullable=False, server_default=""),
        sa.Column("attribution", sa.Text(), nullable=False, server_default=""),
        sa.Column("commercial_use", sa.String(24), nullable=False, server_default="unknown"),
        sa.Column("rights_status", sa.String(40), nullable=False, server_default="unknown"),
        sa.Column(
            "verification_status", sa.String(40), nullable=False, server_default="unverified"
        ),
        sa.Column("verification_notes", sa.Text(), nullable=False, server_default=""),
        sa.Column("relevance", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("storage_key", sa.String(500), nullable=True),
        sa.Column("sha256", sa.String(64), nullable=True),
        sa.Column("content_type", sa.String(120), nullable=False, server_default=""),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("duration_seconds", sa.Float(), nullable=True),
        sa.Column("selected", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("rejected_reason", sa.String(300), nullable=False, server_default=""),
        sa.Column("query", sa.String(300), nullable=False, server_default=""),
        sa.Column("downloaded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index("ix_media_asset_records_sha", "media_asset_records", ["sha256"])
    op.create_index(
        "ix_media_asset_records_production",
        "media_asset_records",
        ["production_id", "section_index"],
    )


def downgrade() -> None:
    op.drop_table("media_asset_records")
    op.drop_table("section_events")
    op.drop_table("section_versions")
    op.drop_table("production_sections")
    op.drop_table("section_productions")
    op.drop_table("worker_heartbeats")

"""Production Studio: upload package, hand-off to shorts and publishing, added material.

Revision ID: d1f6b3c8a904
Revises: c8e4a1f7d352
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d1f6b3c8a904"
down_revision: str | Sequence[str] | None = "c8e4a1f7d352"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("section_productions") as batch:
        batch.add_column(sa.Column("package", sa.JSON(), nullable=False, server_default="{}"))
        batch.add_column(sa.Column("video_project_id", sa.Uuid(), nullable=True))
    # A film made from a pasted script has no script project behind it.
    with op.batch_alter_table("video_projects") as batch:
        batch.alter_column("script_project_id", existing_type=sa.Uuid(), nullable=True)
        batch.alter_column("script_version_id", existing_type=sa.Uuid(), nullable=True)
    op.create_table(
        "production_materials",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "production_id",
            sa.Uuid(),
            sa.ForeignKey("section_productions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("section_index", sa.Integer(), nullable=True),
        sa.Column("filename", sa.String(300), nullable=False, server_default=""),
        sa.Column("media_kind", sa.String(24), nullable=False, server_default="image"),
        sa.Column("content_type", sa.String(120), nullable=False, server_default=""),
        sa.Column("storage_key", sa.String(500), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False, server_default=""),
        sa.Column("size_bytes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("duration_seconds", sa.Float(), nullable=True),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("rights_statement", sa.Text(), nullable=False, server_default=""),
        sa.Column("credit", sa.String(300), nullable=False, server_default=""),
        sa.Column("status", sa.String(24), nullable=False, server_default="analysing"),
        sa.Column("understanding", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("placement", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("error_message", sa.String(500), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index(
        "ix_production_materials_production",
        "production_materials",
        ["production_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_production_materials_production", table_name="production_materials")
    op.drop_table("production_materials")
    with op.batch_alter_table("section_productions") as batch:
        batch.drop_column("video_project_id")
        batch.drop_column("package")

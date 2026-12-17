"""Built-in publish queue, replacing the outside scheduling service.

Revision ID: a7c3e9d1f204
Revises: e3a91f2c4b17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a7c3e9d1f204"
down_revision: str | Sequence[str] | None = "e3a91f2c4b17"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "publish_queue_items",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("platform", sa.String(40), nullable=False),
        sa.Column("source_type", sa.String(24), nullable=False),
        sa.Column("source_project_id", sa.String(64), nullable=False),
        sa.Column("source_clip_id", sa.String(64), nullable=True),
        sa.Column("media_key", sa.String(1000), nullable=False),
        sa.Column("title", sa.String(300), nullable=False, server_default=""),
        sa.Column("caption", sa.Text(), nullable=False, server_default=""),
        sa.Column("thumbnail_name", sa.String(200), nullable=True),
        sa.Column("publish_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="scheduled"),
        sa.Column("posted_url", sa.String(1000), nullable=True),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index("ix_publish_queue_items_publish_at", "publish_queue_items", ["publish_at"])


def downgrade() -> None:
    op.drop_index("ix_publish_queue_items_publish_at", table_name="publish_queue_items")
    op.drop_table("publish_queue_items")

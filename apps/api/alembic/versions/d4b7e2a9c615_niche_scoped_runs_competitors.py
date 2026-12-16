"""Scope discovery runs and competitors to a niche.

Revision ID: d4b7e2a9c615
Revises: c91a5e3d7b20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d4b7e2a9c615"
down_revision: str | Sequence[str] | None = "c91a5e3d7b20"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("discovery_runs", "competitor_channels")


def upgrade() -> None:
    for table in TABLES:
        op.add_column(
            table,
            sa.Column(
                "niche_slug",
                sa.String(80),
                nullable=False,
                server_default="history-documentaries",
            ),
        )
        op.create_index(f"ix_{table}_niche_slug", table, ["niche_slug"])


def downgrade() -> None:
    for table in TABLES:
        op.drop_index(f"ix_{table}_niche_slug", table_name=table)
        op.drop_column(table, "niche_slug")

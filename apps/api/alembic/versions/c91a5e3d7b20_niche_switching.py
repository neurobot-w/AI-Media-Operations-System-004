"""Add switchable active niche to niche_configurations.

Revision ID: c91a5e3d7b20
Revises: e7d41c9a3f62
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c91a5e3d7b20"
down_revision: str | Sequence[str] | None = "e7d41c9a3f62"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "niche_configurations",
        sa.Column(
            "active_niche", sa.String(80), nullable=False, server_default="history-documentaries"
        ),
    )
    op.add_column(
        "niche_configurations",
        sa.Column(
            "niche_label", sa.String(80), nullable=False, server_default="History & Documentaries"
        ),
    )


def downgrade() -> None:
    op.drop_column("niche_configurations", "niche_label")
    op.drop_column("niche_configurations", "active_niche")

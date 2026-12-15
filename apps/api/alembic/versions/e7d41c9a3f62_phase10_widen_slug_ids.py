"""phase10 widen slug primary keys for analytics tables

Revision ID: e7d41c9a3f62
Revises: 002954cb0782
Create Date: 2026-12-11 12:30:00.000000

Slug identifiers such as ``base-youtube-channel-UC…-views-lifetime`` and
``metric-ig_reels_video_view_total_time_seconds`` exceed the UUID-sized
String(36) primary keys and would fail on PostgreSQL with "value too long"
(SQLite does not enforce VARCHAR lengths, which hid the issue in tests).
Widen to String(150), matching the [:150] slices used by the id generators.
"""
from typing import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = 'e7d41c9a3f62'
down_revision: str | Sequence[str] | None = '002954cb0782'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SLUG_ID_TABLES: tuple[str, ...] = (
    "analytics_metric_definitions",
    "analytics_platform_capabilities",
    "analytics_snapshots",
    "analytics_content_performance",
    "analytics_account_performance",
    "analytics_retention_points",
    "analytics_baselines",
    "analytics_creative_features",
    "analytics_creative_patterns",
    "analytics_experiment_results",
)


def upgrade() -> None:
    for table in SLUG_ID_TABLES:
        with op.batch_alter_table(table) as batch_op:
            batch_op.alter_column(
                "id",
                existing_type=sa.String(length=36),
                type_=sa.String(length=150),
                existing_nullable=False,
            )


def downgrade() -> None:
    for table in reversed(SLUG_ID_TABLES):
        with op.batch_alter_table(table) as batch_op:
            batch_op.alter_column(
                "id",
                existing_type=sa.String(length=150),
                type_=sa.String(length=36),
                existing_nullable=False,
            )

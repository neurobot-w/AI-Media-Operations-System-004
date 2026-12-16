"""Store the channel's own narrator voice.

Revision ID: e3a91f2c4b17
Revises: d4b7e2a9c615
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e3a91f2c4b17"
down_revision: str | Sequence[str] | None = "d4b7e2a9c615"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "audio_house_voices",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.String(240), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="active"),
        sa.Column("provider", sa.String(80), nullable=False, server_default="self_recorded"),
        sa.Column("provider_voice_id", sa.String(240), nullable=True),
        sa.Column("sample_storage_key", sa.String(500), nullable=True),
        sa.Column("sample_content_type", sa.String(120), nullable=True),
        sa.Column("sample_duration_seconds", sa.Float(), nullable=True),
        sa.Column("language", sa.String(48), nullable=False, server_default="en"),
        sa.Column("consent_statement", sa.Text(), nullable=False, server_default=""),
        sa.Column("consent_attested_at", sa.DateTime(), nullable=True),
        sa.Column("clone_status", sa.String(40), nullable=False, server_default="not_requested"),
        sa.Column("clone_error", sa.Text(), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_audio_house_voices_status", "audio_house_voices", ["status", "updated_at"])


def downgrade() -> None:
    op.drop_index("ix_audio_house_voices_status", table_name="audio_house_voices")
    op.drop_table("audio_house_voices")

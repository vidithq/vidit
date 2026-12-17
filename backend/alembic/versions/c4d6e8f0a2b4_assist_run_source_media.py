"""Add persisted source_media_key and source_media_kind columns to assist_runs.

Revision ID: c4d6e8f0a2b4
Revises: b3c5d7e9f1a3
Create Date: 2026-12-17 16:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c4d6e8f0a2b4"
down_revision: str | Sequence[str] | None = "b3c5d7e9f1a3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "assist_runs",
        sa.Column("source_media_key", sa.Text(), nullable=True),
    )
    op.add_column(
        "assist_runs",
        sa.Column("source_media_kind", sa.String(length=16), nullable=True),
    )
    op.create_check_constraint(
        "ck_assist_runs_source_media_kind_valid",
        "assist_runs",
        "source_media_kind IS NULL OR source_media_kind IN ('image', 'video')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_assist_runs_source_media_kind_valid", "assist_runs", type_="check")
    op.drop_column("assist_runs", "source_media_kind")
    op.drop_column("assist_runs", "source_media_key")

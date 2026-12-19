"""Store the source media of an assist run as an ordered list.

Revision ID: a7c9e1f3b5d7
Revises: c4d6e8f0a2b4
Create Date: 2026-12-19 18:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "a7c9e1f3b5d7"
down_revision: str | Sequence[str] | None = "c4d6e8f0a2b4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "assist_runs",
        sa.Column("source_media", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.execute(
        """
        UPDATE assist_runs
        SET source_media = jsonb_build_array(
            jsonb_build_object('key', source_media_key, 'kind', source_media_kind)
        )
        WHERE source_media_key IS NOT NULL AND source_media_kind IS NOT NULL
        """
    )
    op.drop_constraint("ck_assist_runs_source_media_kind_valid", "assist_runs", type_="check")
    op.drop_column("assist_runs", "source_media_kind")
    op.drop_column("assist_runs", "source_media_key")


def downgrade() -> None:
    op.add_column("assist_runs", sa.Column("source_media_key", sa.Text(), nullable=True))
    op.add_column(
        "assist_runs", sa.Column("source_media_kind", sa.String(length=16), nullable=True)
    )
    op.execute(
        """
        UPDATE assist_runs
        SET source_media_key = source_media -> 0 ->> 'key',
            source_media_kind = source_media -> 0 ->> 'kind'
        WHERE jsonb_array_length(source_media) > 0
        """
    )
    op.create_check_constraint(
        "ck_assist_runs_source_media_kind_valid",
        "assist_runs",
        "source_media_kind IS NULL OR source_media_kind IN ('image', 'video')",
    )
    op.drop_column("assist_runs", "source_media")

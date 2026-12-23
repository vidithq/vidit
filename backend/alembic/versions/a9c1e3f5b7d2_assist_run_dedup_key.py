"""add assist run dedup and media keys

Revision ID: a9c1e3f5b7d2
Revises: f7a9c1e3b5d8
Create Date: 2026-12-23 18:00:00.000000

Adds ``assist_runs.dedup_key`` and ``assist_runs.media_key`` plus lookup indexes so identical
submissions reuse an active or verified run and same-source submissions can warn the analyst.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a9c1e3f5b7d2"
down_revision: str | None = "f7a9c1e3b5d8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("assist_runs", sa.Column("dedup_key", sa.String(length=64), nullable=True))
    op.add_column("assist_runs", sa.Column("media_key", sa.String(length=64), nullable=True))
    op.create_index(
        "ix_assist_runs_dedup_key",
        "assist_runs",
        ["dedup_key"],
        postgresql_where=sa.text("dedup_key IS NOT NULL"),
    )
    op.create_index(
        "ix_assist_runs_media_key",
        "assist_runs",
        ["media_key"],
        postgresql_where=sa.text("media_key IS NOT NULL"),
    )
    op.create_index(
        "ix_assist_runs_source_url",
        "assist_runs",
        ["source_url"],
        postgresql_where=sa.text("source_url IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_assist_runs_source_url", table_name="assist_runs")
    op.drop_index("ix_assist_runs_media_key", table_name="assist_runs")
    op.drop_index("ix_assist_runs_dedup_key", table_name="assist_runs")
    op.drop_column("assist_runs", "media_key")
    op.drop_column("assist_runs", "dedup_key")

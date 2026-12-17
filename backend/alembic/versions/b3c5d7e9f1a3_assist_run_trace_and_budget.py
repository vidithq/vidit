"""Add assist run trace steps, metrics, spend tracking, source timestamp, and upload kind.

Revision ID: b3c5d7e9f1a3
Revises: f2a4b6c8d0e2
Create Date: 2026-12-16 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "b3c5d7e9f1a3"
down_revision: str | Sequence[str] | None = "f2a4b6c8d0e2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "assist_runs",
        sa.Column("source_posted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "assist_runs",
        sa.Column("steps", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "assist_runs",
        sa.Column("metrics", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "assist_runs",
        sa.Column("cost_usd", sa.Float(), nullable=True),
    )
    op.drop_constraint("ck_assist_runs_source_kind_valid", "assist_runs", type_="check")
    op.create_check_constraint(
        "ck_assist_runs_source_kind_valid",
        "assist_runs",
        "source_kind IN ('link', 'upload', 'osa', 'source')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_assist_runs_source_kind_valid", "assist_runs", type_="check")
    op.create_check_constraint(
        "ck_assist_runs_source_kind_valid",
        "assist_runs",
        "source_kind IN ('link', 'osa', 'source')",
    )
    op.drop_column("assist_runs", "cost_usd")
    op.drop_column("assist_runs", "metrics")
    op.drop_column("assist_runs", "steps")
    op.drop_column("assist_runs", "source_posted_at")

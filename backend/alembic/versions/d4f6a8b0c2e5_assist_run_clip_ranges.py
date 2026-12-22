"""add assist run clip ranges

Revision ID: d4f6a8b0c2e5
Revises: c2e4a6b8d0f3
Create Date: 2026-12-22 01:00:00.000000

Adds ``assist_runs.clip_ranges``, the clips the analyst selected for the run.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d4f6a8b0c2e5"
down_revision: str | None = "c2e4a6b8d0f3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "assist_runs",
        sa.Column("clip_ranges", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("assist_runs", "clip_ranges")

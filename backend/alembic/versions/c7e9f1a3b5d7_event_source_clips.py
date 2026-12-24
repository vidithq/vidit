"""add event source clips

Revision ID: c7e9f1a3b5d7
Revises: a9c1e3f5b7d2
Create Date: 2026-12-24 01:00:00.000000

Adds ``event_sources.clips``, optional ordered time ranges inside a cited video or audio source.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c7e9f1a3b5d7"
down_revision: str | None = "a9c1e3f5b7d2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "event_sources",
        sa.Column("clips", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("event_sources", "clips")

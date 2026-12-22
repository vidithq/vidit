"""add upload source link

Revision ID: e6a8c0d2f4b7
Revises: d4f6a8b0c2e5
Create Date: 2026-12-22 12:00:00.000000

Adds ``uploads.source_url`` and ``uploads.source_posted_at``, the post a staged file was imported
from.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e6a8c0d2f4b7"
down_revision: str | None = "d4f6a8b0c2e5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("uploads", sa.Column("source_url", sa.Text(), nullable=True))
    op.add_column(
        "uploads", sa.Column("source_posted_at", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("uploads", "source_posted_at")
    op.drop_column("uploads", "source_url")

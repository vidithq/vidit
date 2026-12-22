"""add terms acceptance

Revision ID: e6a8b0c2d4f7
Revises: d4f6a8b0c2e5
Create Date: 2026-12-22 03:00:00.000000

Adds ``terms_version`` and ``terms_accepted_at`` to ``users`` and
``pending_registrations``: the Terms of Service version an account accepted, and when.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e6a8b0c2d4f7"
down_revision: str | None = "d4f6a8b0c2e5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES = ("users", "pending_registrations")


def upgrade() -> None:
    for table in _TABLES:
        op.add_column(table, sa.Column("terms_version", sa.String(length=32), nullable=True))
        op.add_column(
            table, sa.Column("terms_accepted_at", sa.DateTime(timezone=True), nullable=True)
        )


def downgrade() -> None:
    for table in _TABLES:
        op.drop_column(table, "terms_accepted_at")
        op.drop_column(table, "terms_version")

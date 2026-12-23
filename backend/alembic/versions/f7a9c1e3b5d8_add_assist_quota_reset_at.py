"""add assist_quota_reset_at to users

Revision ID: f7a9c1e3b5d8
Revises: e6a8c0d2f4b7
Create Date: 2026-12-23 14:45:00.000000

Adds ``users.assist_quota_reset_at``, the timestamp an admin last reset an analyst's daily
geolocation assist quotas.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f7a9c1e3b5d8"
down_revision: str | None = "e6a8c0d2f4b7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "users", sa.Column("assist_quota_reset_at", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("users", "assist_quota_reset_at")

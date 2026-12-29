"""add reporter contact, good-faith confirmation, and resolution note to content_reports

Revision ID: a1b3c5d7e9f2
Revises: e8f0a2b4c6d8
Create Date: 2026-12-29 19:55:00.000000

Stores DSA article 16 notice details (reporter name, email, and good-faith
confirmation) and an optional moderator note sent with the decision email.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a1b3c5d7e9f2"
down_revision: str | None = "e8f0a2b4c6d8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "content_reports",
        sa.Column("reporter_name", sa.String(length=200), nullable=True),
    )
    op.add_column(
        "content_reports",
        sa.Column("reporter_email", sa.String(length=254), nullable=True),
    )
    op.add_column(
        "content_reports",
        sa.Column(
            "good_faith_confirmed",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.add_column(
        "content_reports",
        sa.Column("resolution_note", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("content_reports", "resolution_note")
    op.drop_column("content_reports", "good_faith_confirmed")
    op.drop_column("content_reports", "reporter_email")
    op.drop_column("content_reports", "reporter_name")

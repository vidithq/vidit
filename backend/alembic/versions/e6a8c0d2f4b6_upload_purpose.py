"""add purpose column to uploads

Revision ID: e6a8c0d2f4b6
Revises: c8f2a6d4e0b1
Create Date: 2026-11-28 18:00:00.000000

Proof images stage through ``POST /uploads`` with ``purpose='proof'``, without
display derivatives, while source files keep ``purpose='source'``. Recording the
purpose on ``uploads`` stops a proof upload from being bound to a source slot or
a source upload from entering a proof body.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e6a8c0d2f4b6"
down_revision: str | None = "c8f2a6d4e0b1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "uploads",
        sa.Column("purpose", sa.String(length=10), server_default="source", nullable=False),
    )
    op.create_check_constraint(
        "ck_uploads_purpose_valid",
        "uploads",
        "purpose IN ('source', 'proof')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_uploads_purpose_valid", "uploads", type_="check")
    op.drop_column("uploads", "purpose")

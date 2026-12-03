"""source version note

Revision ID: 6089f2b7dd95
Revises: 79fb8031f487
Create Date: 2026-12-03 06:00:00.000000

Adds ``sources.version_note``, the owner's note on the write that produced a source version.
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "6089f2b7dd95"
down_revision: Union[str, None] = "79fb8031f487"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("sources", sa.Column("version_note", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("sources", "version_note")

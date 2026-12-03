"""notification source version number

Revision ID: 79fb8031f487
Revises: b7c9d1e3f5a2
Create Date: 2026-12-03 05:00:00.000000

Adds ``notifications.source_version_no``, the version of ``source_id`` a row is about, set
exactly when ``source_id`` is set. A row filed before it takes the source's current version.
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "79fb8031f487"
down_revision: Union[str, None] = "b7c9d1e3f5a2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("notifications", sa.Column("source_version_no", sa.Integer(), nullable=True))
    op.execute(
        "UPDATE notifications SET source_version_no = sources.version_no"
        " FROM sources WHERE sources.id = notifications.source_id"
    )
    op.create_check_constraint(
        "ck_notifications_source_version",
        "notifications",
        "(source_id IS NULL) = (source_version_no IS NULL)",
    )


def downgrade() -> None:
    op.drop_constraint("ck_notifications_source_version", "notifications", type_="check")
    op.drop_column("notifications", "source_version_no")

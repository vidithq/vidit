"""source version notifications

Revision ID: b7c9d1e3f5a2
Revises: e4a7c2b9d6f1
Create Date: 2026-12-02 23:00:00.000000

Adds ``notifications.source_id`` and the ``source_version_published`` kind: a row that tells an
analyst that a source their published events cite has a new version.
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b7c9d1e3f5a2"
down_revision: Union[str, None] = "e4a7c2b9d6f1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_KINDS = (
    "'request_fulfilled', 'new_follower', 'co_geolocator_invite', 'co_geolocator_removed', "
    "'ownership_transferred', 'organization_invite', 'organization_invite_accepted', "
    "'organization_manager_inherited', 're_approve_requested', 'approval_received', "
    "'approval_request_received', 'approval_request_declined', 'organization_approval_removed'"
)


def upgrade() -> None:
    op.add_column("notifications", sa.Column("source_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        None, "notifications", "sources", ["source_id"], ["id"], ondelete="CASCADE"
    )
    op.create_index(
        "ix_notifications_source_id",
        "notifications",
        ["source_id"],
        unique=False,
        postgresql_where=sa.text("source_id IS NOT NULL"),
    )
    op.drop_constraint("ck_notifications_kind_valid", "notifications", type_="check")
    op.create_check_constraint(
        "ck_notifications_kind_valid",
        "notifications",
        "kind IN (" + _KINDS + ", 'source_version_published')",
    )


def downgrade() -> None:
    op.execute("DELETE FROM notifications WHERE kind = 'source_version_published'")
    op.drop_constraint("ck_notifications_kind_valid", "notifications", type_="check")
    op.create_check_constraint(
        "ck_notifications_kind_valid", "notifications", "kind IN (" + _KINDS + ")"
    )
    op.drop_index(
        "ix_notifications_source_id",
        table_name="notifications",
        postgresql_where=sa.text("source_id IS NOT NULL"),
    )
    op.drop_column("notifications", "source_id")

"""Rename events.detected_at to drafted_at and update timeline index.

Revision ID: d0e2f4a6b8c0
Revises: c9d1e3f5a7b9
Create Date: 2026-12-10 15:15:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d0e2f4a6b8c0"
down_revision: str | Sequence[str] | None = "c9d1e3f5a7b9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NEW_FEED_AT = (
    "COALESCE(\nCASE\n"
    "    WHEN status::text = 'draft'::text THEN drafted_at\n"
    "    ELSE geolocated_at\nEND, created_at)"
)

_OLD_FEED_AT = (
    "COALESCE(\nCASE\n"
    "    WHEN status::text = 'draft'::text THEN detected_at\n"
    "    ELSE geolocated_at\nEND, created_at)"
)

_TIMELINE_WHERE = sa.text(
    "deleted_at IS NULL AND hidden_at IS NULL AND status IN ('geolocated', 'draft')"
)


def upgrade() -> None:
    op.drop_index(
        "ix_events_timeline_at_id",
        table_name="events",
        postgresql_where=_TIMELINE_WHERE,
    )
    op.alter_column("events", "detected_at", new_column_name="drafted_at")
    op.create_index(
        "ix_events_timeline_at_id",
        "events",
        [sa.text(_NEW_FEED_AT), "id"],
        unique=False,
        postgresql_where=_TIMELINE_WHERE,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_events_timeline_at_id",
        table_name="events",
        postgresql_where=_TIMELINE_WHERE,
    )
    op.alter_column("events", "drafted_at", new_column_name="detected_at")
    op.create_index(
        "ix_events_timeline_at_id",
        "events",
        [sa.text(_OLD_FEED_AT), "id"],
        unique=False,
        postgresql_where=_TIMELINE_WHERE,
    )

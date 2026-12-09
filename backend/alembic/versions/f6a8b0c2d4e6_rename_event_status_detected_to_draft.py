"""rename event status detected to draft

Revision ID: f6a8b0c2d4e6
Revises: e5f7a9b1c3d5
Create Date: 2026-12-09 19:45:00.000000

Renames the event lifecycle status value ``detected`` to ``draft`` across
``events.status``, ``events.before_closed_status``, the three lifecycle CHECK
constraints, and the ``ix_events_timeline_at_id`` partial expression index.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f6a8b0c2d4e6"
down_revision: str | None = "e5f7a9b1c3d5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NEW_TIMELINE_EXPR = (
    "COALESCE(\nCASE\n"
    "    WHEN status::text = 'draft'::text THEN detected_at\n"
    "    ELSE geolocated_at\nEND, created_at)"
)

_OLD_TIMELINE_EXPR = (
    "COALESCE(\nCASE\n"
    "    WHEN status::text = 'detected'::text THEN detected_at\n"
    "    ELSE geolocated_at\nEND, created_at)"
)


def upgrade() -> None:
    op.drop_index(
        "ix_events_timeline_at_id",
        table_name="events",
        postgresql_where=sa.text(
            "deleted_at IS NULL AND hidden_at IS NULL AND status IN ('geolocated', 'detected')"
        ),
    )

    op.drop_constraint("ck_events_version_published", "events", type_="check")
    op.drop_constraint("ck_events_before_closed_status", "events", type_="check")
    op.drop_constraint("ck_events_status_valid", "events", type_="check")

    op.execute("UPDATE events SET status = 'draft' WHERE status = 'detected'")
    op.execute(
        "UPDATE events SET before_closed_status = 'draft' WHERE before_closed_status = 'detected'"
    )

    op.create_check_constraint(
        "ck_events_status_valid",
        "events",
        "status IN ('draft', 'geolocated', 'closed')",
    )
    op.create_check_constraint(
        "ck_events_before_closed_status",
        "events",
        "(status = 'closed' AND before_closed_status IS NOT NULL"
        " AND before_closed_status IN ('draft', 'geolocated'))"
        " OR (status <> 'closed' AND before_closed_status IS NULL)",
    )
    op.create_check_constraint(
        "ck_events_version_published",
        "events",
        "(version_no = 0) = (COALESCE(before_closed_status, status) = 'draft')",
    )

    op.create_index(
        "ix_events_timeline_at_id",
        "events",
        [sa.literal_column(_NEW_TIMELINE_EXPR), "id"],
        unique=False,
        postgresql_where=sa.text(
            "deleted_at IS NULL AND hidden_at IS NULL AND status IN ('geolocated', 'draft')"
        ),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_events_timeline_at_id",
        table_name="events",
        postgresql_where=sa.text(
            "deleted_at IS NULL AND hidden_at IS NULL AND status IN ('geolocated', 'draft')"
        ),
    )

    op.drop_constraint("ck_events_version_published", "events", type_="check")
    op.drop_constraint("ck_events_before_closed_status", "events", type_="check")
    op.drop_constraint("ck_events_status_valid", "events", type_="check")

    op.execute("UPDATE events SET status = 'detected' WHERE status = 'draft'")
    op.execute(
        "UPDATE events SET before_closed_status = 'detected' WHERE before_closed_status = 'draft'"
    )

    op.create_check_constraint(
        "ck_events_status_valid",
        "events",
        "status IN ('detected', 'geolocated', 'closed')",
    )
    op.create_check_constraint(
        "ck_events_before_closed_status",
        "events",
        "(status = 'closed' AND before_closed_status IS NOT NULL"
        " AND before_closed_status IN ('detected', 'geolocated'))"
        " OR (status <> 'closed' AND before_closed_status IS NULL)",
    )
    op.create_check_constraint(
        "ck_events_version_published",
        "events",
        "(version_no = 0) = (COALESCE(before_closed_status, status) = 'detected')",
    )

    op.create_index(
        "ix_events_timeline_at_id",
        "events",
        [sa.literal_column(_OLD_TIMELINE_EXPR), "id"],
        unique=False,
        postgresql_where=sa.text(
            "deleted_at IS NULL AND hidden_at IS NULL AND status IN ('geolocated', 'detected')"
        ),
    )

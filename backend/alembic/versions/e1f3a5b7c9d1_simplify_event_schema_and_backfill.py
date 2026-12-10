"""Drop before_closed_status and event_detections.via, normalize legacy snapshots, backfill last_seen_at.

Revision ID: e1f3a5b7c9d1
Revises: d0e2f4a6b8c0
Create Date: 2026-12-10 16:50:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e1f3a5b7c9d1"
down_revision: str | Sequence[str] | None = "d0e2f4a6b8c0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_PROMOTE_LEGACY_SNAPSHOT_SOURCES = """
UPDATE event_versions ev
SET snapshot = jsonb_set(
    ev.snapshot,
    '{sources}',
    (
        SELECT jsonb_agg(
            CASE
                WHEN jsonb_typeof(elem) = 'object' THEN
                    (elem - 'level' - 'kind')
                    || CASE
                        WHEN elem->>'role' IS NULL
                             AND elem->>'level' IN ('direct', 'indirect', 'context')
                        THEN jsonb_build_object('role', elem->'level')
                        ELSE '{}'::jsonb
                    END
                    || CASE
                        WHEN elem->>'capture_device' IS NULL
                             AND elem->>'kind' IN (
                                 'smartphone', 'camera', 'static_camera', 'drone',
                                 'aircraft', 'satellite', 'dashcam', 'body_cam'
                             )
                        THEN jsonb_build_object('capture_device', elem->'kind')
                        ELSE '{}'::jsonb
                    END
                ELSE elem
            END
        )
        FROM jsonb_array_elements(ev.snapshot->'sources') AS elem
    )
)
WHERE jsonb_typeof(ev.snapshot->'sources') = 'array'
  AND jsonb_array_length(ev.snapshot->'sources') > 0
  AND EXISTS (
      SELECT 1
      FROM jsonb_array_elements(ev.snapshot->'sources') AS e
      WHERE jsonb_typeof(e) = 'object'
        AND (e ? 'level' OR e ? 'kind')
  )
"""

_BACKFILL_LAST_SEEN_AT = """
UPDATE users u
SET last_seen_at = sub.latest
FROM (
    SELECT actor_id, MAX(created_at) AS latest
    FROM audit_log
    WHERE action = 'login' AND actor_id IS NOT NULL
    GROUP BY actor_id
) sub
WHERE u.id = sub.actor_id AND u.last_seen_at IS NULL
"""


def upgrade() -> None:
    op.drop_constraint("ck_events_version_published", "events", type_="check")
    op.drop_constraint("ck_events_before_closed_status", "events", type_="check")
    op.drop_column("events", "before_closed_status")
    op.create_check_constraint(
        "ck_events_version_published",
        "events",
        "(status <> 'draft' OR version_no = 0)"
        " AND (status <> 'geolocated' OR version_no > 0)"
        " AND version_no >= 0",
    )

    op.drop_constraint("ck_event_detections_via_valid", "event_detections", type_="check")
    op.drop_column("event_detections", "via")

    op.execute(_PROMOTE_LEGACY_SNAPSHOT_SOURCES)
    op.execute(_BACKFILL_LAST_SEEN_AT)


def downgrade() -> None:
    op.add_column(
        "event_detections",
        sa.Column("via", sa.String(length=20), nullable=True),
    )
    op.create_check_constraint(
        "ck_event_detections_via_valid",
        "event_detections",
        "via IS NULL OR via IN ('bot', 'paste', 'archive')",
    )

    op.drop_constraint("ck_events_version_published", "events", type_="check")
    op.add_column(
        "events",
        sa.Column("before_closed_status", sa.String(length=20), nullable=True),
    )
    op.execute(
        "UPDATE events"
        " SET before_closed_status = CASE WHEN version_no = 0 THEN 'draft' ELSE 'geolocated' END"
        " WHERE status = 'closed'"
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

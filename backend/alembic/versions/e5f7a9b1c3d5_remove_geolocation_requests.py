"""remove geolocation requests

Revision ID: e5f7a9b1c3d5
Revises: d2e4f6a8b0c2
Create Date: 2026-12-09 16:30:00.000000

Removes the geolocation request lifecycle (``status = 'requested'``), its event
columns (``requested_at``, ``requested_by_id``), the ``request_fulfilled``
notification kind, and the ``requested`` bot mention outcome. Any non-standalone
source head cited only by removed request rows is promoted to standalone first so
no uploaded source is orphaned or lost.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e5f7a9b1c3d5"
down_revision: str | None = "d2e4f6a8b0c2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NEW_NOTIFICATION_KINDS = (
    "'new_follower', 'co_geolocator_invite', 'co_geolocator_removed', "
    "'ownership_transferred', 'organization_invite', 'organization_invite_accepted', "
    "'organization_manager_inherited', 're_approve_requested', 'approval_received', "
    "'approval_request_received', 'approval_request_declined', "
    "'organization_approval_removed', 'source_version_published'"
)

_OLD_NOTIFICATION_KINDS = "'request_fulfilled', " + _NEW_NOTIFICATION_KINDS

_NEW_BOT_OUTCOMES = (
    "'created', 'updated', 'inherited', 'no_detection', 'no_account', 'skipped', 'self', 'failed'"
)

_OLD_BOT_OUTCOMES = (
    "'created', 'updated', 'requested', 'inherited', 'no_detection', "
    "'no_account', 'skipped', 'self', 'failed'"
)

_NEW_TIMELINE_EXPR = (
    "COALESCE(\nCASE\n"
    "    WHEN status::text = 'detected'::text THEN detected_at\n"
    "    ELSE geolocated_at\nEND, created_at)"
)

_OLD_TIMELINE_EXPR = (
    "COALESCE(\nCASE\n"
    "    WHEN status::text = 'requested'::text THEN requested_at\n"
    "    WHEN status::text = 'detected'::text THEN detected_at\n"
    "    ELSE geolocated_at\nEND, created_at)"
)


def upgrade() -> None:
    # Promote non-standalone, non-site source heads cited only by removed request
    # rows so no uploaded source is lost when those events are deleted.
    op.execute(
        """
        UPDATE sources AS head
        SET is_standalone = true
        WHERE head.head_id IS NULL
          AND head.site_id IS NULL
          AND head.is_standalone IS FALSE
          AND EXISTS (
              SELECT 1
              FROM event_sources AS es
              JOIN events AS e ON e.id = es.event_id
              JOIN sources AS s ON s.id = es.source_id
              WHERE COALESCE(s.head_id, s.id) = head.id
                AND COALESCE(e.before_closed_status, e.status) = 'requested'
          )
          AND NOT EXISTS (
              SELECT 1
              FROM event_sources AS es
              JOIN events AS e ON e.id = es.event_id
              JOIN sources AS s ON s.id = es.source_id
              WHERE COALESCE(s.head_id, s.id) = head.id
                AND COALESCE(e.before_closed_status, e.status) <> 'requested'
          )
        """
    )

    op.execute(
        """
        DELETE FROM notification_deliveries
        WHERE notification_id IN (
            SELECT id FROM notifications
            WHERE kind = 'request_fulfilled'
               OR event_id IN (
                   SELECT id FROM events
                   WHERE COALESCE(before_closed_status, status) = 'requested'
               )
        )
        """
    )
    op.execute("DELETE FROM notifications WHERE kind = 'request_fulfilled'")
    op.execute(
        """
        UPDATE user_preferences
        SET notification_overrides = notification_overrides - 'request_fulfilled'
        WHERE notification_overrides ? 'request_fulfilled'
        """
    )
    op.execute("DELETE FROM events WHERE COALESCE(before_closed_status, status) = 'requested'")
    op.execute("UPDATE bot_mentions SET outcome = 'no_detection' WHERE outcome = 'requested'")

    op.drop_index(
        "ix_events_timeline_at_id",
        table_name="events",
        postgresql_where=sa.text(
            "deleted_at IS NULL AND hidden_at IS NULL AND status IN ('geolocated', 'requested', 'detected')"
        ),
    )
    op.drop_column("events", "requested_at")
    op.drop_column("events", "requested_by_id")

    op.drop_constraint("ck_events_status_valid", "events", type_="check")
    op.create_check_constraint(
        "ck_events_status_valid",
        "events",
        "status IN ('detected', 'geolocated', 'closed')",
    )

    op.drop_constraint("ck_events_before_closed_status", "events", type_="check")
    op.create_check_constraint(
        "ck_events_before_closed_status",
        "events",
        "(status = 'closed' AND before_closed_status IS NOT NULL"
        " AND before_closed_status IN ('detected', 'geolocated'))"
        " OR (status <> 'closed' AND before_closed_status IS NULL)",
    )

    op.drop_constraint("ck_events_version_published", "events", type_="check")
    op.create_check_constraint(
        "ck_events_version_published",
        "events",
        "(version_no = 0) = (COALESCE(before_closed_status, status) = 'detected')",
    )

    op.create_index(
        "ix_events_timeline_at_id",
        "events",
        [sa.literal_column(_NEW_TIMELINE_EXPR), "id"],
        unique=False,
        postgresql_where=sa.text(
            "deleted_at IS NULL AND hidden_at IS NULL AND status IN ('geolocated', 'detected')"
        ),
    )

    op.drop_constraint("ck_notifications_kind_valid", "notifications", type_="check")
    op.create_check_constraint(
        "ck_notifications_kind_valid",
        "notifications",
        f"kind IN ({_NEW_NOTIFICATION_KINDS})",
    )

    op.drop_constraint("ck_bot_mentions_outcome_valid", "bot_mentions", type_="check")
    op.create_check_constraint(
        "ck_bot_mentions_outcome_valid",
        "bot_mentions",
        f"outcome IS NULL OR outcome IN ({_NEW_BOT_OUTCOMES})",
    )


def downgrade() -> None:
    op.drop_constraint("ck_bot_mentions_outcome_valid", "bot_mentions", type_="check")
    op.create_check_constraint(
        "ck_bot_mentions_outcome_valid",
        "bot_mentions",
        f"outcome IS NULL OR outcome IN ({_OLD_BOT_OUTCOMES})",
    )

    op.drop_constraint("ck_notifications_kind_valid", "notifications", type_="check")
    op.create_check_constraint(
        "ck_notifications_kind_valid",
        "notifications",
        f"kind IN ({_OLD_NOTIFICATION_KINDS})",
    )

    op.drop_index(
        "ix_events_timeline_at_id",
        table_name="events",
        postgresql_where=sa.text(
            "deleted_at IS NULL AND hidden_at IS NULL AND status IN ('geolocated', 'detected')"
        ),
    )

    op.add_column("events", sa.Column("requested_by_id", sa.Uuid(), nullable=True))
    op.add_column("events", sa.Column("requested_at", sa.DateTime(timezone=True), nullable=True))
    op.create_foreign_key(None, "events", "users", ["requested_by_id"], ["id"], ondelete="SET NULL")

    op.drop_constraint("ck_events_version_published", "events", type_="check")
    op.create_check_constraint(
        "ck_events_version_published",
        "events",
        "(version_no = 0) = (COALESCE(before_closed_status, status) IN ('requested', 'detected'))",
    )

    op.drop_constraint("ck_events_before_closed_status", "events", type_="check")
    op.create_check_constraint(
        "ck_events_before_closed_status",
        "events",
        "(status = 'closed' AND before_closed_status IS NOT NULL"
        " AND before_closed_status IN ('requested', 'detected', 'geolocated'))"
        " OR (status <> 'closed' AND before_closed_status IS NULL)",
    )

    op.drop_constraint("ck_events_status_valid", "events", type_="check")
    op.create_check_constraint(
        "ck_events_status_valid",
        "events",
        "status IN ('requested', 'detected', 'geolocated', 'closed')",
    )

    op.create_index(
        "ix_events_timeline_at_id",
        "events",
        [sa.literal_column(_OLD_TIMELINE_EXPR), "id"],
        unique=False,
        postgresql_where=sa.text(
            "deleted_at IS NULL AND hidden_at IS NULL AND status IN ('geolocated', 'requested', 'detected')"
        ),
    )

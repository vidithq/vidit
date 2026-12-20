"""add assist event origin

Revision ID: b9d1f3a5c7e9
Revises: a7c9e1f3b5d7
Create Date: 2026-12-20 10:00:00.000000

Adds ``assist`` to the ``events.origin`` CHECK constraint and moves the events
that assist runs created from ``osa`` to ``assist``.
"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b9d1f3a5c7e9"
down_revision: str | None = "a7c9e1f3b5d7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("ck_events_origin_valid", "events", type_="check")
    op.create_check_constraint(
        "ck_events_origin_valid",
        "events",
        "origin IN ('manual', 'x_bot', 'x_archive', 'bluesky_bot', 'azimut', 'osa', 'assist')",
    )
    op.execute(
        "UPDATE events SET origin = 'assist' "
        "WHERE origin = 'osa' AND id IN ("
        "SELECT published_event_id FROM assist_runs WHERE published_event_id IS NOT NULL)"
    )


def downgrade() -> None:
    op.execute("UPDATE events SET origin = 'osa' WHERE origin = 'assist'")
    op.drop_constraint("ck_events_origin_valid", "events", type_="check")
    op.create_check_constraint(
        "ck_events_origin_valid",
        "events",
        "origin IN ('manual', 'x_bot', 'x_archive', 'bluesky_bot', 'azimut', 'osa')",
    )

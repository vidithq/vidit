"""add origin column to events and backfill existing rows

Revision ID: a9c1e3f5b7d9
Revises: f5a7b9c1d3e5
Create Date: 2026-11-29 21:30:00.000000

Adds ``events.origin`` (``VARCHAR(20) NOT NULL DEFAULT 'manual'``) with check
constraint ``ck_events_origin_valid`` and backfills existing rows from
``event_detections`` and OSA metadata.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a9c1e3f5b7d9"
down_revision: str | None = "f5a7b9c1d3e5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ORIGINS = "('manual', 'x_bot', 'x_archive', 'azimut', 'osa')"


def upgrade() -> None:
    op.add_column(
        "events",
        sa.Column(
            "origin",
            sa.String(length=20),
            server_default=sa.text("'manual'"),
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "ck_events_origin_valid",
        "events",
        f"origin IN {_ORIGINS}",
    )

    op.execute(
        """
        UPDATE events e
        SET origin = CASE
            WHEN ed.via = 'archive' THEN 'x_archive'
            ELSE 'x_bot'
        END
        FROM event_detections ed
        WHERE ed.event_id = e.id
        """
    )
    op.execute(
        """
        UPDATE events e
        SET origin = CASE
            WHEN lower(COALESCE(e.osa_extensions -> '_osa' -> 'origin' ->> 'tool', '')) LIKE '%azimut%'
                THEN 'azimut'
            ELSE 'osa'
        END
        WHERE e.osa_id IS NOT NULL
          AND NOT EXISTS (
              SELECT 1 FROM event_detections ed WHERE ed.event_id = e.id
          )
        """
    )


def downgrade() -> None:
    op.drop_constraint("ck_events_origin_valid", "events", type_="check")
    op.drop_column("events", "origin")

"""align events with OSA 0.3.0: location fields, times, proof points, metadata

Revision ID: d3e5f7a9b1c3
Revises: e4f6a8b0c2d4
Create Date: 2026-11-28 22:00:00.000000

Adds OSA 0.3.0 event columns (``location_confidence``, ``location_radius_m``,
``location_footprint``, ``topics``, ``license``, ``origin_tool``, ``origin_url``,
``withdrawn_at``, ``withdrawn_reason``, ``osa_id``, ``osa_extensions``) and creates
``event_times`` (backfilled from ``events.occurred_date`` / ``occurred_time``) and
``event_proof_points`` (backfilled from ``sources.capture_position`` via ``event_sources``).
"""

from collections.abc import Sequence

import geoalchemy2
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d3e5f7a9b1c3"
down_revision: str | None = "e4f6a8b0c2d4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CONFIDENCES = "('certain', 'probable', 'possible', 'refuted')"


def upgrade() -> None:
    op.add_column("events", sa.Column("location_confidence", sa.String(length=16), nullable=True))
    op.add_column("events", sa.Column("location_radius_m", sa.Float(), nullable=True))
    op.add_column(
        "events",
        sa.Column(
            "location_footprint",
            geoalchemy2.types.Geometry(
                geometry_type="GEOMETRY", srid=4326, dimension=2, spatial_index=False
            ),
            nullable=True,
        ),
    )
    op.add_column(
        "events",
        sa.Column(
            "topics",
            postgresql.ARRAY(sa.String(length=32)),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
    )
    op.add_column("events", sa.Column("license", sa.String(length=512), nullable=True))
    op.add_column("events", sa.Column("origin_tool", sa.String(length=64), nullable=True))
    op.add_column("events", sa.Column("origin_url", sa.Text(), nullable=True))
    op.add_column(
        "events", sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("events", sa.Column("withdrawn_reason", sa.Text(), nullable=True))
    op.add_column("events", sa.Column("osa_id", sa.Uuid(), nullable=True))
    op.add_column(
        "events",
        sa.Column(
            "osa_extensions",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
    )

    op.create_check_constraint(
        "ck_events_location_confidence_valid",
        "events",
        f"location_confidence IS NULL OR location_confidence IN {_CONFIDENCES}",
    )
    op.create_check_constraint(
        "ck_events_location_radius_positive",
        "events",
        "location_radius_m IS NULL OR location_radius_m > 0",
    )
    op.create_check_constraint(
        "ck_events_location_footprint_type",
        "events",
        "location_footprint IS NULL"
        " OR GeometryType(location_footprint) IN ('POLYGON', 'MULTIPOLYGON')",
    )
    op.create_check_constraint(
        "ck_events_origin_tool",
        "events",
        "origin_url IS NULL OR origin_tool IS NOT NULL",
    )
    op.create_check_constraint(
        "ck_events_withdrawn_pair",
        "events",
        "(withdrawn_at IS NULL) = (withdrawn_reason IS NULL)"
        " AND (withdrawn_reason IS NULL OR btrim(withdrawn_reason) <> '')",
    )

    op.create_index(
        "ix_events_location_footprint",
        "events",
        ["location_footprint"],
        postgresql_using="gist",
    )
    op.create_index(
        "uq_events_owner_osa_id",
        "events",
        ["owner_id", "osa_id"],
        unique=True,
        postgresql_where=sa.text("osa_id IS NOT NULL"),
    )
    op.create_index("ix_events_osa_id", "events", ["osa_id"])

    op.create_table(
        "event_times",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column(
            "role",
            sa.String(length=16),
            server_default=sa.text("'occurred'"),
            nullable=False,
        ),
        sa.Column("source_id", sa.Uuid(), nullable=True),
        sa.Column("confidence", sa.String(length=16), nullable=True),
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "osa_extensions",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.CheckConstraint(
            "role IN ('occurred', 'observed', 'valid')",
            name="ck_event_times_role_valid",
        ),
        sa.CheckConstraint(
            f"confidence IS NULL OR confidence IN {_CONFIDENCES}",
            name="ck_event_times_confidence_valid",
        ),
        sa.CheckConstraint(
            "role <> 'observed' OR source_id IS NOT NULL",
            name="ck_event_times_observed_source",
        ),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_id"], ["sources.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_event_times_event_id", "event_times", ["event_id"])
    op.create_index("ix_event_times_source_id", "event_times", ["source_id"])

    op.execute(
        """
        INSERT INTO event_times (id, event_id, value, role, source_id, confidence, position)
        SELECT
            gen_random_uuid(),
            id,
            CASE
                WHEN occurred_time IS NOT NULL THEN
                    to_char(occurred_date, 'YYYY-MM-DD')
                    || 'T'
                    || to_char(occurred_time, 'HH24:MI:SS')
                    || 'Z'
                ELSE to_char(occurred_date, 'YYYY-MM-DD')
            END,
            'occurred',
            NULL,
            NULL,
            0
        FROM events
        WHERE occurred_date IS NOT NULL
        """
    )

    op.create_table(
        "event_proof_points",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column(
            "coords",
            geoalchemy2.types.Geometry(
                geometry_type="POINT", srid=4326, dimension=2, spatial_index=False
            ),
            nullable=False,
        ),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("label", sa.Text(), nullable=True),
        sa.Column("source_id", sa.Uuid(), nullable=True),
        sa.Column("confidence", sa.String(length=16), nullable=True),
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "osa_extensions",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.CheckConstraint(
            "role IN ('landmark', 'candidate', 'camera')",
            name="ck_event_proof_points_role_valid",
        ),
        sa.CheckConstraint(
            f"confidence IS NULL OR confidence IN {_CONFIDENCES}",
            name="ck_event_proof_points_confidence_valid",
        ),
        sa.CheckConstraint(
            "role <> 'camera' OR source_id IS NOT NULL",
            name="ck_event_proof_points_camera_source",
        ),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_id"], ["sources.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_event_proof_points_event_id", "event_proof_points", ["event_id"])
    op.create_index("ix_event_proof_points_source_id", "event_proof_points", ["source_id"])

    op.execute(
        """
        INSERT INTO event_proof_points (
            id, event_id, coords, role, label, source_id, confidence, position
        )
        SELECT
            gen_random_uuid(),
            es.event_id,
            s.capture_position,
            'camera',
            NULL,
            es.source_id,
            NULL,
            ROW_NUMBER() OVER (PARTITION BY es.event_id ORDER BY es.position, es.source_id) - 1
        FROM event_sources es
        JOIN sources s ON s.id = es.source_id
        WHERE s.capture_position IS NOT NULL
        """
    )


def downgrade() -> None:
    op.drop_index("ix_event_proof_points_source_id", table_name="event_proof_points")
    op.drop_index("ix_event_proof_points_event_id", table_name="event_proof_points")
    op.drop_table("event_proof_points")

    op.drop_index("ix_event_times_source_id", table_name="event_times")
    op.drop_index("ix_event_times_event_id", table_name="event_times")
    op.drop_table("event_times")

    op.drop_index("ix_events_osa_id", table_name="events")
    op.drop_index("uq_events_owner_osa_id", table_name="events")
    op.drop_index("ix_events_location_footprint", table_name="events")

    op.drop_constraint("ck_events_withdrawn_pair", "events", type_="check")
    op.drop_constraint("ck_events_origin_tool", "events", type_="check")
    op.drop_constraint("ck_events_location_footprint_type", "events", type_="check")
    op.drop_constraint("ck_events_location_radius_positive", "events", type_="check")
    op.drop_constraint("ck_events_location_confidence_valid", "events", type_="check")

    op.drop_column("events", "osa_extensions")
    op.drop_column("events", "osa_id")
    op.drop_column("events", "withdrawn_reason")
    op.drop_column("events", "withdrawn_at")
    op.drop_column("events", "origin_url")
    op.drop_column("events", "origin_tool")
    op.drop_column("events", "license")
    op.drop_column("events", "topics")
    op.drop_column("events", "location_footprint")
    op.drop_column("events", "location_radius_m")
    op.drop_column("events", "location_confidence")

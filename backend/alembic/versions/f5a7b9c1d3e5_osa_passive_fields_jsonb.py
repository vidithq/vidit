"""move passive OSA 0.5.0 fields into osa_extensions JSONB

Revision ID: f5a7b9c1d3e5
Revises: d3e5f7a9b1c3
Create Date: 2026-11-29 02:00:00.000000

Copies non-null passive OSA fields from dedicated columns and tables into
``osa_extensions['_osa']`` on ``events``, ``cases``, and ``sources``, then drops
``event_times``, ``event_proof_points``, ``case_tags``, ``case_conflicts``, and
the passive columns on ``events``, ``cases``, ``sources``, and ``media``.
"""

from collections.abc import Sequence

import geoalchemy2
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f5a7b9c1d3e5"
down_revision: str | None = "d3e5f7a9b1c3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CONFIDENCES = "('certain', 'probable', 'possible', 'refuted')"


def upgrade() -> None:
    # 1. Preserve passive source and source-media fields in sources.osa_extensions['_osa'].
    op.execute(
        """
        WITH src_payload AS (
            SELECT
                s.id,
                jsonb_strip_nulls(
                    jsonb_build_object(
                        'publisher',
                        CASE
                            WHEN s.publisher_name IS NOT NULL THEN
                                jsonb_strip_nulls(
                                    jsonb_build_object(
                                        'name', s.publisher_name,
                                        'platform', s.publisher_platform,
                                        'url', s.publisher_url
                                    )
                                )
                            ELSE NULL
                        END,
                        'license', s.license,
                        'origin',
                        CASE
                            WHEN s.origin_tool IS NOT NULL THEN
                                jsonb_strip_nulls(
                                    jsonb_build_object(
                                        'tool', s.origin_tool,
                                        'url', s.origin_url
                                    )
                                )
                            ELSE NULL
                        END,
                        'media',
                        CASE
                            WHEN m.credit IS NOT NULL OR m.license IS NOT NULL THEN
                                jsonb_strip_nulls(
                                    jsonb_build_object(
                                        'credit', m.credit,
                                        'license', m.license
                                    )
                                )
                            ELSE NULL
                        END
                    )
                ) AS osa_block
            FROM sources s
            LEFT JOIN media m ON m.source_id = s.id
        )
        UPDATE sources s
        SET osa_extensions = COALESCE(s.osa_extensions, '{}'::jsonb)
            || jsonb_build_object('_osa', p.osa_block)
        FROM src_payload p
        WHERE s.id = p.id
          AND p.osa_block <> '{}'::jsonb
        """
    )

    # 2. Preserve passive event fields, times, proof points, and proof media metadata
    #    in events.osa_extensions['_osa'].
    op.execute(
        """
        WITH ev_times AS (
            SELECT
                et.event_id,
                jsonb_agg(
                    COALESCE(et.osa_extensions, '{}'::jsonb)
                    || jsonb_strip_nulls(
                        jsonb_build_object(
                            'value', et.value,
                            'role', et.role,
                            'source',
                            CASE
                                WHEN et.source_id IS NOT NULL THEN
                                    lower(COALESCE(s.osa_id, s.id)::text)
                                ELSE NULL
                            END,
                            'confidence', et.confidence
                        )
                    )
                    ORDER BY et.position
                ) AS items,
                bool_or(
                    et.role <> 'occurred'
                    OR et.confidence IS NOT NULL
                    OR et.source_id IS NOT NULL
                    OR COALESCE(et.osa_extensions, '{}'::jsonb) <> '{}'::jsonb
                    OR et.value <> CASE
                        WHEN e.occurred_date IS NULL THEN ''
                        WHEN e.occurred_time IS NOT NULL THEN
                            to_char(e.occurred_date, 'YYYY-MM-DD')
                            || 'T'
                            || to_char(e.occurred_time, 'HH24:MI:SS')
                            || 'Z'
                        ELSE to_char(e.occurred_date, 'YYYY-MM-DD')
                    END
                ) AS has_extra,
                count(*) AS row_count
            FROM event_times et
            JOIN events e ON e.id = et.event_id
            LEFT JOIN sources s ON s.id = et.source_id
            GROUP BY et.event_id
        ),
        ev_points AS (
            SELECT
                pp.event_id,
                jsonb_agg(
                    COALESCE(pp.osa_extensions, '{}'::jsonb)
                    || jsonb_strip_nulls(
                        jsonb_build_object(
                            'lat', ST_Y(pp.coords),
                            'lng', ST_X(pp.coords),
                            'role', pp.role,
                            'label', pp.label,
                            'source',
                            CASE
                                WHEN pp.source_id IS NOT NULL THEN
                                    lower(COALESCE(s.osa_id, s.id)::text)
                                ELSE NULL
                            END,
                            'confidence', pp.confidence
                        )
                    )
                    ORDER BY pp.position
                ) AS items,
                bool_or(
                    pp.role <> 'camera'
                    OR pp.label IS NOT NULL
                    OR pp.confidence IS NOT NULL
                    OR COALESCE(pp.osa_extensions, '{}'::jsonb) <> '{}'::jsonb
                ) AS has_extra
            FROM event_proof_points pp
            LEFT JOIN sources s ON s.id = pp.source_id
            GROUP BY pp.event_id
        ),
        ev_proof_media AS (
            SELECT
                m.event_id,
                jsonb_object_agg(
                    lower(m.sha256),
                    jsonb_strip_nulls(
                        jsonb_build_object(
                            'credit', m.credit,
                            'license', m.license
                        )
                    )
                ) AS items
            FROM media m
            WHERE m.event_id IS NOT NULL
              AND (m.credit IS NOT NULL OR m.license IS NOT NULL)
            GROUP BY m.event_id
        ),
        ev_payload AS (
            SELECT
                e.id,
                jsonb_strip_nulls(
                    jsonb_build_object(
                        'location',
                        CASE
                            WHEN e.location_confidence IS NOT NULL
                              OR e.location_radius_m IS NOT NULL
                              OR e.location_footprint IS NOT NULL THEN
                                jsonb_strip_nulls(
                                    jsonb_build_object(
                                        'confidence', e.location_confidence,
                                        'radius_m', e.location_radius_m,
                                        'footprint',
                                        CASE
                                            WHEN e.location_footprint IS NOT NULL THEN
                                                ST_AsGeoJSON(e.location_footprint)::jsonb
                                            ELSE NULL
                                        END
                                    )
                                )
                            ELSE NULL
                        END,
                        'time',
                        CASE
                            WHEN t.event_id IS NOT NULL AND (t.row_count > 1 OR t.has_extra) THEN
                                t.items
                            ELSE NULL
                        END,
                        'proof_points',
                        CASE
                            WHEN p.event_id IS NOT NULL AND p.has_extra THEN p.items
                            ELSE NULL
                        END,
                        'proof_media', pm.items,
                        'topics',
                        CASE
                            WHEN cardinality(e.topics) > 0 THEN to_jsonb(e.topics)
                            ELSE NULL
                        END,
                        'license', e.license,
                        'origin',
                        CASE
                            WHEN e.origin_tool IS NOT NULL THEN
                                jsonb_strip_nulls(
                                    jsonb_build_object(
                                        'tool', e.origin_tool,
                                        'url', e.origin_url
                                    )
                                )
                            ELSE NULL
                        END
                    )
                ) AS osa_block
            FROM events e
            LEFT JOIN ev_times t ON t.event_id = e.id
            LEFT JOIN ev_points p ON p.event_id = e.id
            LEFT JOIN ev_proof_media pm ON pm.event_id = e.id
        )
        UPDATE events e
        SET osa_extensions = COALESCE(e.osa_extensions, '{}'::jsonb)
            || jsonb_build_object('_osa', p.osa_block)
        FROM ev_payload p
        WHERE e.id = p.id
          AND p.osa_block <> '{}'::jsonb
        """
    )

    # 3. Preserve passive case fields, tags, and conflict topics in cases.osa_extensions['_osa'].
    op.execute(
        """
        WITH c_tags AS (
            SELECT
                ct.case_id,
                jsonb_agg(t.name ORDER BY t.name) AS items
            FROM case_tags ct
            JOIN tags t ON t.id = ct.tag_id
            GROUP BY ct.case_id
        ),
        c_topics AS (
            SELECT
                case_id,
                jsonb_agg(qid ORDER BY first_pos) AS items
            FROM (
                SELECT
                    case_id,
                    qid,
                    min(ord) AS first_pos
                FROM (
                    SELECT c.id AS case_id, u.qid, u.ord
                    FROM cases c
                    CROSS JOIN LATERAL unnest(c.topics) WITH ORDINALITY AS u(qid, ord)
                    UNION ALL
                    SELECT cc.case_id, cf.wikidata_id AS qid, 1000000 + row_number() OVER (
                        PARTITION BY cc.case_id ORDER BY cf.name
                    ) AS ord
                    FROM case_conflicts cc
                    JOIN conflicts cf ON cf.id = cc.conflict_id
                    WHERE cf.wikidata_id IS NOT NULL
                ) combined
                GROUP BY case_id, qid
            ) deduped
            GROUP BY case_id
        ),
        case_payload AS (
            SELECT
                c.id,
                jsonb_strip_nulls(
                    jsonb_build_object(
                        'topics', tp.items,
                        'tags', tg.items,
                        'license', c.license,
                        'origin',
                        CASE
                            WHEN c.origin_tool IS NOT NULL THEN
                                jsonb_strip_nulls(
                                    jsonb_build_object(
                                        'tool', c.origin_tool,
                                        'url', c.origin_url
                                    )
                                )
                            ELSE NULL
                        END
                    )
                ) AS osa_block
            FROM cases c
            LEFT JOIN c_topics tp ON tp.case_id = c.id
            LEFT JOIN c_tags tg ON tg.case_id = c.id
        )
        UPDATE cases c
        SET osa_extensions = COALESCE(c.osa_extensions, '{}'::jsonb)
            || jsonb_build_object('_osa', p.osa_block)
        FROM case_payload p
        WHERE c.id = p.id
          AND p.osa_block <> '{}'::jsonb
        """
    )

    # 4. Drop the four passive tables.
    op.drop_index("ix_event_proof_points_source_id", table_name="event_proof_points")
    op.drop_index("ix_event_proof_points_event_id", table_name="event_proof_points")
    op.drop_table("event_proof_points")

    op.drop_index("ix_event_times_source_id", table_name="event_times")
    op.drop_index("ix_event_times_event_id", table_name="event_times")
    op.drop_table("event_times")

    op.drop_index("ix_case_conflicts_conflict_id", table_name="case_conflicts")
    op.drop_table("case_conflicts")

    op.drop_index("ix_case_tags_tag_id", table_name="case_tags")
    op.drop_table("case_tags")

    # 5. Drop passive columns, constraints, and indexes on events.
    op.drop_index("ix_events_location_footprint", table_name="events")
    op.drop_constraint("ck_events_withdrawn_pair", "events", type_="check")
    op.drop_constraint("ck_events_origin_tool", "events", type_="check")
    op.drop_constraint("ck_events_location_footprint_type", "events", type_="check")
    op.drop_constraint("ck_events_location_radius_positive", "events", type_="check")
    op.drop_constraint("ck_events_location_confidence_valid", "events", type_="check")

    op.drop_column("events", "withdrawn_reason")
    op.drop_column("events", "withdrawn_at")
    op.drop_column("events", "origin_url")
    op.drop_column("events", "origin_tool")
    op.drop_column("events", "license")
    op.drop_column("events", "topics")
    op.drop_column("events", "location_footprint")
    op.drop_column("events", "location_radius_m")
    op.drop_column("events", "location_confidence")

    # 6. Drop passive columns and constraints on cases.
    op.drop_constraint("ck_cases_withdrawn_pair", "cases", type_="check")
    op.drop_constraint("ck_cases_origin_tool", "cases", type_="check")

    op.drop_column("cases", "withdrawn_reason")
    op.drop_column("cases", "withdrawn_at")
    op.drop_column("cases", "origin_url")
    op.drop_column("cases", "origin_tool")
    op.drop_column("cases", "license")
    op.drop_column("cases", "topics")

    # 7. Drop passive columns and constraints on sources.
    op.drop_constraint("ck_sources_origin_tool", "sources", type_="check")
    op.drop_constraint("ck_sources_publisher_name", "sources", type_="check")

    op.drop_column("sources", "origin_url")
    op.drop_column("sources", "origin_tool")
    op.drop_column("sources", "license")
    op.drop_column("sources", "publisher_url")
    op.drop_column("sources", "publisher_platform")
    op.drop_column("sources", "publisher_name")

    # 8. Drop passive columns on media.
    op.drop_column("media", "license")
    op.drop_column("media", "credit")


def downgrade() -> None:
    # 1. Restore passive columns on media.
    op.add_column("media", sa.Column("credit", sa.Text(), nullable=True))
    op.add_column("media", sa.Column("license", sa.String(length=255), nullable=True))

    # 2. Restore passive columns and constraints on sources.
    op.add_column("sources", sa.Column("publisher_name", sa.String(length=255), nullable=True))
    op.add_column("sources", sa.Column("publisher_platform", sa.String(length=64), nullable=True))
    op.add_column("sources", sa.Column("publisher_url", sa.Text(), nullable=True))
    op.add_column("sources", sa.Column("license", sa.String(length=255), nullable=True))
    op.add_column("sources", sa.Column("origin_tool", sa.String(length=64), nullable=True))
    op.add_column("sources", sa.Column("origin_url", sa.Text(), nullable=True))

    op.create_check_constraint(
        "ck_sources_publisher_name",
        "sources",
        "(publisher_platform IS NULL AND publisher_url IS NULL) OR publisher_name IS NOT NULL",
    )
    op.create_check_constraint(
        "ck_sources_origin_tool",
        "sources",
        "origin_url IS NULL OR origin_tool IS NOT NULL",
    )

    # 3. Restore passive columns and constraints on cases.
    op.add_column(
        "cases",
        sa.Column(
            "topics",
            postgresql.ARRAY(sa.String(length=32)),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
    )
    op.add_column("cases", sa.Column("license", sa.String(length=512), nullable=True))
    op.add_column("cases", sa.Column("origin_tool", sa.String(length=64), nullable=True))
    op.add_column("cases", sa.Column("origin_url", sa.Text(), nullable=True))
    op.add_column("cases", sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("cases", sa.Column("withdrawn_reason", sa.Text(), nullable=True))

    op.create_check_constraint(
        "ck_cases_origin_tool",
        "cases",
        "origin_url IS NULL OR origin_tool IS NOT NULL",
    )
    op.create_check_constraint(
        "ck_cases_withdrawn_pair",
        "cases",
        "(withdrawn_at IS NULL) = (withdrawn_reason IS NULL)"
        " AND (withdrawn_reason IS NULL OR btrim(withdrawn_reason) <> '')",
    )

    # 4. Restore passive columns, constraints, and index on events.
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

    # 5. Recreate the four passive tables.
    op.create_table(
        "case_tags",
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("tag_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tag_id"], ["tags.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("case_id", "tag_id"),
    )
    op.create_index("ix_case_tags_tag_id", "case_tags", ["tag_id"])

    op.create_table(
        "case_conflicts",
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("conflict_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["conflict_id"], ["conflicts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("case_id", "conflict_id"),
    )
    op.create_index("ix_case_conflicts_conflict_id", "case_conflicts", ["conflict_id"])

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

    # 6. Restore scalar fields from osa_extensions['_osa'] and strip the internal key.
    op.execute(
        """
        UPDATE media m
        SET credit = s.osa_extensions -> '_osa' -> 'media' ->> 'credit',
            license = left(s.osa_extensions -> '_osa' -> 'media' ->> 'license', 255)
        FROM sources s
        WHERE m.source_id = s.id
          AND s.osa_extensions ? '_osa'
          AND (s.osa_extensions -> '_osa') ? 'media'
        """
    )
    op.execute(
        """
        UPDATE media m
        SET credit = e.osa_extensions -> '_osa' -> 'proof_media' -> lower(m.sha256) ->> 'credit',
            license = left(
                e.osa_extensions -> '_osa' -> 'proof_media' -> lower(m.sha256) ->> 'license',
                255
            )
        FROM events e
        WHERE m.event_id = e.id
          AND e.osa_extensions ? '_osa'
          AND (e.osa_extensions -> '_osa' -> 'proof_media') ? lower(m.sha256)
        """
    )
    op.execute(
        """
        UPDATE sources
        SET publisher_name = left(osa_extensions -> '_osa' -> 'publisher' ->> 'name', 255),
            publisher_platform = left(osa_extensions -> '_osa' -> 'publisher' ->> 'platform', 64),
            publisher_url = osa_extensions -> '_osa' -> 'publisher' ->> 'url',
            license = left(osa_extensions -> '_osa' ->> 'license', 255),
            origin_tool = left(osa_extensions -> '_osa' -> 'origin' ->> 'tool', 64),
            origin_url = osa_extensions -> '_osa' -> 'origin' ->> 'url',
            osa_extensions = osa_extensions - '_osa'
        WHERE osa_extensions IS NOT NULL
          AND osa_extensions ? '_osa'
        """
    )
    op.execute(
        """
        UPDATE cases
        SET topics = CASE
                WHEN jsonb_typeof(osa_extensions -> '_osa' -> 'topics') = 'array' THEN
                    COALESCE(
                        (
                            SELECT array_agg(left(value, 32))
                            FROM jsonb_array_elements_text(
                                osa_extensions -> '_osa' -> 'topics'
                            ) AS t(value)
                        ),
                        '{}'::varchar[]
                    )
                ELSE '{}'::varchar[]
            END,
            license = left(osa_extensions -> '_osa' ->> 'license', 512),
            origin_tool = left(osa_extensions -> '_osa' -> 'origin' ->> 'tool', 64),
            origin_url = osa_extensions -> '_osa' -> 'origin' ->> 'url',
            osa_extensions = osa_extensions - '_osa'
        WHERE osa_extensions ? '_osa'
        """
    )
    op.execute(
        """
        UPDATE events
        SET location_confidence = osa_extensions -> '_osa' -> 'location' ->> 'confidence',
            location_radius_m = NULLIF(
                osa_extensions -> '_osa' -> 'location' ->> 'radius_m', ''
            )::double precision,
            location_footprint = CASE
                WHEN jsonb_typeof(osa_extensions -> '_osa' -> 'location' -> 'footprint') = 'object'
                THEN ST_SetSRID(
                    ST_GeomFromGeoJSON(
                        (osa_extensions -> '_osa' -> 'location' -> 'footprint')::text
                    ),
                    4326
                )
                ELSE NULL
            END,
            topics = CASE
                WHEN jsonb_typeof(osa_extensions -> '_osa' -> 'topics') = 'array' THEN
                    COALESCE(
                        (
                            SELECT array_agg(left(value, 32))
                            FROM jsonb_array_elements_text(
                                osa_extensions -> '_osa' -> 'topics'
                            ) AS t(value)
                        ),
                        '{}'::varchar[]
                    )
                ELSE '{}'::varchar[]
            END,
            license = left(osa_extensions -> '_osa' ->> 'license', 512),
            origin_tool = left(osa_extensions -> '_osa' -> 'origin' ->> 'tool', 64),
            origin_url = osa_extensions -> '_osa' -> 'origin' ->> 'url',
            osa_extensions = osa_extensions - '_osa'
        WHERE osa_extensions ? '_osa'
        """
    )

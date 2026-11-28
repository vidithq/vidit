"""share sources via event_sources and align sources with OSA 0.3.0

Revision ID: c2d4e6f8a0b2
Revises: a1c3e5f7b9d1
Create Date: 2026-11-28 21:00:00.000000

Moves event ownership, per-event ``role`` (replacing ``level``) and ``position`` onto the new
``event_sources`` join table so one source can support several events with distinct roles.
Replaces ``sources.kind`` with nullable 8-value ``capture_device``, adds OSA metadata columns
(``osa_id``, ``publisher_*``, ``license``, ``origin_*``, ``osa_extensions``), and adds
``posted_at_precision`` and ``archive_provider`` to ``source_links`` while allowing archived
copies without an ``archived_at`` timestamp.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c2d4e6f8a0b2"
down_revision: str | None = "a1c3e5f7b9d1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CAPTURE_DEVICES = (
    "smartphone",
    "camera",
    "static_camera",
    "drone",
    "aircraft",
    "satellite",
    "dashcam",
    "body_cam",
)
_LEGACY_SOURCE_KINDS = (*_CAPTURE_DEVICES, "article", "official_statement", "other", "unknown")


def _in_sql(values: Sequence[str]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def upgrade() -> None:
    op.create_table(
        "event_sources",
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(length=10), nullable=True),
        sa.Column("position", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
        sa.CheckConstraint(
            "role IS NULL OR role IN ('direct', 'indirect', 'context')",
            name="ck_event_sources_role_valid",
        ),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_id"], ["sources.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("event_id", "source_id"),
    )
    op.create_index("ix_event_sources_source_id", "event_sources", ["source_id"])

    op.execute(
        """
        INSERT INTO event_sources (event_id, source_id, role, position)
        SELECT event_id, id, level, position
        FROM sources
        WHERE event_id IS NOT NULL
        """
    )

    op.add_column("sources", sa.Column("osa_id", sa.Uuid(), nullable=True))
    op.add_column("sources", sa.Column("capture_device", sa.String(length=20), nullable=True))
    op.add_column("sources", sa.Column("publisher_name", sa.String(length=255), nullable=True))
    op.add_column("sources", sa.Column("publisher_platform", sa.String(length=64), nullable=True))
    op.add_column("sources", sa.Column("publisher_url", sa.Text(), nullable=True))
    op.add_column("sources", sa.Column("license", sa.String(length=255), nullable=True))
    op.add_column("sources", sa.Column("origin_tool", sa.String(length=64), nullable=True))
    op.add_column("sources", sa.Column("origin_url", sa.Text(), nullable=True))
    op.add_column(
        "sources",
        sa.Column("osa_extensions", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )

    op.execute(
        f"""
        UPDATE sources
        SET capture_device = CASE
            WHEN kind IN ({_in_sql(_CAPTURE_DEVICES)}) THEN kind
            ELSE NULL
        END
        """
    )

    op.drop_constraint("ck_sources_one_owner", "sources", type_="check")
    op.drop_constraint("ck_sources_site_capture", "sources", type_="check")
    op.drop_constraint("ck_sources_level_valid", "sources", type_="check")
    op.drop_constraint("ck_sources_kind_valid", "sources", type_="check")
    op.drop_index("ix_sources_event_id", table_name="sources")
    op.drop_column("sources", "event_id")
    op.drop_column("sources", "level")
    op.drop_column("sources", "position")
    op.drop_column("sources", "kind")

    op.create_index("ix_sources_osa_id", "sources", ["osa_id"])
    op.create_check_constraint(
        "ck_sources_capture_device_valid",
        "sources",
        f"capture_device IS NULL OR capture_device IN ({_in_sql(_CAPTURE_DEVICES)})",
    )
    op.create_check_constraint(
        "ck_sources_site_capture",
        "sources",
        "site_id IS NULL OR (capture_device = 'satellite' AND captured_at IS NOT NULL)",
    )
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

    op.add_column(
        "source_links",
        sa.Column(
            "posted_at_precision",
            sa.String(length=10),
            server_default=sa.text("'instant'"),
            nullable=False,
        ),
    )
    op.add_column("source_links", sa.Column("archive_provider", sa.String(length=20), nullable=True))
    op.execute(
        r"""
        UPDATE source_links
        SET archive_provider = CASE
            WHEN lower(substring(snapshot_url FROM '^https?://([^/?#:]+)')) = 'web.archive.org'
                THEN 'wayback'
            WHEN lower(substring(snapshot_url FROM '^https?://([^/?#:]+)')) IN (
                'archive.today', 'archive.ph', 'archive.is',
                'archive.md', 'archive.li', 'archive.vn'
            ) THEN 'archive_today'
            WHEN lower(substring(snapshot_url FROM '^https?://([^/?#:]+)')) = 'ghostarchive.org'
                THEN 'ghostarchive'
            ELSE 'other'
        END
        WHERE snapshot_url IS NOT NULL
        """
    )
    op.drop_constraint("ck_source_links_archive_stamp", "source_links", type_="check")
    op.create_check_constraint(
        "ck_source_links_posted_at_precision_valid",
        "source_links",
        "posted_at_precision IN ('instant', 'day')",
    )
    op.create_check_constraint(
        "ck_source_links_archive_provider_valid",
        "source_links",
        "archive_provider IS NULL"
        " OR archive_provider IN ('wayback', 'archive_today', 'ghostarchive', 'other')",
    )
    op.create_check_constraint(
        "ck_source_links_archive_stamp",
        "source_links",
        "(snapshot_url IS NULL) = (archive_provider IS NULL)"
        " AND (archived_at IS NULL OR snapshot_url IS NOT NULL)",
    )


def downgrade() -> None:
    op.drop_constraint("ck_source_links_archive_stamp", "source_links", type_="check")
    op.drop_constraint("ck_source_links_archive_provider_valid", "source_links", type_="check")
    op.drop_constraint("ck_source_links_posted_at_precision_valid", "source_links", type_="check")
    op.execute(
        """
        UPDATE source_links
        SET archived_at = created_at
        WHERE snapshot_url IS NOT NULL AND archived_at IS NULL
        """
    )
    op.create_check_constraint(
        "ck_source_links_archive_stamp",
        "source_links",
        "(snapshot_url IS NULL) = (archived_at IS NULL)",
    )
    op.drop_column("source_links", "archive_provider")
    op.drop_column("source_links", "posted_at_precision")

    op.drop_constraint("ck_sources_origin_tool", "sources", type_="check")
    op.drop_constraint("ck_sources_publisher_name", "sources", type_="check")
    op.drop_constraint("ck_sources_site_capture", "sources", type_="check")
    op.drop_constraint("ck_sources_capture_device_valid", "sources", type_="check")
    op.drop_index("ix_sources_osa_id", table_name="sources")

    op.add_column("sources", sa.Column("event_id", sa.Uuid(), nullable=True))
    op.add_column("sources", sa.Column("level", sa.String(length=10), nullable=True))
    op.add_column(
        "sources",
        sa.Column("position", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
    )
    op.add_column("sources", sa.Column("kind", sa.String(length=20), nullable=True))

    op.execute(
        """
        UPDATE sources s
        SET event_id = es.event_id,
            level = COALESCE(es.role, 'context'),
            position = es.position
        FROM (
            SELECT DISTINCT ON (source_id) source_id, event_id, role, position
            FROM event_sources
            ORDER BY source_id, position, event_id
        ) es
        WHERE s.id = es.source_id
        """
    )
    op.execute("UPDATE sources SET level = 'context' WHERE level IS NULL")
    op.execute("UPDATE sources SET kind = COALESCE(capture_device, 'unknown')")
    op.execute("DELETE FROM sources WHERE event_id IS NULL AND site_id IS NULL")

    op.alter_column("sources", "level", existing_type=sa.String(length=10), nullable=False)
    op.alter_column("sources", "kind", existing_type=sa.String(length=20), nullable=False)
    op.create_foreign_key(
        "sources_event_id_fkey", "sources", "events", ["event_id"], ["id"], ondelete="CASCADE"
    )
    op.create_index("ix_sources_event_id", "sources", ["event_id"])
    op.create_check_constraint(
        "ck_sources_level_valid", "sources", "level IN ('direct', 'indirect', 'context')"
    )
    op.create_check_constraint(
        "ck_sources_kind_valid",
        "sources",
        f"kind IN ({_in_sql(_LEGACY_SOURCE_KINDS)})",
    )
    op.create_check_constraint(
        "ck_sources_one_owner", "sources", "num_nonnulls(event_id, site_id) = 1"
    )
    op.create_check_constraint(
        "ck_sources_site_capture",
        "sources",
        "site_id IS NULL OR (kind = 'satellite' AND level = 'context' AND captured_at IS NOT NULL)",
    )

    op.drop_column("sources", "osa_extensions")
    op.drop_column("sources", "origin_url")
    op.drop_column("sources", "origin_tool")
    op.drop_column("sources", "license")
    op.drop_column("sources", "publisher_url")
    op.drop_column("sources", "publisher_platform")
    op.drop_column("sources", "publisher_name")
    op.drop_column("sources", "capture_device")
    op.drop_column("sources", "osa_id")

    op.drop_index("ix_event_sources_source_id", table_name="event_sources")
    op.drop_table("event_sources")

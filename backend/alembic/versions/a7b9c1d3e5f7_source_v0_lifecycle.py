"""drop is_standalone and model draft sources as v0

Revision ID: a7b9c1d3e5f7
Revises: f6a8b0c2d4e6
Create Date: 2026-12-09 20:00:00.000000

Sets ``version_no = 0`` on existing live non-site, non-standalone heads that are cited by at
least one live ``draft`` event and not cited by any ``geolocated`` event across any of their
versions, drops ``sources.is_standalone`` and its constraints/index, adds
``ck_sources_version_no_nonnegative``, updates ``ck_sources_head_fields``, and replaces the
catalog partial index with ``ix_sources_public_created``.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a7b9c1d3e5f7"
down_revision: str | None = "f6a8b0c2d4e6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_check_constraint(
        "ck_sources_version_no_nonnegative",
        "sources",
        "version_no >= 0",
    )

    op.execute(
        """
        UPDATE sources AS s
        SET version_no = 0
        WHERE s.head_id IS NULL
          AND s.site_id IS NULL
          AND s.deleted_at IS NULL
          AND s.is_standalone IS FALSE
          AND s.version_no = 1
          AND NOT EXISTS (
              SELECT 1
              FROM sources AS v
              WHERE v.head_id = s.id
          )
          AND EXISTS (
              SELECT 1
              FROM event_sources AS es
              JOIN events AS e ON e.id = es.event_id
              WHERE es.source_id = s.id
                AND e.deleted_at IS NULL
                AND e.status = 'draft'
          )
          AND NOT EXISTS (
              SELECT 1
              FROM event_sources AS es
              JOIN events AS e ON e.id = es.event_id
              JOIN sources AS sv ON sv.id = es.source_id
              WHERE (sv.id = s.id OR sv.head_id = s.id)
                AND e.status = 'geolocated'
          )
        """
    )

    op.drop_index(
        "ix_sources_standalone_created",
        table_name="sources",
        postgresql_where=sa.text(
            "is_standalone IS TRUE AND deleted_at IS NULL AND hidden_at IS NULL"
        ),
    )
    op.drop_constraint("ck_sources_site_not_standalone", "sources", type_="check")
    op.drop_constraint("ck_sources_head_fields", "sources", type_="check")
    op.drop_column("sources", "is_standalone")

    op.create_check_constraint(
        "ck_sources_head_fields",
        "sources",
        "head_id IS NULL OR (site_id IS NULL AND osa_id IS NULL)",
    )
    op.create_index(
        "ix_sources_public_created",
        "sources",
        ["created_at", "id"],
        unique=False,
        postgresql_where=sa.text(
            "site_id IS NULL AND head_id IS NULL AND deleted_at IS NULL AND hidden_at IS NULL"
        ),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_sources_public_created",
        table_name="sources",
        postgresql_where=sa.text(
            "site_id IS NULL AND head_id IS NULL AND deleted_at IS NULL AND hidden_at IS NULL"
        ),
    )
    op.drop_constraint("ck_sources_head_fields", "sources", type_="check")

    op.add_column(
        "sources",
        sa.Column("is_standalone", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )

    # Restore standalone flag on validated non-site heads, then shift any lineage containing v0 up
    # by 1 so every row holds a positive version number without colliding within a lineage.
    op.execute(
        """
        UPDATE sources
        SET is_standalone = true
        WHERE head_id IS NULL
          AND site_id IS NULL
          AND version_no >= 1
        """
    )
    op.execute(
        """
        UPDATE sources
        SET version_no = version_no + 1
        WHERE COALESCE(head_id, id) IN (
            SELECT DISTINCT COALESCE(head_id, id)
            FROM sources
            WHERE version_no = 0
        )
        """
    )

    op.drop_constraint("ck_sources_version_no_nonnegative", "sources", type_="check")
    op.create_check_constraint(
        "ck_sources_site_not_standalone",
        "sources",
        "site_id IS NULL OR is_standalone IS FALSE",
    )
    op.create_check_constraint(
        "ck_sources_head_fields",
        "sources",
        "head_id IS NULL OR (site_id IS NULL AND is_standalone IS FALSE AND osa_id IS NULL)",
    )
    op.create_index(
        "ix_sources_standalone_created",
        "sources",
        ["created_at", "id"],
        unique=False,
        postgresql_where=sa.text(
            "is_standalone IS TRUE AND deleted_at IS NULL AND hidden_at IS NULL"
        ),
    )

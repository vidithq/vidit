"""add standalone source fields, indexes, owner backfill, and source content reports

Revision ID: c1d3e5f7a9b1
Revises: a9c1e3f5b7d9
Create Date: 2026-11-29 22:40:00.000000

Adds ``owner_id``, ``is_standalone``, ``copied_from_source_id``, ``deleted_at``,
and ``hidden_at`` to ``sources``, backfills ``sources.owner_id`` for existing
non-site sources from their events and cases, adds the source FTS and lookup
indexes, and adds ``source_id`` to ``content_reports``.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c1d3e5f7a9b1"
down_revision: str | None = "a9c1e3f5b7d9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("sources", sa.Column("owner_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "sources_owner_id_fkey",
        "sources",
        "users",
        ["owner_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column(
        "sources",
        sa.Column(
            "is_standalone",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )
    op.add_column("sources", sa.Column("copied_from_source_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "sources_copied_from_source_id_fkey",
        "sources",
        "sources",
        ["copied_from_source_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column("sources", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("sources", sa.Column("hidden_at", sa.DateTime(timezone=True), nullable=True))

    op.create_check_constraint(
        "ck_sources_site_not_standalone",
        "sources",
        "site_id IS NULL OR is_standalone IS FALSE",
    )
    op.create_index(
        "ix_sources_owner_id",
        "sources",
        ["owner_id"],
        unique=False,
        postgresql_where=sa.text("owner_id IS NOT NULL"),
    )
    op.create_index(
        "ix_sources_copied_from_source_id",
        "sources",
        ["copied_from_source_id"],
        unique=False,
        postgresql_where=sa.text("copied_from_source_id IS NOT NULL"),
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
    op.execute(
        "CREATE INDEX ix_sources_search_fts ON sources USING GIN "
        "(to_tsvector('simple_unaccent'::regconfig,"
        " COALESCE(title, ''::character varying)::text))"
    )

    # Backfill owner_id on existing non-site sources from linked events (preferring live events),
    # then from linked cases for sources that exist only on a case.
    op.execute(
        """
        UPDATE sources s
        SET owner_id = sub.owner_id
        FROM (
            SELECT DISTINCT ON (es.source_id) es.source_id, e.owner_id
            FROM event_sources es
            JOIN events e ON e.id = es.event_id
            ORDER BY es.source_id, (e.deleted_at IS NOT NULL), e.created_at ASC, e.id ASC
        ) sub
        WHERE s.id = sub.source_id
          AND s.site_id IS NULL
          AND s.owner_id IS NULL
        """
    )
    op.execute(
        """
        UPDATE sources s
        SET owner_id = sub.owner_id
        FROM (
            SELECT DISTINCT ON (cs.source_id) cs.source_id, c.owner_id
            FROM case_sources cs
            JOIN cases c ON c.id = cs.case_id
            ORDER BY cs.source_id, (c.deleted_at IS NOT NULL), c.created_at ASC, c.id ASC
        ) sub
        WHERE s.id = sub.source_id
          AND s.site_id IS NULL
          AND s.owner_id IS NULL
        """
    )

    op.add_column("content_reports", sa.Column("source_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "content_reports_source_id_fkey",
        "content_reports",
        "sources",
        ["source_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_content_reports_source_id", "content_reports", ["source_id"], unique=False)
    op.drop_constraint("ck_content_reports_one_target", "content_reports", type_="check")
    op.create_check_constraint(
        "ck_content_reports_one_target",
        "content_reports",
        "num_nonnulls(event_id, case_id, site_id, source_id) <= 1",
    )


def downgrade() -> None:
    op.drop_constraint("ck_content_reports_one_target", "content_reports", type_="check")
    op.execute("UPDATE content_reports SET source_id = NULL WHERE source_id IS NOT NULL")
    op.create_check_constraint(
        "ck_content_reports_one_target",
        "content_reports",
        "num_nonnulls(event_id, case_id, site_id) <= 1",
    )
    op.drop_index("ix_content_reports_source_id", table_name="content_reports")
    op.drop_constraint("content_reports_source_id_fkey", "content_reports", type_="foreignkey")
    op.drop_column("content_reports", "source_id")

    op.drop_index("ix_sources_search_fts", table_name="sources")
    op.drop_index("ix_sources_standalone_created", table_name="sources")
    op.drop_index("ix_sources_copied_from_source_id", table_name="sources")
    op.drop_index("ix_sources_owner_id", table_name="sources")
    op.drop_constraint("ck_sources_site_not_standalone", "sources", type_="check")
    op.drop_column("sources", "hidden_at")
    op.drop_column("sources", "deleted_at")
    op.drop_constraint("sources_copied_from_source_id_fkey", "sources", type_="foreignkey")
    op.drop_column("sources", "copied_from_source_id")
    op.drop_column("sources", "is_standalone")
    op.drop_constraint("sources_owner_id_fkey", "sources", type_="foreignkey")
    op.drop_column("sources", "owner_id")

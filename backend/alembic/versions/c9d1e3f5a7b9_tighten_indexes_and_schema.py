"""Tighten indexes, drop unused conflict end_year, use composite PK on event_site_links, and switch audit_log.target to JSONB.

Revision ID: c9d1e3f5a7b9
Revises: b8c0d2e4f6a8
Create Date: 2026-12-10 15:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c9d1e3f5a7b9"
down_revision: str | Sequence[str] | None = "b8c0d2e4f6a8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Add missing indexes on search, junction tables, and FK lookup paths.
    op.create_index(
        "ix_events_search_fts",
        "events",
        [
            sa.text(
                "to_tsvector('simple_unaccent'::regconfig,"
                " COALESCE(title, ''::character varying)::text)"
            )
        ],
        unique=False,
        postgresql_using="gin",
    )
    op.create_index("ix_event_tags_tag_id", "event_tags", ["tag_id"], unique=False)
    op.create_index(
        "ix_event_conflicts_conflict_id", "event_conflicts", ["conflict_id"], unique=False
    )
    op.create_index("ix_invite_codes_used_by_id", "invite_codes", ["used_by_id"], unique=False)
    op.create_index(
        "ix_approval_requests_event_id", "approval_requests", ["event_id"], unique=False
    )

    # Drop indexes strictly shadowed by composite or unique partial indexes.
    op.drop_index("ix_assist_runs_user_id", table_name="assist_runs")
    op.drop_index("ix_events_created_at", table_name="events")
    op.drop_index("ix_events_osa_id", table_name="events")
    op.drop_index("ix_cases_osa_id", table_name="cases")

    # Drop unused conflicts.end_year and retire the unused 'seed' origin value.
    op.execute("UPDATE conflicts SET origin = 'manual' WHERE origin = 'seed'")
    op.drop_constraint("ck_conflicts_origin_valid", "conflicts", type_="check")
    op.create_check_constraint(
        "ck_conflicts_origin_valid",
        "conflicts",
        "origin IN ('sync', 'manual')",
    )
    op.drop_column("conflicts", "end_year")

    # Replace unused surrogate PK on event_site_links with composite PK (event_id, site_id).
    op.drop_constraint("event_site_links_pkey", "event_site_links", type_="primary")
    op.drop_constraint("uq_event_site_links_event_site", "event_site_links", type_="unique")
    op.drop_column("event_site_links", "id")
    op.create_primary_key("event_site_links_pkey", "event_site_links", ["event_id", "site_id"])

    # Switch audit_log.target from JSON to JSONB to match every other JSON column and SQL lookups.
    op.alter_column(
        "audit_log",
        "target",
        existing_type=sa.JSON(),
        type_=postgresql.JSONB(astext_type=sa.Text()),
        existing_nullable=True,
        postgresql_using="target::jsonb",
    )


def downgrade() -> None:
    op.alter_column(
        "audit_log",
        "target",
        existing_type=postgresql.JSONB(astext_type=sa.Text()),
        type_=sa.JSON(),
        existing_nullable=True,
        postgresql_using="target::json",
    )

    op.drop_constraint("event_site_links_pkey", "event_site_links", type_="primary")
    op.add_column(
        "event_site_links",
        sa.Column(
            "id",
            sa.Uuid(),
            nullable=False,
            server_default=sa.text("gen_random_uuid()"),
        ),
    )
    op.alter_column("event_site_links", "id", server_default=None)
    op.create_primary_key("event_site_links_pkey", "event_site_links", ["id"])
    op.create_unique_constraint(
        "uq_event_site_links_event_site", "event_site_links", ["event_id", "site_id"]
    )

    op.add_column("conflicts", sa.Column("end_year", sa.Integer(), nullable=True))
    op.drop_constraint("ck_conflicts_origin_valid", "conflicts", type_="check")
    op.create_check_constraint(
        "ck_conflicts_origin_valid",
        "conflicts",
        "origin IN ('sync', 'seed', 'manual')",
    )

    op.create_index("ix_cases_osa_id", "cases", ["osa_id"], unique=False)
    op.create_index("ix_events_osa_id", "events", ["osa_id"], unique=False)
    op.create_index("ix_events_created_at", "events", ["created_at"], unique=False)
    op.create_index("ix_assist_runs_user_id", "assist_runs", ["user_id"], unique=False)

    op.drop_index("ix_approval_requests_event_id", table_name="approval_requests")
    op.drop_index("ix_invite_codes_used_by_id", table_name="invite_codes")
    op.drop_index("ix_event_conflicts_conflict_id", table_name="event_conflicts")
    op.drop_index("ix_event_tags_tag_id", table_name="event_tags")
    op.drop_index("ix_events_search_fts", table_name="events", postgresql_using="gin")

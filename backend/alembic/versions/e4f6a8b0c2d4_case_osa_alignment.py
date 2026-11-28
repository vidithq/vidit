"""align cases with OSA 0.3.0 metadata and join tables

Revision ID: e4f6a8b0c2d4
Revises: c2d4e6f8a0b2
Create Date: 2026-11-28 22:00:00.000000

Adds OSA metadata columns (``topics``, ``license``, ``origin_tool``, ``origin_url``,
``withdrawn_at``, ``withdrawn_reason``, ``osa_id``, ``osa_extensions``) and their
constraints and indexes to ``cases``, and creates the ``case_sources``, ``case_tags``,
and ``case_conflicts`` join tables.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e4f6a8b0c2d4"
down_revision: str | None = "c2d4e6f8a0b2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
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
    op.add_column("cases", sa.Column("osa_id", sa.Uuid(), nullable=True))
    op.add_column(
        "cases",
        sa.Column(
            "osa_extensions",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )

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
    op.create_index("ix_cases_osa_id", "cases", ["osa_id"])
    op.create_index(
        "uq_cases_owner_osa_id",
        "cases",
        ["owner_id", "osa_id"],
        unique=True,
        postgresql_where=sa.text("osa_id IS NOT NULL"),
    )

    op.create_table(
        "case_sources",
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "added_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "osa_extensions",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_id"], ["sources.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("case_id", "source_id"),
    )
    op.create_index("ix_case_sources_source_id", "case_sources", ["source_id"])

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


def downgrade() -> None:
    op.drop_index("ix_case_conflicts_conflict_id", table_name="case_conflicts")
    op.drop_table("case_conflicts")

    op.drop_index("ix_case_tags_tag_id", table_name="case_tags")
    op.drop_table("case_tags")

    op.drop_index("ix_case_sources_source_id", table_name="case_sources")
    op.drop_table("case_sources")

    op.drop_index("uq_cases_owner_osa_id", table_name="cases")
    op.drop_index("ix_cases_osa_id", table_name="cases")
    op.drop_constraint("ck_cases_withdrawn_pair", "cases", type_="check")
    op.drop_constraint("ck_cases_origin_tool", "cases", type_="check")

    op.drop_column("cases", "osa_extensions")
    op.drop_column("cases", "osa_id")
    op.drop_column("cases", "withdrawn_reason")
    op.drop_column("cases", "withdrawn_at")
    op.drop_column("cases", "origin_url")
    op.drop_column("cases", "origin_tool")
    op.drop_column("cases", "license")
    op.drop_column("cases", "topics")

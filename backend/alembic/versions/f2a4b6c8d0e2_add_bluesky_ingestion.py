"""Add Bluesky handle/DID linking, event detection URIs, origin value, and bot queue tables.

Revision ID: f2a4b6c8d0e2
Revises: e1f3a5b7c9d1
Create Date: 2026-12-10 21:45:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "f2a4b6c8d0e2"
down_revision: str | Sequence[str] | None = "e1f3a5b7c9d1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("users", sa.Column("bluesky_handle", sa.String(length=255), nullable=True))
    op.add_column("users", sa.Column("bluesky_did", sa.String(length=255), nullable=True))
    op.create_unique_constraint("users_bluesky_handle_key", "users", ["bluesky_handle"])
    op.create_unique_constraint("users_bluesky_did_key", "users", ["bluesky_did"])

    op.add_column("invite_codes", sa.Column("bluesky_handle", sa.String(length=255), nullable=True))
    op.add_column("invite_codes", sa.Column("bluesky_did", sa.String(length=255), nullable=True))

    op.drop_constraint("ck_events_origin_valid", "events", type_="check")
    op.create_check_constraint(
        "ck_events_origin_valid",
        "events",
        "origin IN ('manual', 'x_bot', 'x_archive', 'bluesky_bot', 'azimut', 'osa')",
    )

    op.add_column(
        "event_detections",
        sa.Column("thread_post_uris", postgresql.ARRAY(sa.Text()), nullable=True),
    )
    op.create_index(
        "ix_event_detections_thread_post_uris",
        "event_detections",
        ["thread_post_uris"],
        postgresql_using="gin",
        postgresql_where=sa.text("thread_post_uris IS NOT NULL"),
    )

    op.create_table(
        "bluesky_bot_mentions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("mention_uri", sa.Text(), nullable=False),
        sa.Column("author_did", sa.String(length=255), nullable=False),
        sa.Column("author_handle", sa.String(length=255), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("outcome", sa.String(length=20), nullable=True),
        sa.Column("created_event_count", sa.Integer(), nullable=False),
        sa.Column("reply_uri", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'done', 'failed')",
            name="ck_bluesky_bot_mentions_status_valid",
        ),
        sa.CheckConstraint(
            "outcome IS NULL OR outcome IN "
            "('created', 'updated', 'inherited', 'no_detection', 'no_account', 'skipped', 'self', 'failed')",
            name="ck_bluesky_bot_mentions_outcome_valid",
        ),
        sa.CheckConstraint(
            "(status = 'done') = (outcome IS NOT NULL)",
            name="ck_bluesky_bot_mentions_outcome_done",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("mention_uri"),
    )
    op.create_index(
        "ix_bluesky_bot_mentions_claim",
        "bluesky_bot_mentions",
        ["created_at"],
        postgresql_where=sa.text("status IN ('queued', 'running')"),
    )

    op.create_table(
        "bluesky_bot_cursor",
        sa.Column("id", sa.SmallInteger(), nullable=False),
        sa.Column("newest_indexed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("polled_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("id = 1", name="ck_bluesky_bot_cursor_single_row"),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("bluesky_bot_cursor")
    op.drop_index("ix_bluesky_bot_mentions_claim", table_name="bluesky_bot_mentions")
    op.drop_table("bluesky_bot_mentions")

    op.drop_index("ix_event_detections_thread_post_uris", table_name="event_detections")
    op.drop_column("event_detections", "thread_post_uris")

    op.drop_constraint("ck_events_origin_valid", "events", type_="check")
    op.create_check_constraint(
        "ck_events_origin_valid",
        "events",
        "origin IN ('manual', 'x_bot', 'x_archive', 'azimut', 'osa')",
    )

    op.drop_column("invite_codes", "bluesky_did")
    op.drop_column("invite_codes", "bluesky_handle")

    op.drop_constraint("users_bluesky_did_key", "users", type_="unique")
    op.drop_constraint("users_bluesky_handle_key", "users", type_="unique")
    op.drop_column("users", "bluesky_did")
    op.drop_column("users", "bluesky_handle")

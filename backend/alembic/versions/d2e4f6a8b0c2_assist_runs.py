"""add assist_runs table for optional geolocation assist provider

Revision ID: d2e4f6a8b0c2
Revises: c1d3e5f7a9b1
Create Date: 2026-12-03 16:00:00.000000

Stores geolocation assist runs submitted to an optional external provider,
their progress metadata, structured result summaries, and persisted media keys.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "d2e4f6a8b0c2"
down_revision: str | None = "c1d3e5f7a9b1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "assist_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.Column(
            "status",
            sa.String(length=16),
            server_default=sa.text("'queued'"),
            nullable=False,
        ),
        sa.Column("stage", sa.String(length=24), nullable=True),
        sa.Column("stage_detail", sa.String(length=240), nullable=True),
        sa.Column("progress", sa.Float(), nullable=True),
        sa.Column("outcome", sa.String(length=16), nullable=True),
        sa.Column("provider_job_id", sa.String(length=128), nullable=True),
        sa.Column("source_kind", sa.String(length=16), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=True),
        sa.Column("source_id", sa.Uuid(), nullable=True),
        sa.Column("title", sa.String(length=255), nullable=True),
        sa.Column("context", sa.Text(), nullable=True),
        sa.Column("search_area", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("target_lat", sa.Float(), nullable=True),
        sa.Column("target_lng", sa.Float(), nullable=True),
        sa.Column("result_summary", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("result_osa_key", sa.Text(), nullable=True),
        sa.Column("proof_image_key", sa.Text(), nullable=True),
        sa.Column("thumbnail_key", sa.Text(), nullable=True),
        sa.Column("published_event_id", sa.Uuid(), nullable=True),
        sa.Column("duration_s", sa.Float(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "mode IN ('geolocate', 'prove')",
            name="ck_assist_runs_mode_valid",
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')",
            name="ck_assist_runs_status_valid",
        ),
        sa.CheckConstraint(
            "outcome IS NULL OR outcome IN ('place', 'area', 'none')",
            name="ck_assist_runs_outcome_valid",
        ),
        sa.CheckConstraint(
            "source_kind IN ('link', 'osa', 'source')",
            name="ck_assist_runs_source_kind_valid",
        ),
        sa.ForeignKeyConstraint(["published_event_id"], ["events.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["source_id"], ["sources.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_assist_runs_user_id", "assist_runs", ["user_id"], unique=False)
    op.create_index(
        "ix_assist_runs_user_id_created_at",
        "assist_runs",
        ["user_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_assist_runs_status_created_at",
        "assist_runs",
        ["status", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_assist_runs_status_created_at", table_name="assist_runs")
    op.drop_index("ix_assist_runs_user_id_created_at", table_name="assist_runs")
    op.drop_index("ix_assist_runs_user_id", table_name="assist_runs")
    op.drop_table("assist_runs")

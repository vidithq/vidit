"""add assist run reports

Revision ID: c2e4a6b8d0f3
Revises: b9d1f3a5c7e9
Create Date: 2026-12-20 18:00:00.000000

Adds ``assist_runs.hidden_at`` for the admin takedown and ``content_reports.assist_run_id``
so a report can name an assist run.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c2e4a6b8d0f3"
down_revision: str | None = "b9d1f3a5c7e9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("assist_runs", sa.Column("hidden_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("content_reports", sa.Column("assist_run_id", sa.Uuid(), nullable=True))
    op.create_index(
        op.f("ix_content_reports_assist_run_id"),
        "content_reports",
        ["assist_run_id"],
        unique=False,
    )
    op.create_foreign_key(
        op.f("content_reports_assist_run_id_fkey"),
        "content_reports",
        "assist_runs",
        ["assist_run_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.drop_constraint("ck_content_reports_one_target", "content_reports", type_="check")
    op.create_check_constraint(
        "ck_content_reports_one_target",
        "content_reports",
        "num_nonnulls(event_id, case_id, site_id, source_id, assist_run_id) <= 1",
    )


def downgrade() -> None:
    op.execute("DELETE FROM content_reports WHERE assist_run_id IS NOT NULL")
    op.drop_constraint("ck_content_reports_one_target", "content_reports", type_="check")
    op.create_check_constraint(
        "ck_content_reports_one_target",
        "content_reports",
        "num_nonnulls(event_id, case_id, site_id, source_id) <= 1",
    )
    op.drop_constraint(
        op.f("content_reports_assist_run_id_fkey"), "content_reports", type_="foreignkey"
    )
    op.drop_index(op.f("ix_content_reports_assist_run_id"), table_name="content_reports")
    op.drop_column("content_reports", "assist_run_id")
    op.drop_column("assist_runs", "hidden_at")

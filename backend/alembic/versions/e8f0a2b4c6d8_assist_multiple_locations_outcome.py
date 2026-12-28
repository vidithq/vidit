"""allow multiple_locations assist outcome

Revision ID: e8f0a2b4c6d8
Revises: c7e9f1a3b5d7
Create Date: 2026-12-27 14:20:00.000000

Widens ``assist_runs.outcome`` to 24 characters and allows ``multiple_locations`` in the
outcome check constraint.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e8f0a2b4c6d8"
down_revision: str | None = "c7e9f1a3b5d7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "assist_runs",
        "outcome",
        existing_type=sa.String(length=16),
        type_=sa.String(length=24),
        existing_nullable=True,
    )
    op.drop_constraint("ck_assist_runs_outcome_valid", "assist_runs", type_="check")
    op.create_check_constraint(
        "ck_assist_runs_outcome_valid",
        "assist_runs",
        "outcome IS NULL OR outcome IN ('place', 'area', 'multiple_locations', 'none')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_assist_runs_outcome_valid", "assist_runs", type_="check")
    op.execute(
        "UPDATE assist_runs SET outcome = 'none' WHERE outcome = 'multiple_locations'"
    )
    op.create_check_constraint(
        "ck_assist_runs_outcome_valid",
        "assist_runs",
        "outcome IS NULL OR outcome IN ('place', 'area', 'none')",
    )
    op.alter_column(
        "assist_runs",
        "outcome",
        existing_type=sa.String(length=24),
        type_=sa.String(length=16),
        existing_nullable=True,
    )

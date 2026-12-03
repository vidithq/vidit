"""sources duplicated from

Revision ID: 3f8a1c5d7b92
Revises: 6089f2b7dd95
Create Date: 2026-12-03 09:00:00.000000

Renames ``sources.copied_from_source_id`` to ``duplicated_from_source_id``, with its foreign key
and its index. No data is rewritten.
"""

from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "3f8a1c5d7b92"
down_revision: Union[str, None] = "6089f2b7dd95"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column(
        "sources", "copied_from_source_id", new_column_name="duplicated_from_source_id"
    )
    op.execute(
        "ALTER TABLE sources RENAME CONSTRAINT sources_copied_from_source_id_fkey "
        "TO sources_duplicated_from_source_id_fkey"
    )
    op.execute(
        "ALTER INDEX ix_sources_copied_from_source_id "
        "RENAME TO ix_sources_duplicated_from_source_id"
    )


def downgrade() -> None:
    op.execute(
        "ALTER INDEX ix_sources_duplicated_from_source_id "
        "RENAME TO ix_sources_copied_from_source_id"
    )
    op.execute(
        "ALTER TABLE sources RENAME CONSTRAINT sources_duplicated_from_source_id_fkey "
        "TO sources_copied_from_source_id_fkey"
    )
    op.alter_column(
        "sources", "duplicated_from_source_id", new_column_name="copied_from_source_id"
    )

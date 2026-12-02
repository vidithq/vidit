"""source versions

Revision ID: e4a7c2b9d6f1
Revises: c1d3e5f7a9b1
Create Date: 2026-12-02 10:00:00.000000

Adds ``sources.head_id`` and ``sources.version_no``. Every existing row is a head at
version 1.
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e4a7c2b9d6f1"
down_revision: Union[str, None] = "c1d3e5f7a9b1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("sources", sa.Column("head_id", sa.Uuid(), nullable=True))
    op.add_column(
        "sources",
        sa.Column("version_no", sa.Integer(), server_default=sa.text("1"), nullable=False),
    )
    op.create_foreign_key(None, "sources", "sources", ["head_id"], ["id"], ondelete="CASCADE")
    op.create_check_constraint(
        "ck_sources_head_fields",
        "sources",
        "head_id IS NULL OR (site_id IS NULL AND is_standalone IS FALSE AND osa_id IS NULL)",
    )
    op.create_index(
        "ix_sources_head_id",
        "sources",
        ["head_id"],
        unique=False,
        postgresql_where=sa.text("head_id IS NOT NULL"),
    )


def downgrade() -> None:
    # The earlier schema has no superseded versions: an event that cites one cites its head
    # instead, so it shows the latest content.
    op.execute(
        """
        INSERT INTO event_sources (event_id, source_id, role, position)
        SELECT DISTINCT ON (es.event_id, version.head_id)
               es.event_id, version.head_id, es.role, es.position
        FROM event_sources AS es
        JOIN sources AS version ON version.id = es.source_id
        WHERE version.head_id IS NOT NULL
        ORDER BY es.event_id, version.head_id, version.version_no DESC
        ON CONFLICT DO NOTHING
        """
    )
    op.execute("DELETE FROM sources WHERE head_id IS NOT NULL")
    op.drop_index(
        "ix_sources_head_id", table_name="sources", postgresql_where=sa.text("head_id IS NOT NULL")
    )
    op.drop_constraint("ck_sources_head_fields", "sources", type_="check")
    op.drop_column("sources", "version_no")
    op.drop_column("sources", "head_id")

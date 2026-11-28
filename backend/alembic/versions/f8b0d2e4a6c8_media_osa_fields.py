"""add OSA media fields to media and uploads

Revision ID: f8b0d2e4a6c8
Revises: e6a8c0d2f4b6
Create Date: 2026-11-28 20:40:00.000000

``media`` gains ``original_sha256`` (indexed), ``mime``, ``credit``, and ``license``;
``uploads`` gains ``original_sha256`` and ``mime``. Existing ``media`` and ``uploads``
rows get ``mime`` backfilled from their stored URL or key extension where known.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f8b0d2e4a6c8"
down_revision: str | None = "e6a8c0d2f4b6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _mime_case(expr: str) -> str:
    return rf"""
    CASE
        WHEN {expr} ~ '\.jpe?g$' THEN 'image/jpeg'
        WHEN {expr} ~ '\.png$' THEN 'image/png'
        WHEN {expr} ~ '\.webp$' THEN 'image/webp'
        WHEN {expr} ~ '\.gif$' THEN 'image/gif'
        WHEN {expr} ~ '\.mp4$' THEN 'video/mp4'
        WHEN {expr} ~ '\.webm$' THEN 'video/webm'
        WHEN {expr} ~ '\.mov$' THEN 'video/quicktime'
        WHEN {expr} ~ '\.pdf$' THEN 'application/pdf'
        ELSE NULL
    END
    """


def upgrade() -> None:
    op.add_column("uploads", sa.Column("original_sha256", sa.String(length=64), nullable=True))
    op.add_column("uploads", sa.Column("mime", sa.String(length=100), nullable=True))

    op.add_column("media", sa.Column("original_sha256", sa.String(length=64), nullable=True))
    op.add_column("media", sa.Column("mime", sa.String(length=100), nullable=True))
    op.add_column("media", sa.Column("credit", sa.Text(), nullable=True))
    op.add_column("media", sa.Column("license", sa.String(length=255), nullable=True))
    op.create_index("ix_media_original_sha256", "media", ["original_sha256"], unique=False)

    op.execute(
        f"UPDATE media SET mime = {_mime_case("lower(split_part(split_part(storage_url, '?', 1), '#', 1))")}"
    )
    op.execute(f"UPDATE uploads SET mime = {_mime_case('lower(storage_key)')}")


def downgrade() -> None:
    op.drop_index("ix_media_original_sha256", table_name="media")
    op.drop_column("media", "license")
    op.drop_column("media", "credit")
    op.drop_column("media", "mime")
    op.drop_column("media", "original_sha256")
    op.drop_column("uploads", "mime")
    op.drop_column("uploads", "original_sha256")

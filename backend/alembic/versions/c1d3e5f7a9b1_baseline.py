"""baseline

Revision ID: c1d3e5f7a9b1
Revises:
Create Date: 2026-12-01 21:33:02.090756

The single starting point of the migration chain. It builds the whole schema in one step
and carries the revision id of the last incremental migration it replaces, so a database
already at ``c1d3e5f7a9b1`` runs nothing. A database at an older revision must first reach
``c1d3e5f7a9b1`` with a release that still ships the incremental migrations.

Beyond the tables and indexes: the ``postgis``, ``unaccent`` and ``pg_trgm`` extensions, the
``simple_unaccent`` text search configuration, and the conflict escape row.

Column order, three server defaults (``conflicts.is_ongoing``, ``follows.created_at``,
``users.is_admin``) and the five ``fk_*`` foreign key names follow the chain this file
replaces, not the models, so the schema is identical to one the chain built.
"""

import uuid
from datetime import UTC, datetime
from typing import Sequence, Union

import geoalchemy2
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import insert as pg_insert

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c1d3e5f7a9b1"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Mirrors app.models.conflict.CONFLICT_ESCAPE_NAME; change both. Not imported, so a later
# change to the models cannot alter this migration.
CONFLICT_ESCAPE_NAME = "Other"

_conflicts = sa.table(
    "conflicts",
    sa.column("id", sa.Uuid()),
    sa.column("name", sa.String()),
    sa.column("is_ongoing", sa.Boolean()),
    sa.column("origin", sa.String()),
    sa.column("created_at", sa.DateTime(timezone=True)),
)


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS postgis")
    op.execute("CREATE EXTENSION IF NOT EXISTS unaccent")
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute("CREATE TEXT SEARCH CONFIGURATION simple_unaccent (COPY = simple)")
    op.execute(
        "ALTER TEXT SEARCH CONFIGURATION simple_unaccent ALTER MAPPING FOR "
        "asciiword, asciihword, hword_asciipart, word, hword, hword_part WITH unaccent, simple"
    )

    op.create_table(
        "bot_catch_up_cursor",
        sa.Column("id", sa.SmallInteger(), nullable=False),
        sa.Column("newest_post_id", sa.BigInteger(), nullable=True),
        sa.Column("pulled_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("id = 1", name="ck_bot_catch_up_cursor_single_row"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "bot_mentions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("mention_post_id", sa.BigInteger(), nullable=False),
        sa.Column("author_x_handle", sa.String(length=50), nullable=False),
        sa.Column("outcome", sa.String(length=20), nullable=True),
        sa.Column("created_event_count", sa.Integer(), nullable=False),
        sa.Column("reply_post_id", sa.BigInteger(), nullable=True),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "(status = 'done') = (outcome IS NOT NULL)", name="ck_bot_mentions_outcome_done"
        ),
        sa.CheckConstraint(
            "outcome IS NULL OR outcome IN ('created', 'updated', 'requested', 'inherited', 'no_detection', 'no_account', 'skipped', 'self', 'failed')",
            name="ck_bot_mentions_outcome_valid",
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'done', 'failed')", name="ck_bot_mentions_status_valid"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("mention_post_id"),
    )
    op.create_index(
        "ix_bot_mentions_claim",
        "bot_mentions",
        ["created_at"],
        unique=False,
        postgresql_where=sa.text("status IN ('queued', 'running')"),
    )
    op.create_table(
        "conflicts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("wikidata_id", sa.String(length=20), nullable=True),
        sa.Column("start_year", sa.Integer(), nullable=True),
        sa.Column("end_year", sa.Integer(), nullable=True),
        sa.Column("tier", sa.String(length=10), nullable=True),
        sa.Column("is_ongoing", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("origin", sa.String(length=20), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "origin IN ('sync', 'seed', 'manual')", name="ck_conflicts_origin_valid"
        ),
        sa.CheckConstraint(
            "tier IS NULL OR tier IN ('major', 'minor', 'conflict')", name="ck_conflicts_tier_valid"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name"),
        sa.UniqueConstraint("wikidata_id"),
    )
    op.create_table(
        "tags",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name"),
    )
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("username", sa.String(length=50), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("is_admin", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("bio", sa.Text(), nullable=True),
        sa.Column("avatar_url", sa.Text(), nullable=True),
        sa.Column(
            "external_links",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("token_version", sa.Integer(), server_default="0", nullable=False),
        sa.Column("x_handle", sa.String(length=50), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "is_invite_minting_enabled",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("email"),
        sa.UniqueConstraint("username"),
        sa.UniqueConstraint("x_handle"),
    )
    op.create_index(
        "ix_users_live",
        "users",
        ["created_at"],
        unique=False,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index(
        "ix_users_search_fts",
        "users",
        [
            sa.literal_column(
                "to_tsvector('simple_unaccent'::regconfig, (COALESCE(username, ''::character varying)::text || ' '::text) || COALESCE(bio, ''::text))"
            )
        ],
        unique=False,
        postgresql_using="gin",
    )
    op.create_table(
        "api_tokens",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("prefix", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash", name="uq_api_tokens_token_hash"),
    )
    op.create_index("ix_api_tokens_user_id", "api_tokens", ["user_id"], unique=False)
    op.create_table(
        "archive_import_jobs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("zip_key", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("estimated_post_count", sa.Integer(), nullable=True),
        sa.Column("processed_detection_count", sa.Integer(), nullable=False),
        sa.Column("detection_count", sa.Integer(), nullable=True),
        sa.Column("created_count", sa.Integer(), nullable=False),
        sa.Column("skipped_count", sa.Integer(), nullable=False),
        sa.Column("failed_count", sa.Integer(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_count", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'done', 'failed')",
            name="ck_archive_import_jobs_status_valid",
        ),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_archive_import_jobs_owner_id"), "archive_import_jobs", ["owner_id"], unique=False
    )
    op.create_index(
        op.f("ix_archive_import_jobs_status"), "archive_import_jobs", ["status"], unique=False
    )
    op.create_table(
        "audit_log",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("target", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_audit_log_action_created_at", "audit_log", ["action", "created_at"], unique=False
    )
    op.create_index(
        "ix_audit_log_actor_id_created_at", "audit_log", ["actor_id", "created_at"], unique=False
    )
    op.create_table(
        "cases",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("hidden_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("description_text", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("osa_id", sa.Uuid(), nullable=True),
        sa.Column(
            "osa_extensions",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_cases_osa_id", "cases", ["osa_id"], unique=False)
    op.create_index("ix_cases_owner_created_at", "cases", ["owner_id", "created_at"], unique=False)
    op.create_index(
        "ix_cases_search_fts",
        "cases",
        [
            sa.literal_column(
                "to_tsvector('simple_unaccent'::regconfig, (COALESCE(title, ''::character varying)::text || ' '::text) || COALESCE(description_text, ''::text))"
            )
        ],
        unique=False,
        postgresql_using="gin",
    )
    op.create_index(
        "uq_cases_owner_osa_id",
        "cases",
        ["owner_id", "osa_id"],
        unique=True,
        postgresql_where=sa.text("osa_id IS NOT NULL"),
    )
    op.create_table(
        "events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column(
            "coords",
            geoalchemy2.types.Geometry(
                geometry_type="POINT",
                srid=4326,
                dimension=2,
                spatial_index=False,
                from_text="ST_GeomFromEWKT",
                name="geometry",
            ),
            nullable=True,
        ),
        sa.Column("proof", sa.Text(), nullable=False),
        sa.Column("occurred_date", sa.Date(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "status", sa.String(length=20), server_default=sa.text("'geolocated'"), nullable=False
        ),
        sa.Column("occurred_time", sa.Time(), nullable=True),
        sa.Column("requested_by_id", sa.Uuid(), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("detected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("geolocated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("close_reason", sa.Text(), nullable=True),
        sa.Column("before_closed_status", sa.String(length=20), nullable=True),
        sa.Column("hidden_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version_no", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("osa_id", sa.Uuid(), nullable=True),
        sa.Column(
            "osa_extensions",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "origin", sa.String(length=20), server_default=sa.text("'manual'"), nullable=False
        ),
        sa.CheckConstraint(
            "(status = 'closed' AND before_closed_status IS NOT NULL AND before_closed_status IN ('requested', 'detected', 'geolocated')) OR (status <> 'closed' AND before_closed_status IS NULL)",
            name="ck_events_before_closed_status",
        ),
        sa.CheckConstraint(
            "(version_no = 0) = (COALESCE(before_closed_status, status) IN ('requested', 'detected'))",
            name="ck_events_version_published",
        ),
        sa.CheckConstraint(
            "origin IN ('manual', 'x_bot', 'x_archive', 'azimut', 'osa')",
            name="ck_events_origin_valid",
        ),
        sa.CheckConstraint(
            "status <> 'closed' OR closed_at IS NOT NULL", name="ck_events_closed_stamp"
        ),
        sa.CheckConstraint(
            "status <> 'geolocated' OR coords IS NOT NULL", name="ck_events_coords_status"
        ),
        sa.CheckConstraint(
            "status <> 'geolocated' OR geolocated_at IS NOT NULL", name="ck_events_geolocated_stamp"
        ),
        sa.CheckConstraint(
            "status IN ('requested', 'detected', 'geolocated', 'closed')",
            name="ck_events_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
        ),
        sa.ForeignKeyConstraint(["requested_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "idx_events_coords", "events", ["coords"], unique=False, postgresql_using="gist"
    )
    op.create_index("ix_events_created_at", "events", ["created_at"], unique=False)
    op.create_index("ix_events_created_at_id", "events", ["created_at", "id"], unique=False)
    op.create_index(
        "ix_events_live",
        "events",
        ["created_at"],
        unique=False,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index("ix_events_occurred_date", "events", ["occurred_date"], unique=False)
    op.create_index("ix_events_osa_id", "events", ["osa_id"], unique=False)
    op.create_index(
        "ix_events_owner_created",
        "events",
        ["owner_id", sa.literal_column("created_at DESC")],
        unique=False,
    )
    op.create_index("ix_events_status_created_at", "events", ["status", "created_at"], unique=False)
    op.create_index(
        "ix_events_timeline_at_id",
        "events",
        [
            sa.literal_column(
                "COALESCE(\nCASE\n    WHEN status::text = 'requested'::text THEN requested_at\n    WHEN status::text = 'detected'::text THEN detected_at\n    ELSE geolocated_at\nEND, created_at)"
            ),
            "id",
        ],
        unique=False,
        postgresql_where=sa.text(
            "deleted_at IS NULL AND hidden_at IS NULL AND status IN ('geolocated', 'requested', 'detected')"
        ),
    )
    op.create_index(
        "uq_events_owner_osa_id",
        "events",
        ["owner_id", "osa_id"],
        unique=True,
        postgresql_where=sa.text("osa_id IS NOT NULL"),
    )
    op.create_table(
        "follows",
        sa.Column("follower_id", sa.Uuid(), nullable=False),
        sa.Column("followed_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint("follower_id <> followed_id", name="ck_follows_no_self_follow"),
        sa.ForeignKeyConstraint(["followed_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["follower_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("follower_id", "followed_id"),
    )
    op.create_index("ix_follows_followed_id", "follows", ["followed_id"], unique=False)
    op.create_table(
        "invite_codes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("used_by_id", sa.Uuid(), nullable=True),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("x_handle", sa.String(length=50), nullable=True),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["used_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("code"),
    )
    op.create_index(
        "ix_invite_codes_created_by_id_created_at",
        "invite_codes",
        ["created_by_id", "created_at"],
        unique=False,
    )
    op.create_table(
        "organizations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("slug", sa.String(length=50), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("x_handle", sa.String(length=50), nullable=True),
        sa.Column("bio", sa.Text(), nullable=True),
        sa.Column("avatar_url", sa.Text(), nullable=True),
        sa.Column(
            "external_links",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "approval_request_audience",
            sa.String(length=20),
            server_default=sa.text("'following'"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "approval_request_audience IN ('following', 'everyone', 'nobody')",
            name="ck_organizations_approval_request_audience_valid",
        ),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("slug"),
        sa.UniqueConstraint("x_handle"),
    )
    op.create_index(
        "ix_organizations_search_fts",
        "organizations",
        [
            sa.literal_column(
                "to_tsvector('simple_unaccent'::regconfig, (((COALESCE(name, ''::character varying)::text || ' '::text) || COALESCE(slug, ''::character varying)::text) || ' '::text) || COALESCE(bio, ''::text))"
            )
        ],
        unique=False,
        postgresql_using="gin",
    )
    op.create_table(
        "password_reset_tokens",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash", name="uq_password_reset_tokens_token_hash"),
    )
    op.create_index(
        "ix_password_reset_tokens_live_expires_at",
        "password_reset_tokens",
        ["expires_at"],
        unique=False,
        postgresql_where="consumed_at IS NULL",
    )
    op.create_index(
        "ix_password_reset_tokens_user_id", "password_reset_tokens", ["user_id"], unique=False
    )
    op.create_table(
        "sites",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("kind", sa.String(length=30), nullable=False),
        sa.Column("version_no", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("hidden_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "kind IN ('airbase', 'military_base', 'depot', 'port', 'air_defence_position', 'artillery_position', 'radar', 'fortification', 'unknown', 'other')",
            name="ck_sites_kind_valid",
        ),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_sites_owner_id", "sites", ["owner_id"], unique=False)
    op.create_table(
        "uploads",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("uploader_id", sa.Uuid(), nullable=False),
        sa.Column("storage_key", sa.Text(), nullable=False),
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("original_filename", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("purpose", sa.String(length=10), server_default="source", nullable=False),
        sa.Column("original_sha256", sa.String(length=64), nullable=True),
        sa.Column("mime", sa.String(length=100), nullable=True),
        sa.CheckConstraint("kind IN ('image', 'video')", name="ck_uploads_kind_valid"),
        sa.CheckConstraint("purpose IN ('source', 'proof')", name="ck_uploads_purpose_valid"),
        sa.ForeignKeyConstraint(["uploader_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_uploads_expires_at", "uploads", ["expires_at"], unique=False)
    op.create_index(op.f("ix_uploads_uploader_id"), "uploads", ["uploader_id"], unique=False)
    op.create_table(
        "user_preferences",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column(
            "notification_overrides",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "display", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "approval_request_audience",
            sa.String(length=20),
            server_default=sa.text("'following'"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "approval_request_audience IN ('following', 'everyone', 'nobody')",
            name="ck_user_preferences_approval_request_audience_valid",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id"),
    )
    op.create_table(
        "approval_requests",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("requester_id", sa.Uuid(), nullable=False),
        sa.Column("target_user_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=20), server_default=sa.text("'open'"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("target_organization_id", sa.Uuid(), nullable=True),
        sa.CheckConstraint(
            "(status = 'open') = (resolved_at IS NULL)", name="ck_approval_requests_resolved"
        ),
        sa.CheckConstraint(
            "status IN ('open', 'approved', 'declined', 'withdrawn')",
            name="ck_approval_requests_status_valid",
        ),
        sa.CheckConstraint(
            "num_nonnulls(target_user_id, target_organization_id) = 1",
            name="ck_approval_requests_one_target",
        ),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["requester_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["target_organization_id"], ["organizations.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["target_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_approval_requests_requester_created_at",
        "approval_requests",
        ["requester_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_approval_requests_target_organization_id",
        "approval_requests",
        ["target_organization_id", "status"],
        unique=False,
        postgresql_where=sa.text("target_organization_id IS NOT NULL"),
    )
    op.create_index(
        "ix_approval_requests_target_user_id",
        "approval_requests",
        ["target_user_id", "status"],
        unique=False,
    )
    op.create_index(
        "uq_approval_requests_open",
        "approval_requests",
        ["event_id", "target_user_id", "requester_id"],
        unique=True,
        postgresql_where=sa.text("status = 'open'"),
    )
    op.create_index(
        "uq_approval_requests_open_organization",
        "approval_requests",
        ["event_id", "target_organization_id", "requester_id"],
        unique=True,
        postgresql_where=sa.text("status = 'open' AND target_organization_id IS NOT NULL"),
    )
    op.create_table(
        "case_events",
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("added_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("case_id", "event_id"),
    )
    op.create_index("ix_case_events_event_id", "case_events", ["event_id"], unique=False)
    op.create_table(
        "event_approvals",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("reviewer_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=True),
        sa.CheckConstraint(
            "reviewer_id IS NOT NULL OR organization_id IS NOT NULL",
            name="ck_event_approvals_reviewer",
        ),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["reviewer_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_event_approvals_organization_created_at",
        "event_approvals",
        ["organization_id", "created_at"],
        unique=False,
        postgresql_where=sa.text("organization_id IS NOT NULL"),
    )
    op.create_index(
        "ix_event_approvals_reviewer_id", "event_approvals", ["reviewer_id"], unique=False
    )
    op.create_index(
        "uq_event_approvals_analyst",
        "event_approvals",
        ["event_id", "version_no", "reviewer_id"],
        unique=True,
        postgresql_where=sa.text("organization_id IS NULL"),
    )
    op.create_index(
        "uq_event_approvals_organization",
        "event_approvals",
        ["event_id", "version_no", "organization_id"],
        unique=True,
        postgresql_where=sa.text("organization_id IS NOT NULL"),
    )
    op.create_table(
        "event_conflicts",
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("conflict_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(["conflict_id"], ["conflicts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("event_id", "conflict_id"),
    )
    op.create_table(
        "event_detections",
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("via", sa.String(length=20), nullable=True),
        sa.Column("from_url", sa.Text(), nullable=False),
        sa.Column("from_post_id", sa.BigInteger(), nullable=True),
        sa.Column("thread_post_ids", postgresql.ARRAY(sa.BigInteger()), nullable=True),
        sa.Column("post_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "via IS NULL OR via IN ('bot', 'paste', 'archive')",
            name="ck_event_detections_via_valid",
        ),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("event_id"),
    )
    op.create_index(
        "ix_event_detections_from_post_id",
        "event_detections",
        ["from_post_id"],
        unique=False,
        postgresql_where=sa.text("from_post_id IS NOT NULL"),
    )
    op.create_index(
        "ix_event_detections_thread_post_ids",
        "event_detections",
        ["thread_post_ids"],
        unique=False,
        postgresql_using="gin",
        postgresql_where=sa.text("thread_post_ids IS NOT NULL"),
    )
    op.create_table(
        "event_geolocators",
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("joined_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("state", sa.String(length=20), nullable=False),
        sa.Column("invited_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("departed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(state <> 'invited' OR invited_at IS NOT NULL) AND (state <> 'active' OR joined_at IS NOT NULL) AND (state <> 'departed' OR departed_at IS NOT NULL)",
            name="ck_event_geolocators_state_stamp",
        ),
        sa.CheckConstraint(
            "state IN ('invited', 'active', 'departed')", name="ck_event_geolocators_state_valid"
        ),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("event_id", "user_id"),
    )
    op.create_index("ix_event_geolocators_user_id", "event_geolocators", ["user_id"], unique=False)
    op.create_index(
        "ix_event_geolocators_user_id_joined_at",
        "event_geolocators",
        ["user_id", "joined_at"],
        unique=False,
        postgresql_where=sa.text("state = 'active'"),
    )
    op.create_table(
        "event_site_links",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("effect", sa.String(length=20), nullable=False),
        sa.Column(
            "linked_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.CheckConstraint(
            "effect IN ('damage', 'destruction', 'activity', 'other')",
            name="ck_event_site_links_effect_valid",
        ),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["site_id"], ["sites.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("event_id", "site_id", name="uq_event_site_links_event_site"),
    )
    op.create_index("ix_event_site_links_site_id", "event_site_links", ["site_id"], unique=False)
    op.create_table(
        "event_tags",
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("tag_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tag_id"], ["tags.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("event_id", "tag_id"),
    )
    op.create_table(
        "event_versions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("edited_by_id", sa.Uuid(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("redacted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("redacted_by_id", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(["edited_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["redacted_by_id"],
            ["users.id"],
            ondelete="SET NULL",
            name="fk_event_versions_redacted_by_id_users",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("event_id", "version_no", name="uq_event_versions_event_no"),
    )
    op.create_table(
        "organization_members",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(length=20), nullable=False),
        sa.Column("joined_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("invited_by_id", sa.Uuid(), nullable=True),
        sa.Column("state", sa.String(length=20), nullable=False),
        sa.Column("invited_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(state <> 'invited' OR invited_at IS NOT NULL) AND (state <> 'active' OR joined_at IS NOT NULL)",
            name="ck_organization_members_state_stamp",
        ),
        sa.CheckConstraint(
            "role IN ('manager', 'member')", name="ck_organization_members_role_valid"
        ),
        sa.CheckConstraint(
            "state IN ('invited', 'active')", name="ck_organization_members_state_valid"
        ),
        sa.ForeignKeyConstraint(["invited_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("organization_id", "user_id"),
    )
    op.create_index(
        "ix_organization_members_user_id", "organization_members", ["user_id"], unique=False
    )
    op.create_table(
        "pending_registrations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("username", sa.String(length=50), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("invite_code_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["invite_code_id"], ["invite_codes.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("email", name="uq_pending_registrations_email"),
        sa.UniqueConstraint("token_hash", name="uq_pending_registrations_token_hash"),
        sa.UniqueConstraint("username", name="uq_pending_registrations_username"),
    )
    op.create_index(
        "ix_pending_registrations_expires_at", "pending_registrations", ["expires_at"], unique=False
    )
    op.create_table(
        "site_versions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("edited_by_id", sa.Uuid(), nullable=True),
        sa.Column("snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["edited_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["site_id"], ["sites.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("site_id", "version_no", name="uq_site_versions_site_no"),
    )
    op.create_table(
        "sources",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=255), server_default=sa.text("''"), nullable=False),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "capture_position",
            geoalchemy2.types.Geometry(
                geometry_type="POINT",
                srid=4326,
                dimension=2,
                spatial_index=False,
                from_text="ST_GeomFromEWKT",
                name="geometry",
            ),
            nullable=True,
        ),
        sa.Column("is_graphic", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=True),
        sa.Column("author_id", sa.Uuid(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("osa_id", sa.Uuid(), nullable=True),
        sa.Column("capture_device", sa.String(length=20), nullable=True),
        sa.Column("osa_extensions", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("owner_id", sa.Uuid(), nullable=True),
        sa.Column("is_standalone", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("copied_from_source_id", sa.Uuid(), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("hidden_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "capture_device IS NULL OR capture_device IN ('smartphone', 'camera', 'static_camera', 'drone', 'aircraft', 'satellite', 'dashcam', 'body_cam')",
            name="ck_sources_capture_device_valid",
        ),
        sa.CheckConstraint(
            "site_id IS NULL OR (capture_device = 'satellite' AND captured_at IS NOT NULL)",
            name="ck_sources_site_capture",
        ),
        sa.CheckConstraint(
            "site_id IS NOT NULL OR (author_id IS NULL AND note IS NULL AND removed_at IS NULL)",
            name="ck_sources_site_fields",
        ),
        sa.CheckConstraint(
            "site_id IS NULL OR is_standalone IS FALSE", name="ck_sources_site_not_standalone"
        ),
        sa.ForeignKeyConstraint(
            ["author_id"], ["users.id"], ondelete="SET NULL", name="fk_sources_author_id"
        ),
        sa.ForeignKeyConstraint(["copied_from_source_id"], ["sources.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["site_id"], ["sites.id"], ondelete="CASCADE", name="fk_sources_site_id"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_sources_author_id",
        "sources",
        ["author_id"],
        unique=False,
        postgresql_where=sa.text("author_id IS NOT NULL"),
    )
    op.create_index(
        "ix_sources_copied_from_source_id",
        "sources",
        ["copied_from_source_id"],
        unique=False,
        postgresql_where=sa.text("copied_from_source_id IS NOT NULL"),
    )
    op.create_index(op.f("ix_sources_osa_id"), "sources", ["osa_id"], unique=False)
    op.create_index(
        "ix_sources_owner_id",
        "sources",
        ["owner_id"],
        unique=False,
        postgresql_where=sa.text("owner_id IS NOT NULL"),
    )
    op.create_index(
        "ix_sources_search_fts",
        "sources",
        [
            sa.literal_column(
                "to_tsvector('simple_unaccent'::regconfig, COALESCE(title, ''::character varying)::text)"
            )
        ],
        unique=False,
        postgresql_using="gin",
    )
    op.create_index(op.f("ix_sources_site_id"), "sources", ["site_id"], unique=False)
    op.create_index(
        "ix_sources_standalone_created",
        "sources",
        ["created_at", "id"],
        unique=False,
        postgresql_where=sa.text(
            "is_standalone IS TRUE AND deleted_at IS NULL AND hidden_at IS NULL"
        ),
    )
    op.create_table(
        "case_sources",
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "added_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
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
    op.create_index("ix_case_sources_source_id", "case_sources", ["source_id"], unique=False)
    op.create_table(
        "content_reports",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=True),
        sa.Column("reason", sa.String(length=30), nullable=False),
        sa.Column("details", sa.Text(), nullable=True),
        sa.Column("reporter_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolution", sa.String(length=30), nullable=True),
        sa.Column("resolved_by_id", sa.Uuid(), nullable=True),
        sa.Column("case_id", sa.Uuid(), nullable=True),
        sa.Column("site_id", sa.Uuid(), nullable=True),
        sa.Column("source_id", sa.Uuid(), nullable=True),
        sa.CheckConstraint(
            "reason IN ('illegal_content', 'graphic_not_flagged', 'copyright', 'privacy', 'other')",
            name="ck_content_reports_reason_valid",
        ),
        sa.CheckConstraint(
            "resolution IS NULL OR resolution IN ('marked_graphic', 'hidden', 'dismissed')",
            name="ck_content_reports_resolution_valid",
        ),
        sa.CheckConstraint(
            "(resolution IS NULL AND resolved_at IS NULL) OR (resolution IS NOT NULL AND resolved_at IS NOT NULL)",
            name="ck_content_reports_resolution_stamp",
        ),
        sa.CheckConstraint(
            "num_nonnulls(event_id, case_id, site_id, source_id) <= 1",
            name="ck_content_reports_one_target",
        ),
        sa.ForeignKeyConstraint(
            ["case_id"], ["cases.id"], ondelete="SET NULL", name="fk_content_reports_case_id"
        ),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["reporter_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["resolved_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["site_id"], ["sites.id"], ondelete="SET NULL", name="fk_content_reports_site_id"
        ),
        sa.ForeignKeyConstraint(["source_id"], ["sources.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_content_reports_case_id"), "content_reports", ["case_id"], unique=False
    )
    op.create_index(
        op.f("ix_content_reports_event_id"), "content_reports", ["event_id"], unique=False
    )
    op.create_index(
        "ix_content_reports_queue",
        "content_reports",
        [
            sa.literal_column("(resolved_at IS NOT NULL)"),
            sa.literal_column("created_at DESC"),
            sa.literal_column("id DESC"),
        ],
        unique=False,
    )
    op.create_index(
        op.f("ix_content_reports_site_id"), "content_reports", ["site_id"], unique=False
    )
    op.create_index(
        op.f("ix_content_reports_source_id"), "content_reports", ["source_id"], unique=False
    )
    op.create_table(
        "event_sources",
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(length=10), nullable=True),
        sa.Column("position", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
        sa.CheckConstraint(
            "role IS NULL OR role IN ('direct', 'indirect', 'context')",
            name="ck_event_sources_role_valid",
        ),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_id"], ["sources.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("event_id", "source_id"),
    )
    op.create_index("ix_event_sources_source_id", "event_sources", ["source_id"], unique=False)
    op.create_table(
        "media",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=True),
        sa.Column("storage_url", sa.Text(), nullable=False),
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("original_filename", sa.Text(), nullable=True),
        sa.Column("source_id", sa.Uuid(), nullable=True),
        sa.Column("original_sha256", sa.String(length=64), nullable=True),
        sa.Column("mime", sa.String(length=100), nullable=True),
        sa.CheckConstraint("kind IN ('image', 'video')", name="ck_media_kind_valid"),
        sa.CheckConstraint("num_nonnulls(source_id, event_id) = 1", name="ck_media_one_parent"),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_id"], ["sources.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("source_id", name="uq_media_source_id"),
    )
    op.create_index(op.f("ix_media_event_id"), "media", ["event_id"], unique=False)
    op.create_index("ix_media_original_sha256", "media", ["original_sha256"], unique=False)
    op.create_index("ix_media_sha256", "media", ["sha256"], unique=False)
    op.create_index("ix_media_storage_url", "media", ["storage_url"], unique=False)
    op.create_table(
        "notifications",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=40), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.Column("event_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("organization_id", sa.Uuid(), nullable=True),
        sa.Column("organization_name", sa.String(length=100), nullable=True),
        sa.Column("approval_id", sa.Uuid(), nullable=True),
        sa.CheckConstraint(
            "kind IN ('request_fulfilled', 'new_follower', 'co_geolocator_invite', 'co_geolocator_removed', 'ownership_transferred', 'organization_invite', 'organization_invite_accepted', 'organization_manager_inherited', 're_approve_requested', 'approval_received', 'approval_request_received', 'approval_request_declined', 'organization_approval_removed')",
            name="ck_notifications_kind_valid",
        ),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["approval_id"], ["event_approvals.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_notifications_actor_id", "notifications", ["actor_id"], unique=False)
    op.create_index(
        "ix_notifications_approval_id",
        "notifications",
        ["approval_id"],
        unique=False,
        postgresql_where=sa.text("approval_id IS NOT NULL"),
    )
    op.create_index("ix_notifications_event_id", "notifications", ["event_id"], unique=False)
    op.create_index(
        "ix_notifications_organization_id", "notifications", ["organization_id"], unique=False
    )
    op.create_index(
        "ix_notifications_user_created_at",
        "notifications",
        ["user_id", "created_at", "id"],
        unique=False,
    )
    op.create_index(
        "ix_notifications_user_unread",
        "notifications",
        ["user_id"],
        unique=False,
        postgresql_where=sa.text("read_at IS NULL"),
    )
    op.create_table(
        "site_contours",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("author_id", sa.Uuid(), nullable=True),
        sa.Column(
            "zone",
            geoalchemy2.types.Geometry(
                geometry_type="POLYGON",
                srid=4326,
                dimension=2,
                spatial_index=False,
                from_text="ST_GeomFromEWKT",
                name="geometry",
                nullable=False,
            ),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("superseded_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["author_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["site_id"], ["sites.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_id"], ["sources.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "idx_site_contours_zone", "site_contours", ["zone"], unique=False, postgresql_using="gist"
    )
    op.create_index("ix_site_contours_site_id", "site_contours", ["site_id"], unique=False)
    op.create_index("ix_site_contours_source_id", "site_contours", ["source_id"], unique=False)
    op.create_index(
        "uq_site_contours_live_source",
        "site_contours",
        ["source_id"],
        unique=True,
        postgresql_where=sa.text("superseded_at IS NULL"),
    )
    op.create_table(
        "source_links",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("snapshot_url", sa.Text(), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "posted_at_precision",
            sa.String(length=10),
            server_default=sa.text("'instant'"),
            nullable=False,
        ),
        sa.Column("archive_provider", sa.String(length=20), nullable=True),
        sa.CheckConstraint(
            "archive_provider IS NULL OR archive_provider IN ('wayback', 'archive_today', 'ghostarchive', 'other')",
            name="ck_source_links_archive_provider_valid",
        ),
        sa.CheckConstraint(
            "posted_at_precision IN ('instant', 'day')",
            name="ck_source_links_posted_at_precision_valid",
        ),
        sa.CheckConstraint(
            "(snapshot_url IS NULL) = (archive_provider IS NULL) AND (archived_at IS NULL OR snapshot_url IS NOT NULL)",
            name="ck_source_links_archive_stamp",
        ),
        sa.ForeignKeyConstraint(["source_id"], ["sources.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("source_id", "url", name="uq_source_links_source_url"),
    )
    op.create_table(
        "source_tags",
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("tag_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(["source_id"], ["sources.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tag_id"], ["tags.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("source_id", "tag_id"),
    )
    op.create_index("ix_source_tags_tag_id", "source_tags", ["tag_id"], unique=False)
    op.create_table(
        "notification_deliveries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("notification_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'done', 'failed', 'skipped')",
            name="ck_notification_deliveries_status_valid",
        ),
        sa.ForeignKeyConstraint(["notification_id"], ["notifications.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("notification_id", name="uq_notification_deliveries_notification_id"),
    )
    op.create_index(
        "ix_notification_deliveries_queued",
        "notification_deliveries",
        ["created_at"],
        unique=False,
        postgresql_where="status = 'queued'",
    )
    op.create_index(
        "ix_notification_deliveries_sent_at",
        "notification_deliveries",
        ["sent_at"],
        unique=False,
        postgresql_where="status = 'done'",
    )

    op.execute(
        pg_insert(_conflicts)
        .values(
            id=uuid.uuid4(),
            name=CONFLICT_ESCAPE_NAME,
            is_ongoing=True,
            origin="manual",
            created_at=datetime.now(UTC),
        )
        .on_conflict_do_nothing(index_elements=["name"])
    )


def downgrade() -> None:
    """Drop everything ``upgrade`` creates except ``postgis``, which the database may share."""
    op.drop_table("notification_deliveries")
    op.drop_table("source_tags")
    op.drop_table("source_links")
    op.drop_table("site_contours")
    op.drop_table("notifications")
    op.drop_table("media")
    op.drop_table("event_sources")
    op.drop_table("content_reports")
    op.drop_table("case_sources")
    op.drop_table("sources")
    op.drop_table("site_versions")
    op.drop_table("pending_registrations")
    op.drop_table("organization_members")
    op.drop_table("event_versions")
    op.drop_table("event_tags")
    op.drop_table("event_site_links")
    op.drop_table("event_geolocators")
    op.drop_table("event_detections")
    op.drop_table("event_conflicts")
    op.drop_table("event_approvals")
    op.drop_table("case_events")
    op.drop_table("approval_requests")
    op.drop_table("user_preferences")
    op.drop_table("uploads")
    op.drop_table("sites")
    op.drop_table("password_reset_tokens")
    op.drop_table("organizations")
    op.drop_table("invite_codes")
    op.drop_table("follows")
    op.drop_table("events")
    op.drop_table("cases")
    op.drop_table("audit_log")
    op.drop_table("archive_import_jobs")
    op.drop_table("api_tokens")
    op.drop_table("users")
    op.drop_table("tags")
    op.drop_table("conflicts")
    op.drop_table("bot_mentions")
    op.drop_table("bot_catch_up_cursor")
    op.execute("DROP TEXT SEARCH CONFIGURATION simple_unaccent")
    op.execute("DROP EXTENSION IF EXISTS pg_trgm")
    op.execute("DROP EXTENSION IF EXISTS unaccent")

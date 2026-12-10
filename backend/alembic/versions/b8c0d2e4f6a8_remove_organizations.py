"""remove organizations

Revision ID: b8c0d2e4f6a8
Revises: a7b9c1d3e5f7
Create Date: 2026-12-10 15:25:00.000000

Removes the organizations feature (``organizations`` and ``organization_members``),
organization approvals and approval requests, organization notification kinds and
columns, and tightens ``event_approvals.reviewer_id`` and
``approval_requests.target_user_id`` to NOT NULL.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b8c0d2e4f6a8"
down_revision: str | None = "a7b9c1d3e5f7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NEW_NOTIFICATION_KINDS = (
    "'new_follower', 'co_geolocator_invite', 'co_geolocator_removed', "
    "'ownership_transferred', 're_approve_requested', 'approval_received', "
    "'approval_request_received', 'approval_request_declined', 'source_version_published'"
)

_OLD_NOTIFICATION_KINDS = (
    "'new_follower', 'co_geolocator_invite', 'co_geolocator_removed', "
    "'ownership_transferred', 'organization_invite', 'organization_invite_accepted', "
    "'organization_manager_inherited', 're_approve_requested', 'approval_received', "
    "'approval_request_received', 'approval_request_declined', "
    "'organization_approval_removed', 'source_version_published'"
)

_REMOVED_NOTIFICATION_KINDS = (
    "'organization_invite', 'organization_invite_accepted', "
    "'organization_manager_inherited', 'organization_approval_removed'"
)


def upgrade() -> None:
    op.execute(
        f"""
        DELETE FROM notification_deliveries
        WHERE notification_id IN (
            SELECT id FROM notifications
            WHERE kind IN ({_REMOVED_NOTIFICATION_KINDS})
               OR organization_id IS NOT NULL
               OR approval_id IN (
                   SELECT id FROM event_approvals
                   WHERE organization_id IS NOT NULL OR reviewer_id IS NULL
               )
        )
        """
    )
    op.execute(
        f"""
        DELETE FROM notifications
        WHERE kind IN ({_REMOVED_NOTIFICATION_KINDS})
           OR organization_id IS NOT NULL
        """
    )
    op.execute(
        """
        UPDATE user_preferences
        SET notification_overrides = notification_overrides
            - 'organization_invite'
            - 'organization_invite_accepted'
            - 'organization_manager_inherited'
            - 'organization_approval_removed'
        WHERE notification_overrides ?| array[
            'organization_invite',
            'organization_invite_accepted',
            'organization_manager_inherited',
            'organization_approval_removed'
        ]
        """
    )
    op.execute("DELETE FROM event_approvals WHERE organization_id IS NOT NULL OR reviewer_id IS NULL")
    op.execute("DELETE FROM approval_requests WHERE target_organization_id IS NOT NULL OR target_user_id IS NULL")

    op.drop_index("ix_notifications_organization_id", table_name="notifications")
    op.drop_column("notifications", "organization_id")
    op.drop_column("notifications", "organization_name")
    op.drop_constraint("ck_notifications_kind_valid", "notifications", type_="check")
    op.create_check_constraint(
        "ck_notifications_kind_valid",
        "notifications",
        f"kind IN ({_NEW_NOTIFICATION_KINDS})",
    )

    op.drop_index(
        "ix_event_approvals_organization_created_at",
        table_name="event_approvals",
        postgresql_where=sa.text("organization_id IS NOT NULL"),
    )
    op.drop_index(
        "uq_event_approvals_organization",
        table_name="event_approvals",
        postgresql_where=sa.text("organization_id IS NOT NULL"),
    )
    op.drop_index(
        "uq_event_approvals_analyst",
        table_name="event_approvals",
        postgresql_where=sa.text("organization_id IS NULL"),
    )
    op.drop_constraint("ck_event_approvals_reviewer", "event_approvals", type_="check")
    op.drop_column("event_approvals", "organization_id")
    op.drop_constraint("event_approvals_reviewer_id_fkey", "event_approvals", type_="foreignkey")
    op.alter_column("event_approvals", "reviewer_id", existing_type=sa.Uuid(), nullable=False)
    op.create_foreign_key(
        "event_approvals_reviewer_id_fkey",
        "event_approvals",
        "users",
        ["reviewer_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "uq_event_approvals_analyst",
        "event_approvals",
        ["event_id", "version_no", "reviewer_id"],
        unique=True,
    )

    op.drop_index(
        "uq_approval_requests_open_organization",
        table_name="approval_requests",
        postgresql_where=sa.text("status = 'open' AND target_organization_id IS NOT NULL"),
    )
    op.drop_index(
        "ix_approval_requests_target_organization_id",
        table_name="approval_requests",
        postgresql_where=sa.text("target_organization_id IS NOT NULL"),
    )
    op.drop_constraint("ck_approval_requests_one_target", "approval_requests", type_="check")
    op.drop_column("approval_requests", "target_organization_id")
    op.alter_column("approval_requests", "target_user_id", existing_type=sa.Uuid(), nullable=False)

    op.drop_index("ix_organization_members_user_id", table_name="organization_members")
    op.drop_table("organization_members")
    op.drop_index("ix_organizations_search_fts", table_name="organizations", postgresql_using="gin")
    op.drop_table("organizations")


def downgrade() -> None:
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
        sa.Column(
            "approval_request_audience",
            sa.String(length=20),
            server_default=sa.text("'following'"),
            nullable=False,
        ),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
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
                "to_tsvector('simple_unaccent'::regconfig, (((COALESCE(name, ''::character"
                " varying)::text || ' '::text) || COALESCE(slug, ''::character varying)::text)"
                " || ' '::text) || COALESCE(bio, ''::text))"
            )
        ],
        unique=False,
        postgresql_using="gin",
    )
    op.create_table(
        "organization_members",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("invited_by_id", sa.Uuid(), nullable=True),
        sa.Column("state", sa.String(length=20), nullable=False),
        sa.Column("role", sa.String(length=20), nullable=False),
        sa.Column("invited_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("joined_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(state <> 'invited' OR invited_at IS NOT NULL)"
            " AND (state <> 'active' OR joined_at IS NOT NULL)",
            name="ck_organization_members_state_stamp",
        ),
        sa.CheckConstraint("role IN ('manager', 'member')", name="ck_organization_members_role_valid"),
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

    op.alter_column("approval_requests", "target_user_id", existing_type=sa.Uuid(), nullable=True)
    op.add_column("approval_requests", sa.Column("target_organization_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        None,
        "approval_requests",
        "organizations",
        ["target_organization_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_check_constraint(
        "ck_approval_requests_one_target",
        "approval_requests",
        "num_nonnulls(target_user_id, target_organization_id) = 1",
    )
    op.create_index(
        "ix_approval_requests_target_organization_id",
        "approval_requests",
        ["target_organization_id", "status"],
        unique=False,
        postgresql_where=sa.text("target_organization_id IS NOT NULL"),
    )
    op.create_index(
        "uq_approval_requests_open_organization",
        "approval_requests",
        ["event_id", "target_organization_id", "requester_id"],
        unique=True,
        postgresql_where=sa.text("status = 'open' AND target_organization_id IS NOT NULL"),
    )

    op.drop_index("uq_event_approvals_analyst", table_name="event_approvals")
    op.drop_constraint("event_approvals_reviewer_id_fkey", "event_approvals", type_="foreignkey")
    op.alter_column("event_approvals", "reviewer_id", existing_type=sa.Uuid(), nullable=True)
    op.create_foreign_key(
        "event_approvals_reviewer_id_fkey",
        "event_approvals",
        "users",
        ["reviewer_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column("event_approvals", sa.Column("organization_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        None, "event_approvals", "organizations", ["organization_id"], ["id"], ondelete="CASCADE"
    )
    op.create_check_constraint(
        "ck_event_approvals_reviewer",
        "event_approvals",
        "reviewer_id IS NOT NULL OR organization_id IS NOT NULL",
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
    op.create_index(
        "ix_event_approvals_organization_created_at",
        "event_approvals",
        ["organization_id", "created_at"],
        unique=False,
        postgresql_where=sa.text("organization_id IS NOT NULL"),
    )

    op.drop_constraint("ck_notifications_kind_valid", "notifications", type_="check")
    op.create_check_constraint(
        "ck_notifications_kind_valid",
        "notifications",
        f"kind IN ({_OLD_NOTIFICATION_KINDS})",
    )
    op.add_column("notifications", sa.Column("organization_name", sa.String(length=100), nullable=True))
    op.add_column("notifications", sa.Column("organization_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        None, "notifications", "organizations", ["organization_id"], ["id"], ondelete="CASCADE"
    )
    op.create_index(
        "ix_notifications_organization_id", "notifications", ["organization_id"], unique=False
    )

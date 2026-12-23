import uuid
from typing import Any

from sqlalchemy import ForeignKey, Index, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base, CreatedAt

ACTION_LOGIN = "login"
ACTION_FAILED_LOGIN = "failed_login"
ACTION_LOGOUT = "logout"
ACTION_REGISTER_PENDING = "register_pending"
ACTION_REGISTER_RESENT = "register_resent"
ACTION_REGISTER_CONFIRMED = "register_confirmed"
ACTION_PASSWORD_RESET_REQUESTED = "password_reset_requested"
ACTION_PASSWORD_RESET_COMPLETED = "password_reset_completed"
ACTION_PASSWORD_CHANGED = "password_changed"
ACTION_TERMS_ACCEPTED = "terms_accepted"
ACTION_API_TOKEN_CREATED = "api_token_created"
ACTION_API_TOKEN_REVOKED = "api_token_revoked"
ACTION_INVITE_CREATED = "invite_created"
ACTION_INVITE_SPONSORED = "invite_sponsored"
ACTION_INVITE_REVOKED = "invite_revoked"
ACTION_INVITE_DELETED = "invite_deleted"
ACTION_X_HANDLE_LINKED = "x_handle_linked"
ACTION_X_HANDLE_CLEARED = "x_handle_cleared"
ACTION_BLUESKY_HANDLE_LINKED = "bluesky_handle_linked"
ACTION_BLUESKY_HANDLE_CLEARED = "bluesky_handle_cleared"
ACTION_INVITE_MINTING_ENABLED = "invite_minting_enabled"
ACTION_INVITE_MINTING_DISABLED = "invite_minting_disabled"
ACTION_EVENT_SOFT_DELETED = "event_soft_deleted"
ACTION_EVENT_HARD_DELETED = "event_hard_deleted"
ACTION_EVENT_VERSION_REDACTED = "event_version_redacted"
ACTION_EVENT_MARKED_GRAPHIC = "event_marked_graphic"
ACTION_EVENT_UNMARKED_GRAPHIC = "event_unmarked_graphic"
ACTION_SOURCE_MARKED_GRAPHIC = "source_marked_graphic"
ACTION_USER_SOFT_DELETED = "user_soft_deleted"
ACTION_USER_RESTORED = "user_restored"
ACTION_USER_HARD_DELETED = "user_hard_deleted"
ACTION_DRAFT_EVENTS_PURGED = "draft_events_purged"
ACTION_APPROVAL_DELETED = "approval_deleted"
ACTION_EVENT_HIDDEN = "event_hidden"
ACTION_EVENT_UNHIDDEN = "event_unhidden"
ACTION_CASE_HIDDEN = "case_hidden"
ACTION_CASE_RESTORED = "case_restored"
ACTION_SOURCE_HIDDEN = "source_hidden"
ACTION_SOURCE_RESTORED = "source_restored"
ACTION_SITE_HIDDEN = "site_hidden"
ACTION_SITE_RESTORED = "site_restored"
ACTION_ASSIST_RUN_HIDDEN = "assist_run_hidden"
ACTION_ASSIST_RUN_RESTORED = "assist_run_restored"
ACTION_ASSIST_QUOTA_RESET = "assist_quota_reset"
ACTION_REPORT_RESOLVED = "report_resolved"
ACTION_CASE_ERASED = "case_erased"
ACTION_MAINTENANCE_COMPLETION_DIGESTS = "maintenance_send_completion_digests"


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    action: Mapped[str] = mapped_column(Text)
    target: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[CreatedAt]

    __table_args__ = (
        Index("ix_audit_log_actor_id_created_at", "actor_id", "created_at"),
        Index("ix_audit_log_action_created_at", "action", "created_at"),
    )

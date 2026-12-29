"""Maintenance ops: the completion digest behind `/admin/maintenance/*` and the password reset token reaper."""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.models.audit_log import ACTION_MAINTENANCE_COMPLETION_DIGESTS
from app.models.content_report import ContentReport
from app.models.event import STATUS_DRAFT, Event
from app.models.password_reset_token import PasswordResetToken
from app.models.user import User
from app.schemas.admin import AdminMaintenanceResponse
from app.services import email as email_service
from app.services.audit import log_admin_event
from app.services.event_filters import visible_events

logger = logging.getLogger(__name__)

# Consumed tokens stay for replay debugging; expired unconsumed rows are dropped at once.
RESET_LINK_RETENTION_DAYS = 30
# Reporter contact details are erased once a resolved report ages past this window (GDPR).
REPORT_CONTACT_RETENTION_DAYS = 365


def reap_report_contacts(db: Session, *, commit: bool = True) -> int:
    """Clear reporter name and email on resolved reports older than ``REPORT_CONTACT_RETENTION_DAYS``."""
    cutoff = datetime.now(UTC) - timedelta(days=REPORT_CONTACT_RETENTION_DAYS)
    cleared = (
        db.query(ContentReport)
        .filter(
            ContentReport.resolved_at.is_not(None),
            ContentReport.resolved_at < cutoff,
            or_(
                ContentReport.reporter_name.is_not(None),
                ContentReport.reporter_email.is_not(None),
            ),
        )
        .update(
            {ContentReport.reporter_name: None, ContentReport.reporter_email: None},
            synchronize_session=False,
        )
    )
    if commit:
        db.commit()
    return cleared or 0


def reap_password_reset_tokens(db: Session, *, commit: bool = True) -> dict[str, int]:
    """Drop expired-unconsumed and old-consumed password_reset_tokens rows; returns both counts."""
    now = datetime.now(UTC)
    retention_cutoff = now - timedelta(days=RESET_LINK_RETENTION_DAYS)

    expired = (
        db.query(PasswordResetToken)
        .filter(
            PasswordResetToken.consumed_at.is_(None),
            PasswordResetToken.expires_at < now,
        )
        .delete(synchronize_session=False)
    )
    old_consumed = (
        db.query(PasswordResetToken)
        .filter(
            PasswordResetToken.consumed_at.isnot(None),
            PasswordResetToken.consumed_at < retention_cutoff,
        )
        .delete(synchronize_session=False)
    )
    if commit:
        db.commit()
    return {"expired": expired or 0, "old_consumed": old_consumed or 0}


# One click's ceiling: one provider round-trip per analyst with no resume
# marker, so request time must not scale with the analyst base. Rows are
# ordered by backlog, so the cap keeps the biggest.
COMPLETION_DIGEST_LIMIT = 200


def drafts_awaiting_completion(
    db: Session, *, limit: int = COMPLETION_DIGEST_LIMIT
) -> list[tuple[User, int]]:
    """Every analyst holding unpublished drafts, with the count.

    Who is in: not soft-deleted, active. What counts: live drafts only.
    Biggest backlog first, cut at ``limit``.
    """
    rows = (
        db.query(User, func.count(Event.id))
        .join(Event, Event.owner_id == User.id)
        .filter(
            Event.status == STATUS_DRAFT,
            # Same floor as `list_drafts`: a taken-down draft cannot be published.
            *visible_events(),
            User.deleted_at.is_(None),
            User.is_active.is_(True),
        )
        .group_by(User.id)
        .order_by(func.count(Event.id).desc())
        .limit(limit)
        .all()
    )
    return [(user, count) for user, count in rows]


def send_completion_digests(
    db: Session, *, actor_id: uuid.UUID | None = None
) -> AdminMaintenanceResponse:
    """A provider failure is logged and counted, never raised, so the rest still send.

    When ``actor_id`` is given, logs the result in ``audit_log`` and commits.
    """
    notified = 0
    drafts = 0
    failures = 0
    pending = drafts_awaiting_completion(db)
    if pending:
        with httpx.Client(timeout=10.0) as client:
            for user, count in pending:
                try:
                    email_service.send(
                        email_service.completion_digest_email(
                            to=user.email,
                            count=count,
                            link=email_service.drafts_link(user.username),
                        ),
                        client=client,
                    )
                except email_service.EmailSendError:
                    failures += 1
                    logger.warning(
                        "completion digest send failed for user %s", user.id, exc_info=True
                    )
                    continue
                notified += 1
                # Counted after the send: only delivered digests cover drafts.
                drafts += count
    result = AdminMaintenanceResponse(
        analysts_notified=notified,
        drafts_pending=drafts,
        digest_send_failures=failures,
    )
    if actor_id is not None:
        log_admin_event(
            db,
            actor_id=actor_id,
            action=ACTION_MAINTENANCE_COMPLETION_DIGESTS,
            target=result.model_dump(mode="json"),
        )
        db.commit()
    return result

"""Audit-log writes for account, moderation, and administrative actions.

``log_auth_event`` inserts one ``audit_log`` row inside a SAVEPOINT and swallows its own
exceptions: a logging blind spot beats a login outage. Without the SAVEPOINT, a failed INSERT
leaves psycopg in an error state and the caller's next ``db.commit()`` raises
``PendingRollbackError``. No IP or User-Agent is stored (privacy).
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.models.audit_log import AuditLog

logger = logging.getLogger(__name__)


# CodeQL raises py/clear-text-logging-sensitive-data on the logger call below:
# known false positive (only an action-name constant and a UUID are logged). See
# docs/engineering.md, Particularities, before chasing or "fixing" it.
def log_event(
    db: Session,
    *,
    action: str,
    actor_id: uuid.UUID | None = None,
    target: dict[str, Any] | None = None,
    best_effort: bool = False,
) -> AuditLog | None:
    """Record one ``audit_log`` row.

    When ``best_effort`` is true, writes inside a savepoint and logs and swallows failures.
    Otherwise adds ``AuditLog`` to the caller's open transaction. Caller commits.
    """
    if best_effort:
        try:
            with db.begin_nested():
                row = AuditLog(actor_id=actor_id, action=action, target=target)
                db.add(row)
                return row
        except Exception as exc:  # noqa: BLE001 (see module docstring)
            logger.warning("audit log failed: action=%s user_id=%s err=%s", action, actor_id, exc)
            return None
    row = AuditLog(actor_id=actor_id, action=action, target=target)
    db.add(row)
    return row


def log_auth_event(
    db: Session,
    *,
    action: str,
    user_id: uuid.UUID | None = None,
) -> None:
    """Insert one best-effort audit row for an action on ``user_id``'s account."""
    log_event(db, action=action, actor_id=user_id, best_effort=True)


def log_admin_event(
    db: Session,
    *,
    actor_id: uuid.UUID,
    action: str,
    target: dict[str, Any] | None = None,
) -> AuditLog:
    """Add one audit row to the caller's open transaction (no commit)."""
    row = log_event(db, action=action, actor_id=actor_id, target=target, best_effort=False)
    assert row is not None
    return row

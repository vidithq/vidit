"""Conflict referential reads and per-analyst/platform suggestions."""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import Subquery, select
from sqlalchemy.orm import Session

from app.core.constants import REFERENTIAL_MAX_ROWS
from app.models.conflict import CONFLICT_ESCAPE_NAME, Conflict, event_conflicts
from app.models.event import Event
from app.services.event_filters import visible_events
from app.services.referentials import own_then_platform_suggestions, warn_if_truncated

logger = logging.getLogger(__name__)

SUGGESTED_CONFLICTS_DEFAULT_LIMIT = 3
SUGGESTED_CONFLICTS_MAX_LIMIT = 20


def list_conflicts(db: Session, *, used: bool = False) -> list[Conflict]:
    """Return the conflicts referential, ongoing first then by name."""
    query = db.query(Conflict)
    if used:
        query = (
            query.join(event_conflicts, event_conflicts.c.conflict_id == Conflict.id)
            .join(Event, Event.id == event_conflicts.c.event_id)
            .filter(*visible_events())
            .distinct()
        )
    rows = (
        query.order_by(Conflict.is_ongoing.desc(), Conflict.name).limit(REFERENTIAL_MAX_ROWS).all()
    )
    return warn_if_truncated(rows, label="GET /conflicts", logger=logger)


def _live_uses() -> Subquery:
    """One row per use of a non-escape conflict on a live visible event, with its owner."""
    return (
        select(event_conflicts.c.conflict_id, Event.owner_id)
        .join(Event, Event.id == event_conflicts.c.event_id)
        .join(Conflict, Conflict.id == event_conflicts.c.conflict_id)
        .where(*visible_events(), Conflict.name != CONFLICT_ESCAPE_NAME)
        .subquery()
    )


def suggested_conflicts(
    db: Session, user_id: uuid.UUID, limit: int = SUGGESTED_CONFLICTS_DEFAULT_LIMIT
) -> list[Conflict]:
    """The conflicts to offer in one click: the user's most used, then the platform's."""
    uses = _live_uses()
    return own_then_platform_suggestions(
        db,
        model=Conflict,
        uses=uses,
        fk_col=uses.c.conflict_id,
        user_id=user_id,
        limit=limit,
    )

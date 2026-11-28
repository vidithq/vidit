import uuid

from sqlalchemy import Subquery, func, select
from sqlalchemy.orm import Session

from app.models.conflict import CONFLICT_ESCAPE_NAME, Conflict, event_conflicts
from app.models.event import Event
from app.services.event_filters import visible_events

SUGGESTED_CONFLICTS_DEFAULT_LIMIT = 3
SUGGESTED_CONFLICTS_MAX_LIMIT = 20


def _live_uses() -> Subquery:
    """One row per use of a non-escape conflict on a live visible event, with its owner."""
    return (
        select(event_conflicts.c.conflict_id, Event.owner_id)
        .join(Event, Event.id == event_conflicts.c.event_id)
        .join(Conflict, Conflict.id == event_conflicts.c.conflict_id)
        .where(*visible_events(), Conflict.name != CONFLICT_ESCAPE_NAME)
        .subquery()
    )


def _most_used(
    db: Session, uses: Subquery, limit: int, owner_id: uuid.UUID | None
) -> list[Conflict]:
    query = db.query(Conflict).join(uses, uses.c.conflict_id == Conflict.id)
    if owner_id is not None:
        query = query.filter(uses.c.owner_id == owner_id)
    return (
        query.group_by(Conflict.id).order_by(func.count().desc(), Conflict.name).limit(limit).all()
    )


def suggested_conflicts(
    db: Session, user_id: uuid.UUID, limit: int = SUGGESTED_CONFLICTS_DEFAULT_LIMIT
) -> list[Conflict]:
    """The conflicts to offer in one click: the user's most used, then the platform's.

    Excludes ``Other``. Uses count live visible events; ties rank by name. Platform-wide uses fill
    the list up to ``limit``.
    """
    uses = _live_uses()
    own = _most_used(db, uses, limit, user_id)
    if len(own) >= limit:
        return own[:limit]
    taken = {conflict.id for conflict in own}
    platform = _most_used(db, uses, limit + len(own), None)
    fill = [conflict for conflict in platform if conflict.id not in taken]
    return own + fill[: limit - len(own)]

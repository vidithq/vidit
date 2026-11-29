import uuid

from sqlalchemy import ColumnElement
from sqlalchemy.orm import Query, Session

from app.models.event import Event
from app.services.event_filters import visible_events


def lock_row[T](db: Session, model: type[T], *criteria: ColumnElement[bool]) -> Query[T]:
    """``model``'s row matching ``criteria``, re-read under ``SELECT ... FOR UPDATE``; end it with
    ``.one()`` or ``.first()``.

    ``populate_existing()`` is load-bearing: without it the locked SELECT returns the stale
    identity-mapped object when the caller already loaded the row.
    """
    return db.query(model).filter(*criteria).populate_existing().with_for_update()


def lock_event(db: Session, event_id: uuid.UUID) -> Event:
    """Re-read the event under ``SELECT ... FOR UPDATE``, so concurrent writes to it serialize."""
    return lock_row(db, Event, Event.id == event_id).one()


def lock_live_event(db: Session, event_id: uuid.UUID) -> Event:
    """Lock an event under ``SELECT ... FOR UPDATE`` and re-check public visibility under lock."""
    geo = lock_row(db, Event, Event.id == event_id, *visible_events()).first()
    if geo is None:
        from app.services.events.errors import EventNotFoundError

        raise EventNotFoundError("Event not found")
    return geo

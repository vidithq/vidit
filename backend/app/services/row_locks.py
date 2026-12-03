import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, and_, or_
from sqlalchemy.orm import Query, Session

from app.errors import EventNotFoundError
from app.models.event import Event
from app.services.event_filters import visible_events


def lock_row[T](
    db: Session, model: type[T], *criteria: ColumnElement[bool], nowait: bool = False
) -> Query[T]:
    """``model``'s row matching ``criteria``, re-read under ``SELECT ... FOR UPDATE``; end it with
    ``.one()`` or ``.first()``.

    ``populate_existing()`` is load-bearing: without it the locked SELECT returns the stale
    identity-mapped object when the caller already loaded the row.

    ``nowait`` is for a lock taken out of order, behind one the caller already holds: a row
    another transaction holds fails the statement at once (``dependencies.LockTimeoutError``)
    where a wait could deadlock.
    """
    return db.query(model).filter(*criteria).populate_existing().with_for_update(nowait=nowait)


def lock_event(db: Session, event_id: uuid.UUID) -> Event:
    """Re-read the event under ``SELECT ... FOR UPDATE``, so concurrent writes to it serialize."""
    return lock_row(db, Event, Event.id == event_id).one()


def lock_live_event(db: Session, event_id: uuid.UUID) -> Event:
    """Lock an event under ``SELECT ... FOR UPDATE`` and re-check public visibility under lock."""
    geo = lock_row(db, Event, Event.id == event_id, *visible_events()).first()
    if geo is None:
        raise EventNotFoundError("Event not found")
    return geo


def claim_retryable_job[T](
    db: Session,
    model: type[T],
    *,
    timestamp_col: Any,
    stale_after: timedelta,
    max_attempts: int,
    on_exhausted: Callable[[Session, T, datetime], None] | None = None,
) -> T | None:
    """Claim the oldest queued or stale-running row of ``model`` with ``SKIP LOCKED``.

    Rows at or above ``max_attempts`` are failed (via ``on_exhausted`` when supplied, else
    stamped ``status = 'failed'`` and committed) before looping to the next candidate.
    """
    model_any: Any = model
    status_col: Any = model_any.status
    created_col: Any = model_any.created_at
    timestamp_key: str = timestamp_col.key
    while True:
        now = datetime.now(UTC)
        row = (
            db.query(model)
            .filter(
                or_(
                    status_col == "queued",
                    and_(status_col == "running", timestamp_col < now - stale_after),
                )
            )
            .order_by(created_col)
            .with_for_update(skip_locked=True)
            .first()
        )
        if row is None:
            return None
        row_any: Any = row
        if row_any.attempt_count >= max_attempts:
            if on_exhausted is not None:
                on_exhausted(db, row, now)
            else:
                setattr(row, timestamp_key, now)
                row_any.status = "failed"
                db.commit()
            continue
        row_any.status = "running"
        row_any.attempt_count += 1
        setattr(row, timestamp_key, now)
        db.commit()
        db.refresh(row)
        return row

"""Bulk shelving: many of the caller's events onto one case in one write.

Its own module because a search-named set reads ``services/search``, which
imports ``services/cases``. The rules are those of
:func:`services.cases.add_event`, with two differences:

* A state a case does not show is skipped and counted, not refused,
  since a selection or a search can go stale between the read and the write.
* At most :data:`schemas.case.MAX_CREATE_EVENTS` events per call
  (:class:`services.cases.TooManyEventsError` past it).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import NamedTuple

from sqlalchemy.orm import Session

from app.models.case import Case
from app.models.event import Event
from app.models.user import User
from app.schemas.case import MAX_CREATE_EVENTS, SearchMatch
from app.services.cases import (
    TooManyEventsError,
    filter_collectable_existing,
    insert_memberships,
    lock_owned_live_case,
    split_collectable,
)
from app.services.geolocator_credit import CARD_LOADS
from app.services.pagination import keyset_before
from app.services.search import collectable_matches


class BulkAddOutcome(NamedTuple):
    added: int
    already_in_case: int
    not_collectable: int


def count_matches(db: Session, *, match: SearchMatch, user: User) -> int:
    match.filters.validate()
    return collectable_matches(db, query=match.q, filters=match.filters, user=user).count()


def list_matches(
    db: Session,
    *,
    match: SearchMatch,
    user: User,
    limit: int,
    after: tuple[datetime, uuid.UUID] | None = None,
) -> list[Event]:
    """One window of the events :func:`count_matches` counts, newest first, over-fetched by one
    row for ``pagination.paged``."""
    match.filters.validate()
    query = collectable_matches(
        db,
        Event,
        query=match.q,
        filters=match.filters,
        user=user,
    ).options(*CARD_LOADS)
    if after is not None:
        query = query.filter(keyset_before(Event.created_at, Event.id, after))
    return query.order_by(Event.created_at.desc(), Event.id.desc()).limit(limit + 1).all()


def _too_many() -> TooManyEventsError:
    return TooManyEventsError(
        f"Add at most {MAX_CREATE_EVENTS} events at once; narrow the selection"
    )


def add_events(
    db: Session,
    *,
    case: Case,
    user: User,
    event_ids: Sequence[uuid.UUID] | None = None,
    match: SearchMatch | None = None,
    exclude_event_ids: Sequence[uuid.UUID] = (),
) -> BulkAddOutcome:
    """Put ``event_ids``, or the events ``match`` names, on ``case``. One transaction.

    A match resolves server-side to the caller's collectable events only, so it skips nothing
    on that ground. ``exclude_event_ids`` leaves events out of the match before the cap counts
    it, and is itself capped like ``event_ids``.

    A row already present, or one a concurrent add writes first, counts as
    ``already_in_case`` (:func:`services.cases.insert_memberships`).
    """
    case = lock_owned_live_case(db, case=case, user=user)
    if match is not None:
        match.filters.validate()
        if len(exclude_event_ids) > MAX_CREATE_EVENTS:
            raise _too_many()
        resolved = collectable_matches(db, query=match.q, filters=match.filters, user=user)
        if exclude_event_ids:
            resolved = resolved.filter(Event.id.notin_(exclude_event_ids))
        matched_ids = [event_id for (event_id,) in resolved.limit(MAX_CREATE_EVENTS + 1)]
        if len(matched_ids) > MAX_CREATE_EVENTS:
            raise _too_many()
        ids, not_collectable = filter_collectable_existing(db, event_ids=matched_ids, user=user)
    else:
        requested = list(event_ids or ())
        if len(requested) > MAX_CREATE_EVENTS:
            raise _too_many()
        ids, not_collectable = split_collectable(db, event_ids=requested, user=user)

    added = insert_memberships(db, case_id=case.id, event_ids=ids)
    db.commit()
    return BulkAddOutcome(
        added=added,
        already_in_case=len(ids) - added,
        not_collectable=not_collectable,
    )

"""Tag vocabulary reads, suggestions, and idempotent creation."""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import Subquery, select, union_all
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.constants import REFERENTIAL_MAX_ROWS
from app.models.event import Event
from app.models.source import EventSource, source_tags
from app.models.tag import Tag, event_tags
from app.services.event_filters import visible_events
from app.services.referentials import own_then_platform_suggestions, warn_if_truncated

logger = logging.getLogger(__name__)

SUGGESTED_TAGS_LIMIT = 16


def _live_uses() -> Subquery:
    """One row per use of a tag on a live event or on a source of one, with the event's owner."""
    on_event = (
        select(event_tags.c.tag_id, Event.owner_id)
        .join(Event, Event.id == event_tags.c.event_id)
        .where(*visible_events())
    )
    on_source = (
        select(source_tags.c.tag_id, Event.owner_id)
        .join(EventSource, EventSource.source_id == source_tags.c.source_id)
        .join(Event, Event.id == EventSource.event_id)
        .where(*visible_events())
    )
    return union_all(on_event, on_source).subquery()


def live_tags(db: Session) -> list[Tag]:
    """The tags on at least one live event or one of its sources, by name."""
    uses = _live_uses()
    rows = (
        db.query(Tag)
        .filter(Tag.id.in_(select(uses.c.tag_id)))
        .order_by(Tag.name)
        .limit(REFERENTIAL_MAX_ROWS)
        .all()
    )
    return warn_if_truncated(rows, label="GET /tags", logger=logger)


def suggested_tags(db: Session, user_id: uuid.UUID) -> list[Tag]:
    """The tags to offer in one click: the user's most used, then the platform's."""
    uses = _live_uses()
    return own_then_platform_suggestions(
        db,
        model=Tag,
        uses=uses,
        fk_col=uses.c.tag_id,
        user_id=user_id,
        limit=SUGGESTED_TAGS_LIMIT,
    )


def get_or_create_tag(db: Session, *, name: str) -> tuple[Tag, bool]:
    """Return ``(tag, created)`` for ``name``, returning the existing row on a racing insert."""
    existing = db.query(Tag).filter(Tag.name == name).first()
    if existing is not None:
        return existing, False

    tag = Tag(name=name)
    try:
        with db.begin_nested():
            db.add(tag)
    except IntegrityError:
        existing = db.query(Tag).filter(Tag.name == name).first()
        if existing is not None:
            return existing, False
        raise
    db.commit()
    return tag, True

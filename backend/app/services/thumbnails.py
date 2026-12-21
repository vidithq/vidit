"""One preview per event, shared by every card and case mosaic."""

from sqlalchemy import func, or_, select
from sqlalchemy.orm import selectinload
from sqlalchemy.orm.strategy_options import _AbstractLoad
from sqlalchemy.sql.elements import ColumnElement

from app.models.event import Event
from app.models.media import Media
from app.models.source import EventSource, Source, event_source_order
from app.schemas.media import MediaRead
from app.services.sanitize import extract_image_srcs


def thumbnail_loads() -> tuple[_AbstractLoad, ...]:
    return (
        selectinload(Event.event_sources).joinedload(EventSource.source).selectinload(Source.media),
        selectinload(Event.media),
    )


def has_thumbnail() -> ColumnElement[bool]:
    """Only rank events with a preview when filling a case mosaic."""
    # The outer join keeps a fileless first source ahead of later sources with files.
    first_file = (
        select(Media.id)
        .select_from(EventSource)
        .join(EventSource.source)
        .outerjoin(Source.media)
        .where(EventSource.event_id == Event.id, Source.hidden_at.is_(None))
        .order_by(*event_source_order())
        .limit(1)
        .correlate(Event)
        .scalar_subquery()
    )
    return or_(
        first_file.is_not(None),
        Event.media.any(or_(Event.proof == "", func.strpos(Event.proof, Media.storage_url) > 0)),
    )


def pick_thumbnail(geo: Event) -> Media | None:
    """Use the first visible source's file, then the current proof in document order."""
    first = next((es.source for es in geo.event_sources if es.source.hidden_at is None), None)
    if first is not None and first.media is not None:
        return first.media
    if not geo.media:
        return None
    if not geo.proof:
        return geo.media[0]
    # The event also owns files retained for past versions.
    files = {m.storage_url: m for m in geo.media}
    return next((files[src] for src in extract_image_srcs(geo.proof) if src in files), None)


def thumbnail_media(geo: Event) -> MediaRead | None:
    row = pick_thumbnail(geo)
    return MediaRead.model_validate(row) if row is not None else None

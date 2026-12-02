"""The card-thumbnail pick, in one home.

Each event card shows the file of its first source that has one and is not withheld (in source
order), else the first proof image (archive-imported and bot-created detections often carry only a proof
image).

Both halves live here so a surface cannot load one set of rows and pick from another:
:func:`thumbnail_loads` is the eager-load option set, :func:`pick_thumbnail` the pick. The
frontend never re-picks.
"""

from sqlalchemy import and_, or_
from sqlalchemy.orm import selectinload
from sqlalchemy.orm.strategy_options import _AbstractLoad
from sqlalchemy.sql.elements import ColumnElement

from app.models.event import Event
from app.models.media import Media
from app.models.source import EventSource, Source
from app.schemas.media import MediaRead


def thumbnail_loads() -> tuple[_AbstractLoad, ...]:
    """Load options matching every row :func:`pick_thumbnail` may pick, so list payloads never
    hydrate proof rows they will not show. ``selectinload``, never ``subqueryload``: with
    ``.and_()`` criteria subqueryload loses the outer correlation on a compiled-cache hit."""
    return (
        selectinload(Event.event_sources).joinedload(EventSource.source).selectinload(Source.media),
        selectinload(Event.media.and_(Media.kind == "image")),
    )


def has_thumbnail() -> ColumnElement[bool]:
    """Correlated EXISTS: the event carries a file a card may show."""
    return or_(
        Event.sources.any(and_(Source.hidden_at.is_(None), Source.media.has())),
        Event.media.any(Media.kind == "image"),
    )


def thumbnail_candidates(geo: Event) -> list[Media]:
    """The files a card may show, best first: the files of the sources that are not withheld in
    source order, then proof images."""
    files = [
        es.source.media
        for es in geo.event_sources
        if es.source.media is not None and es.source.hidden_at is None
    ]
    return files + [m for m in geo.media if m.kind == "image"]


def pick_thumbnail(geo: Event) -> Media | None:
    """First source file, else first proof image, else None."""
    candidates = thumbnail_candidates(geo)
    return candidates[0] if candidates else None


def thumbnail_media(geo: Event) -> MediaRead | None:
    """The card thumbnail as its wire shape, or None."""
    row = pick_thumbnail(geo)
    return MediaRead.model_validate(row) if row is not None else None

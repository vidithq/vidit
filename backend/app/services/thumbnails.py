"""The card-thumbnail pick, in one home.

Event cards use the first visible source file by default. Feed cards and case mosaics prefer
a source image, then a proof image, then the first visible clip.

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
from app.services.sanitize import extract_image_srcs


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


def pick_thumbnail(geo: Event, *, prefer_image: bool = False) -> Media | None:
    """Feed cards and case mosaics prefer a still image to a clip they never play."""
    video = None
    for link in geo.event_sources:
        source = link.source
        if source.hidden_at is not None or source.media is None:
            continue
        if not prefer_image or source.media.kind == "image":
            return source.media
        if video is None:
            video = source.media
    images = {m.storage_url: m for m in geo.media if m.kind == "image"}
    if images and geo.proof:
        # Past versions keep their files on the same event. Follow the live proof in order.
        return next((images[src] for src in extract_image_srcs(geo.proof) if src in images), video)
    return next(iter(images.values()), video)


def thumbnail_media(geo: Event, *, prefer_image: bool = False) -> MediaRead | None:
    """The card thumbnail as its wire shape, or None."""
    row = pick_thumbnail(geo, prefer_image=prefer_image)
    return MediaRead.model_validate(row) if row is not None else None

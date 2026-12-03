"""Shared read-model projections and visibility predicates for cases."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import date, datetime, time
from typing import Any, NamedTuple

from sqlalchemy import ColumnElement, Select, and_, exists, func, or_, select, union
from sqlalchemy.orm import Session, aliased

from app.models.case import Case, CaseEvent, CaseSource
from app.models.event import PUBLIC_STATUSES, Event
from app.models.media import Media
from app.models.site import Site
from app.models.source import EventSource, Source, source_tags
from app.models.tag import Tag, event_tags
from app.models.user import User
from app.schemas.case import CaseCoverTile, CaseRead
from app.schemas.tag import TagRead
from app.services.event_filters import (
    collectable_events,
    credited_to,
    visible_events,
    visible_sites,
)
from app.services.thumbnails import has_thumbnail, thumbnail_candidates, thumbnail_loads

# Stand-ins for a missing date and hour: keep order NULLS LAST and keyset comparisons single-tuple.
NO_DATE = date(9999, 12, 31)
NO_TIME = time(23, 59, 59, 999999)

# Tiles in the profile card's mosaic; generated into frontend ``lib/api-constants.ts``.
COVER_TILES = 4


class CaseStats(NamedTuple):
    event_count: int
    first_date: date | None
    last_date: date | None


EMPTY_STATS = CaseStats(event_count=0, first_date=None, last_date=None)


# Mirrored by frontend EventPicker.tsx (its date and id keys only); change both.
def chronological_key() -> tuple[Any, ...]:
    """The ascending sort key of a case's items."""
    return (
        func.coalesce(Event.occurred_date, NO_DATE),
        func.coalesce(Event.occurred_time, NO_TIME),
        Event.created_at,
        Event.id,
    )


def cursor_values(event: Event) -> tuple[date, time, datetime, uuid.UUID]:
    return (
        event.occurred_date or NO_DATE,
        event.occurred_time or NO_TIME,
        event.created_at,
        event.id,
    )


def visible_cases(model: Any = Case) -> tuple[ColumnElement[bool], ...]:
    """Not withheld, not deleted by its owner pending a report, and owned by a live account."""
    return (
        model.hidden_at.is_(None),
        model.deleted_at.is_(None),
        model.owner.has(User.deleted_at.is_(None)),
    )


def has_showable_item(*criteria: ColumnElement[bool]) -> ColumnElement[bool]:
    """Correlated EXISTS: this case holds at least one showable event matching ``criteria``."""
    return (
        select(1)
        .select_from(CaseEvent)
        .join(Event, Event.id == CaseEvent.event_id)
        .where(CaseEvent.case_id == Case.id, collectable_events(), *criteria)
        .correlate(Case)
        .exists()
    )


def stats_for(db: Session, case_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, CaseStats]:
    """A case with nothing showable is absent; default to :data:`EMPTY_STATS`."""
    if not case_ids:
        return {}
    rows = (
        db.query(
            CaseEvent.case_id,
            func.count(Event.id),
            func.min(Event.occurred_date),
            func.max(Event.occurred_date),
        )
        .select_from(CaseEvent)
        .join(Event, Event.id == CaseEvent.event_id)
        .filter(CaseEvent.case_id.in_(case_ids), collectable_events())
        .group_by(CaseEvent.case_id)
        .all()
    )
    return {
        case_id: CaseStats(event_count=count, first_date=first_date, last_date=last_date)
        for case_id, count, first_date, last_date in rows
    }


def version_ids(of: Any = Source.id) -> Select[tuple[uuid.UUID]]:
    """The ids of the source ``of`` names and, when it is a head, of its superseded versions:
    an event that cites any of them cites the source. Correlated to ``Source`` by default."""
    version = aliased(Source)
    return select(version.id).where(or_(version.id == of, version.head_id == of)).correlate(Source)


def visible_source_predicate(
    viewer: User | None,
    *,
    allow_removed_for_owner: bool = False,
) -> ColumnElement[bool]:
    """SQL predicate for a ``Source`` row readable by ``viewer``.

    A source originated by an event or a site keeps that record's visibility rules even when
    attached to a public case, so hiding or soft-deleting the originating event or site
    immediately filters the source out of every case read and export. A head is cited by the
    events that cite any of its versions (:func:`version_ids`). A standalone source is readable
    whenever it is live, not withheld, and owned by a live account. The owner of a non-site
    source reads it wherever it is cited, unless it or an event of the owner that
    cites it is withheld or deleted.
    """
    cited = EventSource.source_id.in_(version_ids())
    has_event = exists().where(cited)
    if viewer is not None and viewer.is_admin:
        live_event = exists().where(
            cited,
            EventSource.event_id == Event.id,
            Event.deleted_at.is_(None),
        )
        admin_visible = and_(
            Source.deleted_at.is_(None),
            or_(Source.is_standalone.is_(True), ~has_event, live_event),
        )
        return (
            admin_visible
            if allow_removed_for_owner
            else and_(Source.removed_at.is_(None), admin_visible)
        )

    public_event_status = Event.status.in_(PUBLIC_STATUSES)
    event_cond = and_(
        *visible_events(),
        or_(public_event_status, credited_to([viewer.id]))
        if viewer is not None
        else public_event_status,
    )
    via_event = exists().where(
        cited,
        EventSource.event_id == Event.id,
        event_cond,
    )

    via_standalone = and_(
        Source.site_id.is_(None),
        Source.is_standalone.is_(True),
        Source.owner.has(User.deleted_at.is_(None)),
    )

    site_public = and_(*visible_sites())
    site_owner = (
        and_(Site.hidden_at.is_(None), Site.owner_id == viewer.id) if viewer is not None else None
    )
    live_site = or_(site_public, site_owner) if site_owner is not None else site_public
    site_cond = (
        or_(
            and_(Source.removed_at.is_(None), live_site),
            and_(Source.removed_at.is_not(None), site_owner),
        )
        if allow_removed_for_owner and site_owner is not None
        else and_(Source.removed_at.is_(None), live_site)
    )
    via_site = and_(
        Source.site_id.is_not(None),
        exists().where(Site.id == Source.site_id, site_cond),
    )

    # Explicit aliases prevent SQLAlchemy from correlating against outer Case / CaseSource joins.
    case_source_alias = aliased(CaseSource)
    case_alias = aliased(Case)
    case_visible = and_(*visible_cases(case_alias))
    case_cond = (
        or_(
            case_visible,
            and_(
                case_alias.hidden_at.is_(None),
                case_alias.deleted_at.is_(None),
                case_alias.owner_id == viewer.id,
            ),
        )
        if viewer is not None
        else case_visible
    )
    via_standalone_case = and_(
        Source.site_id.is_(None),
        ~has_event,
        exists().where(
            case_source_alias.source_id == Source.id,
            case_source_alias.case_id == case_alias.id,
            case_cond,
        ),
    )
    routes = [via_standalone, via_event, via_site, via_standalone_case]
    if viewer is not None:
        own_withdrawn_event = exists().where(
            cited,
            EventSource.event_id == Event.id,
            Event.owner_id == viewer.id,
            ~and_(*visible_events()),
        )
        routes.append(
            and_(Source.site_id.is_(None), Source.owner_id == viewer.id, ~own_withdrawn_event)
        )
    return and_(
        Source.deleted_at.is_(None),
        Source.hidden_at.is_(None),
        or_(*routes),
    )


def source_counts_for(
    db: Session, case_ids: Sequence[uuid.UUID], *, viewer: User | None = None
) -> dict[uuid.UUID, int]:
    """Count visible collected sources linked to each case."""
    if not case_ids:
        return {}
    rows = (
        db.query(CaseSource.case_id, func.count(CaseSource.source_id))
        .join(Source, Source.id == CaseSource.source_id)
        .filter(CaseSource.case_id.in_(case_ids), visible_source_predicate(viewer))
        .group_by(CaseSource.case_id)
        .all()
    )
    return {case_id: count for case_id, count in rows}


def _tile_media(event: Event) -> Media | None:
    """Prefer an image over a source clip since mosaic tiles never play."""
    candidates = thumbnail_candidates(event)
    if not candidates:
        return None
    return next((row for row in candidates if row.kind == "image"), candidates[0])


def cover_tiles_for(
    db: Session, case_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, list[CaseCoverTile]]:
    """The mosaic of each case: up to :data:`COVER_TILES` non-graphic items chronologically."""
    if not case_ids:
        return {}
    ranked = (
        select(
            CaseEvent.case_id.label("case_id"),
            CaseEvent.event_id.label("event_id"),
            func.row_number()
            .over(
                partition_by=CaseEvent.case_id,
                order_by=chronological_key(),
            )
            .label("rank"),
        )
        .select_from(CaseEvent)
        .join(Event, Event.id == CaseEvent.event_id)
        .where(
            CaseEvent.case_id.in_(case_ids),
            collectable_events(),
            ~Event.is_graphic,
            has_thumbnail(),
        )
        .subquery()
    )
    rows = (
        db.query(ranked.c.case_id, Event)
        .select_from(ranked)
        .join(Event, Event.id == ranked.c.event_id)
        .options(*thumbnail_loads())
        .filter(ranked.c.rank <= COVER_TILES)
        .order_by(ranked.c.case_id, ranked.c.rank)
        .all()
    )
    tiles: dict[uuid.UUID, list[CaseCoverTile]] = {}
    for case_id, event in rows:
        media = _tile_media(event)
        if media is None:
            continue
        tiles.setdefault(case_id, []).append(
            CaseCoverTile(
                url=media.storage_url,
                kind=media.kind,
                role=media.role,
            )
        )
    return tiles


def tags_for(
    db: Session, case_ids: Sequence[uuid.UUID], *, viewer: User | None = None
) -> dict[uuid.UUID, list[TagRead]]:
    """Union of visible collected sources' tags and collectable events'/sources' tags, ordered by name."""
    if not case_ids:
        return {}
    collected_source_tags = (
        select(CaseSource.case_id, source_tags.c.tag_id)
        .join(Source, Source.id == CaseSource.source_id)
        .join(source_tags, source_tags.c.source_id == CaseSource.source_id)
        .where(CaseSource.case_id.in_(case_ids), visible_source_predicate(viewer))
    )
    event_item_tags = (
        select(CaseEvent.case_id, event_tags.c.tag_id)
        .join(Event, Event.id == CaseEvent.event_id)
        .join(event_tags, event_tags.c.event_id == Event.id)
        .where(CaseEvent.case_id.in_(case_ids), collectable_events())
    )
    event_source_tags = (
        select(CaseEvent.case_id, source_tags.c.tag_id)
        .join(Event, Event.id == CaseEvent.event_id)
        .join(EventSource, EventSource.event_id == Event.id)
        .join(Source, Source.id == EventSource.source_id)
        .join(source_tags, source_tags.c.source_id == EventSource.source_id)
        .where(CaseEvent.case_id.in_(case_ids), collectable_events(), Source.hidden_at.is_(None))
    )
    all_case_tags = union(collected_source_tags, event_item_tags, event_source_tags).subquery()
    rows = (
        db.query(all_case_tags.c.case_id, Tag)
        .join(Tag, Tag.id == all_case_tags.c.tag_id)
        .order_by(all_case_tags.c.case_id, Tag.name)
        .all()
    )
    tags: dict[uuid.UUID, list[TagRead]] = {}
    for case_id, tag in rows:
        tags.setdefault(case_id, []).append(TagRead.model_validate(tag, from_attributes=True))
    return tags


def build_case_reads(
    db: Session, cases: Sequence[Case], *, viewer: User | None = None
) -> list[CaseRead]:
    case_ids = [case.id for case in cases]
    stats = stats_for(db, case_ids)
    source_counts = source_counts_for(db, case_ids, viewer=viewer)
    tiles = cover_tiles_for(db, case_ids)
    tags = tags_for(db, case_ids, viewer=viewer)
    reads: list[CaseRead] = []
    for case in cases:
        row_stats = stats.get(case.id, EMPTY_STATS)
        reads.append(
            CaseRead(
                id=case.id,
                owner=case.owner,
                title=case.title,
                description=case.description,
                description_text=case.description_text,
                cover=tiles.get(case.id, []),
                tags=tags.get(case.id, []),
                event_count=row_stats.event_count,
                source_count=source_counts.get(case.id, 0),
                first_date=row_stats.first_date,
                last_date=row_stats.last_date,
                created_at=case.created_at,
                updated_at=case.updated_at,
                hidden_at=case.hidden_at,
            )
        )
    return reads

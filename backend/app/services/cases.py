"""Personal cases: create, curate, and read (``docs/api.md#cases``).

What a case shows is one predicate, :func:`services.event_filters.collectable_events`.
An event joins only the cases of an analyst credited on it, and no SQL constraint spans
the tables, so :func:`ensure_collectable` enforces it.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, time
from typing import Any, NamedTuple

from sqlalchemy import ColumnElement, and_, exists, func, or_, select, union
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, joinedload, selectinload

from app.errors import CodedError
from app.models.case import Case, CaseEvent, CaseSource
from app.models.content_report import ContentReport
from app.models.event import STATUS_GEOLOCATED, Event
from app.models.media import Media
from app.models.site import Site
from app.models.source import EventSource, Source, source_tags
from app.models.tag import Tag, event_tags
from app.models.user import User
from app.schemas.case import (
    DESCRIPTION_MAX_LENGTH,
    CaseCoverTile,
    CaseDetail,
    CaseMembershipRead,
    CaseRead,
)
from app.schemas.source import SourceCreate
from app.schemas.tag import TagRead
from app.services import sites as sites_service
from app.services.event_filters import collectable_events, credited_to, visible_events
from app.services.events.errors import EventNotFoundError, SourceNotFoundError
from app.services.events.sources import (
    build_source_read,
    create_standalone_source,
    delete_orphan_sources,
)
from app.services.evidence_intake import StoredObject, media_objects, sweep_unreferenced
from app.services.geolocator_credit import CARD_LOADS
from app.services.pagination import keyset_after, keyset_before
from app.services.permissions import ensure_owner
from app.services.row_locks import lock_row
from app.services.sanitize import html_text, sanitize_html
from app.services.thumbnails import has_thumbnail, thumbnail_candidates, thumbnail_loads


class CaseNotFoundError(CodedError):
    code = "case_not_found"
    status_code = 404


class EventNotCollectableError(CodedError):
    code = "event_not_collectable"
    status_code = 409


class NotCreditedError(CodedError):
    code = "not_credited"
    status_code = 403


class InvalidDescriptionError(CodedError):
    code = "invalid_description"
    status_code = 400


class TooManyEventsError(CodedError):
    code = "too_many_events"
    status_code = 422


# Stand-ins for a missing date and hour: they make the order NULLS LAST and
# keep the keyset a single row comparison (comparing against NULL is unknown
# and would drop the page cut). A real 9999-12-31 event ties with an undated
# one; the ``created_at, id`` tail breaks the tie.
NO_DATE = date(9999, 12, 31)
NO_TIME = time(23, 59, 59, 999999)

# Rows the add-to-case popover lists, unpaged. Past the cap the older
# cases are absent from it silently.
MAX_POPOVER_CASES = 100

_CASE_READ_LOADS = (joinedload(Case.owner),)

_CASE_SOURCE_LOADS = (
    selectinload(Case.case_sources)
    .joinedload(CaseSource.source)
    .options(selectinload(Source.links), selectinload(Source.tags), selectinload(Source.media))
)

_CASE_DETAIL_LOADS = (*_CASE_READ_LOADS, _CASE_SOURCE_LOADS)


# Mirrored by frontend EventPicker.tsx (its date and id keys only); change both.
def chronological_key() -> tuple[Any, ...]:
    """The ascending sort key of a case's items. The ``ORDER BY``, the keyset predicate and
    the cursor (:func:`cursor_values`) must agree on it."""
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


class CaseStats(NamedTuple):
    event_count: int
    first_date: date | None
    last_date: date | None


_EMPTY_STATS = CaseStats(event_count=0, first_date=None, last_date=None)


def visible_cases() -> tuple[ColumnElement[bool], ...]:
    """Not withheld, not deleted by its owner pending a report, and owned by a live account."""
    return (
        Case.hidden_at.is_(None),
        Case.deleted_at.is_(None),
        Case.owner.has(User.deleted_at.is_(None)),
    )


def has_showable_item(*criteria: ColumnElement[bool]) -> ColumnElement[bool]:
    """Correlated EXISTS: this case holds at least one showable event, matching
    ``criteria`` when given."""
    return (
        select(1)
        .select_from(CaseEvent)
        .join(Event, Event.id == CaseEvent.event_id)
        .where(CaseEvent.case_id == Case.id, collectable_events(), *criteria)
        .correlate(Case)
        .exists()
    )


def stats_for(db: Session, case_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, CaseStats]:
    """A case with nothing showable is absent; default to :data:`_EMPTY_STATS`."""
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


def source_counts_for(db: Session, case_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, int]:
    """Count collected sources linked to each case."""
    if not case_ids:
        return {}
    rows = (
        db.query(CaseSource.case_id, func.count(CaseSource.source_id))
        .filter(CaseSource.case_id.in_(case_ids))
        .group_by(CaseSource.case_id)
        .all()
    )
    return {case_id: count for case_id, count in rows}


# Tiles in the profile card's mosaic; a fifth would be too small to read.
# Generated into the frontend's ``lib/api-constants.ts``.
COVER_TILES = 4


def _tile_media(event: Event) -> Media | None:
    """:func:`services.thumbnails.pick_thumbnail`, except a tile prefers an image over a source
    clip, since a tile never plays. Every other card surface names the item's own footage."""
    candidates = thumbnail_candidates(event)
    if not candidates:
        return None
    return next((row for row in candidates if row.kind == "image"), candidates[0])


def cover_tiles_for(
    db: Session, case_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, list[CaseCoverTile]]:
    """The mosaic of each case: up to :data:`COVER_TILES` collectable items in
    chronological order, one tile each from :func:`_tile_media`. A graphic item is skipped, so
    no reader meets it on a card they did not open.

    A tile carries ``role`` because proof images have no display derivative
    (``services/storage.upload_proof_image``), so a client reads the original.
    """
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


def tags_for(db: Session, case_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, list[TagRead]]:
    """The union of each case's collected sources' tags and the tags of its collectable events and
    their sources, ordered by name. A case with nothing tagged is absent."""
    if not case_ids:
        return {}
    collected_source_tags = (
        select(CaseSource.case_id, source_tags.c.tag_id)
        .join(source_tags, source_tags.c.source_id == CaseSource.source_id)
        .where(CaseSource.case_id.in_(case_ids))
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
        .join(source_tags, source_tags.c.source_id == EventSource.source_id)
        .where(CaseEvent.case_id.in_(case_ids), collectable_events())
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


def build_case_reads(db: Session, cases: Sequence[Case]) -> list[CaseRead]:
    case_ids = [case.id for case in cases]
    stats = stats_for(db, case_ids)
    source_counts = source_counts_for(db, case_ids)
    tiles = cover_tiles_for(db, case_ids)
    tags = tags_for(db, case_ids)
    reads: list[CaseRead] = []
    for case in cases:
        row_stats = stats.get(case.id, _EMPTY_STATS)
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


def build_case_detail(db: Session, case: Case) -> CaseDetail:
    loaded = db.query(Case).options(*_CASE_DETAIL_LOADS).filter(Case.id == case.id).one()
    read = build_case_reads(db, [loaded])[0]
    sources = [build_source_read(cs.source, role=None) for cs in loaded.case_sources]
    return CaseDetail(**read.model_dump(), sources=sources)


def resolve_case(db: Session, *, case_id: uuid.UUID, viewer: User | None) -> Case:
    """A publicly visible case, or any case for an admin."""
    query = db.query(Case).options(*_CASE_DETAIL_LOADS).filter(Case.id == case_id)
    if viewer is None or not viewer.is_admin:
        query = query.filter(*visible_cases())
    case = query.first()
    if case is None:
        raise CaseNotFoundError("Case not found")
    return case


def ensure_owned_live(case: Case, user: User) -> None:
    """403 unless ``user`` owns ``case``, then 404 once its owner deleted it: an admin reads
    a deleted case to judge its report, but nobody writes to it."""
    ensure_owner(case, user)
    if case.deleted_at is not None:
        raise CaseNotFoundError("Case not found")


def lock_owned_live_case(db: Session, *, case: Case, user: User) -> Case:
    """Lock ``case`` under ``SELECT ... FOR UPDATE`` and verify visibility, ownership, and liveness."""
    locked = lock_row(db, Case, Case.id == case.id).first()
    if locked is None or (locked.hidden_at is not None and not user.is_admin):
        raise CaseNotFoundError("Case not found")
    ensure_owned_live(locked, user)
    return locked


def _refuse_uncredited(credited: bool) -> None:
    if not credited:
        raise NotCreditedError("Not authorized")


def ensure_credited(db: Session, *, event_id: uuid.UUID, user: User) -> None:
    credited = db.query(credited_to([user.id])).filter(Event.id == event_id).scalar()
    _refuse_uncredited(bool(credited))


def ensure_collectable(db: Session, *, event_ids: Sequence[uuid.UUID], user: User) -> None:
    """Per id, in arrival order: an unknown event is a 404, an uncredited one a 403, and a state a
    case does not show a 409."""
    rows = _eligibility(db, event_ids=event_ids, user=user)
    for event_id in event_ids:
        row = _known(rows, event_id)
        if not row.collectable:
            raise EventNotCollectableError("This event is not one a case can hold")


def split_collectable(
    db: Session, *, event_ids: Sequence[uuid.UUID], user: User
) -> tuple[list[uuid.UUID], int]:
    """The ids a case of ``user``'s can hold, in arrival order, and how many it cannot:
    :func:`ensure_collectable` with a state a case does not show counted, not refused."""
    rows = _eligibility(db, event_ids=event_ids, user=user)
    collectable = [event_id for event_id in event_ids if _known(rows, event_id).collectable]
    return collectable, len(event_ids) - len(collectable)


def filter_collectable_existing(
    db: Session, *, event_ids: Sequence[uuid.UUID], user: User
) -> tuple[list[uuid.UUID], int]:
    """Lock ``event_ids`` and keep those still collectable by ``user``, counting dropped rows."""
    rows = _eligibility(db, event_ids=event_ids, user=user)
    collectable = [
        event_id
        for event_id in event_ids
        if (row := rows.get(event_id)) is not None and row.credited and row.collectable
    ]
    return collectable, len(event_ids) - len(collectable)


def _eligibility(
    db: Session, *, event_ids: Sequence[uuid.UUID], user: User
) -> dict[uuid.UUID, Any]:
    if not event_ids:
        return {}
    return {
        row.id: row
        for row in lock_row(db, Event, Event.id.in_(event_ids))
        .with_entities(
            Event.id,
            credited_to([user.id]).label("credited"),
            collectable_events().label("collectable"),
        )
        .order_by(Event.id)
    }


def _known(rows: dict[uuid.UUID, Any], event_id: uuid.UUID) -> Any:
    row = rows.get(event_id)
    if row is None:
        raise EventNotFoundError("Event not found")
    _refuse_uncredited(row.credited)
    return row


class _CheckedDescription(NamedTuple):
    html: str
    text: str


def _checked_description(description: str) -> _CheckedDescription:
    """Sanitise a description and judge it on its text projection, so bolding a word costs no
    characters and blank paragraphs are a missing description."""
    try:
        html = sanitize_html(description, allow_images=False)
    except ValueError as exc:
        raise InvalidDescriptionError(str(exc)) from exc
    text = html_text(html)
    if not text:
        raise InvalidDescriptionError("A description must not be empty")
    if len(text) > DESCRIPTION_MAX_LENGTH:
        raise InvalidDescriptionError(
            f"A description must be at most {DESCRIPTION_MAX_LENGTH} characters"
        )
    return _CheckedDescription(html=html, text=text)


def visible_source_ids(
    db: Session,
    source_ids: Sequence[uuid.UUID],
    viewer: User | None,
    *,
    allow_removed_for_owner: bool = False,
) -> set[uuid.UUID]:
    """Subset of ``source_ids`` readable by ``viewer`` through a visible event, case, or site."""
    ids = list(dict.fromkeys(source_ids))
    if not ids:
        return set()
    if viewer is not None and viewer.is_admin:
        return set(db.scalars(select(Source.id).where(Source.id.in_(ids))))

    event_cond = and_(
        *visible_events(),
        or_(Event.status == STATUS_GEOLOCATED, credited_to([viewer.id]))
        if viewer is not None
        else Event.status == STATUS_GEOLOCATED,
    )
    via_event = exists().where(
        EventSource.source_id == Source.id,
        EventSource.event_id == Event.id,
        event_cond,
    )

    case_cond = (
        or_(
            and_(*visible_cases()),
            and_(
                Case.hidden_at.is_(None),
                Case.deleted_at.is_(None),
                Case.owner_id == viewer.id,
            ),
        )
        if viewer is not None
        else and_(*visible_cases())
    )
    via_case = exists().where(
        CaseSource.source_id == Source.id,
        CaseSource.case_id == Case.id,
        case_cond,
    )

    site_public = and_(*sites_service.visible_sites())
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

    return set(
        db.scalars(
            select(Source.id).where(
                Source.id.in_(ids),
                or_(via_event, via_case, via_site),
            )
        )
    )


def source_visible_to(
    db: Session,
    source: Source,
    viewer: User | None,
    *,
    allow_removed_for_owner: bool = False,
) -> bool:
    """Whether ``viewer`` can read ``source`` through a visible event, case, or site."""
    if viewer is not None and viewer.is_admin:
        return True
    return source.id in visible_source_ids(
        db, [source.id], viewer, allow_removed_for_owner=allow_removed_for_owner
    )


def _resolve_attachable_sources(
    db: Session, *, source_ids: Sequence[uuid.UUID], user: User
) -> dict[uuid.UUID, Source]:
    if not source_ids:
        return {}
    rows = (
        db.query(Source)
        .options(selectinload(Source.links), selectinload(Source.tags), selectinload(Source.media))
        .filter(Source.id.in_(source_ids))
        .all()
    )
    by_id = {row.id: row for row in rows}
    visible = set(by_id) if user.is_admin else visible_source_ids(db, list(by_id), user)
    for source_id in source_ids:
        if source_id not in visible:
            raise SourceNotFoundError(f"Source {source_id} not found")
    return by_id


def sync_case_sources(
    db: Session,
    *,
    case: Case,
    source_ids: Sequence[uuid.UUID],
    extensions_by_source_id: Mapping[uuid.UUID, dict[str, Any]] | None = None,
) -> list[StoredObject]:
    """Synchronize ``case.case_sources`` to ``source_ids``, delete orphaned sources, and return
    any dropped stored objects to sweep post-commit."""
    desired = list(dict.fromkeys(source_ids))
    desired_set = set(desired)
    existing_by_id = {cs.source_id: cs for cs in case.case_sources}

    dropped_ids: list[uuid.UUID] = []
    removed: list[StoredObject] = []
    with db.no_autoflush:
        for cs in list(case.case_sources):
            if cs.source_id not in desired_set:
                dropped_ids.append(cs.source_id)
                if cs.source.media is not None:
                    removed.extend(media_objects([cs.source.media]))
                case.case_sources.remove(cs)
        for position, source_id in enumerate(desired):
            existing = existing_by_id.get(source_id)
            exts = (
                extensions_by_source_id.get(source_id, {})
                if extensions_by_source_id is not None
                else None
            )
            if existing is not None:
                existing.position = position
                if exts is not None:
                    existing.osa_extensions = exts
            else:
                row = CaseSource(case_id=case.id, source_id=source_id, position=position)
                if exts is not None:
                    row.osa_extensions = exts
                db.add(row)
    db.flush()
    delete_orphan_sources(db, dropped_ids)
    return removed


def create_case(
    db: Session,
    *,
    owner: User,
    title: str,
    description: str,
    event_ids: Sequence[uuid.UUID] = (),
    source_ids: Sequence[uuid.UUID] = (),
) -> Case:
    """``event_ids`` and ``source_ids`` join in the same transaction, so one refusal takes the
    whole create with it. The caller de-duplicates and caps them (``schemas/case.CaseCreate``)."""
    checked = _checked_description(description)
    case = Case(
        owner_id=owner.id,
        title=title,
        description=checked.html,
        description_text=checked.text,
    )
    db.add(case)
    db.flush()
    ensure_collectable(db, event_ids=event_ids, user=owner)
    db.add_all(CaseEvent(case_id=case.id, event_id=event_id) for event_id in event_ids)
    if source_ids:
        _resolve_attachable_sources(db, source_ids=source_ids, user=owner)
        db.add_all(
            CaseSource(case_id=case.id, source_id=source_id, position=position)
            for position, source_id in enumerate(dict.fromkeys(source_ids))
        )
    db.commit()
    return case


def update_case_details(
    db: Session,
    *,
    case: Case,
    user: User,
    title: str,
    description: str,
    fields_set: set[str] | None = None,
    source_ids: Sequence[uuid.UUID] = (),
) -> Case:
    """Ownership is settled first: a stranger gets a 403 whatever the body."""
    case = lock_owned_live_case(db, case=case, user=user)
    checked = _checked_description(description)
    fields = fields_set if fields_set is not None else set()
    case.title = title
    case.description = checked.html
    case.description_text = checked.text
    removed: list[StoredObject] = []
    if "source_ids" in fields:
        _resolve_attachable_sources(db, source_ids=source_ids, user=user)
        removed = sync_case_sources(db, case=case, source_ids=source_ids)
    db.commit()
    if removed:
        sweep_unreferenced(db, removed, context=f"case {case.id} update sources")
    return case


def add_source(
    db: Session,
    *,
    case: Case,
    user: User,
    source_id: uuid.UUID | None = None,
    source_spec: SourceCreate | None = None,
    position: int | None = None,
) -> Source:
    """Attach an existing source or create a new collected source on ``case``."""
    case = lock_owned_live_case(db, case=case, user=user)
    if source_id is not None:
        source = _resolve_attachable_sources(db, source_ids=[source_id], user=user)[source_id]
        existing = (
            db.query(CaseSource)
            .filter(CaseSource.case_id == case.id, CaseSource.source_id == source.id)
            .first()
        )
        if existing is not None:
            if position is not None:
                existing.position = position
                db.commit()
            return _load_source(db, source.id)
    elif source_spec is not None:
        source = create_standalone_source(db, spec=source_spec, uploader=user)
    else:
        raise SourceNotFoundError("Either source_id or source is required")

    if position is None:
        max_pos = db.scalar(
            select(func.max(CaseSource.position)).where(CaseSource.case_id == case.id)
        )
        position = 0 if max_pos is None else max_pos + 1
    db.add(CaseSource(case_id=case.id, source_id=source.id, position=position))
    db.commit()
    return _load_source(db, source.id)


def _load_source(db: Session, source_id: uuid.UUID) -> Source:
    return (
        db.query(Source)
        .options(selectinload(Source.links), selectinload(Source.tags), selectinload(Source.media))
        .filter(Source.id == source_id)
        .one()
    )


def remove_source(db: Session, *, case: Case, source_id: uuid.UUID, user: User) -> None:
    """Detach a collected source from ``case`` (idempotent) and delete it if orphaned."""
    case = lock_owned_live_case(db, case=case, user=user)
    row = (
        db.query(CaseSource)
        .options(joinedload(CaseSource.source).joinedload(Source.media))
        .filter(CaseSource.case_id == case.id, CaseSource.source_id == source_id)
        .first()
    )
    if row is None:
        return
    objects = media_objects([row.source.media]) if row.source.media is not None else []
    db.delete(row)
    db.flush()
    delete_orphan_sources(db, [source_id])
    db.commit()
    if objects:
        sweep_unreferenced(db, objects, context=f"case {case.id} remove source {source_id}")


def _case_source_cleanup_targets(
    db: Session, case_id: uuid.UUID
) -> tuple[list[uuid.UUID], list[StoredObject]]:
    rows = (
        db.query(CaseSource)
        .options(joinedload(CaseSource.source).joinedload(Source.media))
        .filter(CaseSource.case_id == case_id)
        .all()
    )
    source_ids = [row.source_id for row in rows]
    objects = media_objects(row.source.media for row in rows if row.source.media is not None)
    return source_ids, objects


def owned_case_source_cleanup_targets(
    db: Session, owner_id: uuid.UUID
) -> tuple[list[uuid.UUID], list[StoredObject]]:
    """Source ids and stored media of every collected source on ``owner_id``'s cases."""
    rows = (
        db.query(CaseSource)
        .join(Case, Case.id == CaseSource.case_id)
        .options(joinedload(CaseSource.source).joinedload(Source.media))
        .filter(Case.owner_id == owner_id)
        .all()
    )
    source_ids = [row.source_id for row in rows]
    objects = media_objects(row.source.media for row in rows if row.source.media is not None)
    return source_ids, objects


def _has_open_report(db: Session, case_id: uuid.UUID) -> bool:
    return bool(
        db.query(
            select(ContentReport.id)
            .where(
                ContentReport.case_id == case_id,
                ContentReport.resolved_at.is_(None),
            )
            .exists()
        ).scalar()
    )


def delete_case(db: Session, *, case: Case, user: User) -> None:
    """Erase ``case``, or only stamp ``deleted_at`` while an open content report names it,
    so the moderators keep the evidence until :func:`erase_if_released`."""
    # Locked like ``services/reports.resolve_report`` locks it, and both decide on the open
    # reports after the lock, so whichever runs second sees the other's write: a delete racing
    # the last verdict either erases at once or is erased by the verdict.
    locked = lock_owned_live_case(db, case=case, user=user)
    objects: list[StoredObject] = []
    if _has_open_report(db, locked.id):
        if locked.deleted_at is None:
            locked.deleted_at = datetime.now(UTC)
    else:
        source_ids, objects = _case_source_cleanup_targets(db, locked.id)
        db.delete(locked)
        db.flush()
        delete_orphan_sources(db, source_ids)
    db.commit()
    if objects:
        sweep_unreferenced(db, objects, context=f"case {locked.id} delete")


def erase_if_released(db: Session, *, case: Case) -> list[StoredObject] | None:
    """Erase a case its owner deleted once no open report names it, returning the stored objects
    of its collected sources to sweep after commit, or ``None`` if it stays. The caller holds the
    row lock and commits."""
    if case.deleted_at is None or _has_open_report(db, case.id):
        return None
    source_ids, objects = _case_source_cleanup_targets(db, case.id)
    db.delete(case)
    db.flush()
    delete_orphan_sources(db, source_ids)
    return objects


def add_event(db: Session, *, case: Case, event_id: uuid.UUID, user: User) -> None:
    """Idempotent. Locks the case and event rows before checking collectability and inserting."""
    case = lock_owned_live_case(db, case=case, user=user)
    ensure_collectable(db, event_ids=[event_id], user=user)
    insert_memberships(db, case_id=case.id, event_ids=[event_id])
    db.commit()


def insert_memberships(db: Session, *, case_id: uuid.UUID, event_ids: Sequence[uuid.UUID]) -> int:
    """Stage the memberships of ``event_ids`` the case lacks and return how many it wrote.

    ``ON CONFLICT DO NOTHING`` on the membership key is the idempotency: a row already present,
    or one a concurrent add writes first, is skipped. Any other violation, such as a foreign key
    to a vanished row, raises.
    """
    if not event_ids:
        return 0
    now = datetime.now(UTC)
    inserted = db.execute(
        insert(CaseEvent)
        .values(
            [{"case_id": case_id, "event_id": event_id, "added_at": now} for event_id in event_ids]
        )
        .on_conflict_do_nothing(index_elements=["case_id", "event_id"])
        .returning(CaseEvent.event_id)
    ).all()
    return len(inserted)


def remove_event(db: Session, *, case: Case, event_id: uuid.UUID, user: User) -> None:
    """Idempotent. Eligibility is not re-checked, so an owner can always clear a membership whose
    event has since closed or been withheld."""
    case = lock_owned_live_case(db, case=case, user=user)
    row = (
        db.query(CaseEvent)
        .filter(
            CaseEvent.case_id == case.id,
            CaseEvent.event_id == event_id,
        )
        .first()
    )
    if row is None:
        return
    db.delete(row)
    db.commit()


def list_items(
    db: Session,
    *,
    case_id: uuid.UUID,
    limit: int,
    cursor: tuple[date, time, datetime, uuid.UUID] | None = None,
) -> list[Event]:
    """One window of the case's events in :func:`chronological_key` order, over-fetched
    by one row for ``pagination.paged``."""
    key = chronological_key()
    query = (
        db.query(Event)
        .select_from(CaseEvent)
        .join(Event, Event.id == CaseEvent.event_id)
        .options(*CARD_LOADS)
        .filter(CaseEvent.case_id == case_id, collectable_events())
    )
    if cursor is not None:
        query = query.filter(keyset_after(key, cursor))
    return query.order_by(*key).limit(limit + 1).all()


def list_owned_cases(
    db: Session,
    *,
    owner_id: uuid.UUID,
    include_empty: bool,
    limit: int,
    cursor: tuple[datetime, uuid.UUID] | None,
) -> list[Case]:
    """One window, newest first, over-fetched by one row for ``pagination.paged``.
    ``include_empty`` is the owner's view. Withheld cases stay out of default listings."""
    query = db.query(Case).options(*_CASE_READ_LOADS)
    query = query.filter(Case.owner_id == owner_id, *visible_cases())
    if not include_empty:
        query = query.filter(has_showable_item())
    if cursor is not None:
        query = query.filter(keyset_before(Case.created_at, Case.id, cursor))
    return query.order_by(Case.created_at.desc(), Case.id.desc()).limit(limit + 1).all()


def list_memberships(db: Session, *, owner: User, event_id: uuid.UUID) -> list[CaseMembershipRead]:
    cases = (
        db.query(Case)
        .filter(Case.owner_id == owner.id, *visible_cases())
        .order_by(Case.created_at.desc(), Case.id.desc())
        .limit(MAX_POPOVER_CASES)
        .all()
    )
    case_ids = [case.id for case in cases]
    member_ids: set[uuid.UUID] = set()
    if cases:
        member_ids = {
            case_id
            for (case_id,) in db.query(CaseEvent.case_id)
            .filter(
                CaseEvent.event_id == event_id,
                CaseEvent.case_id.in_(case_ids),
            )
            .all()
        }
    stats = stats_for(db, case_ids)
    tiles = cover_tiles_for(db, case_ids)
    return [
        CaseMembershipRead(
            id=case.id,
            title=case.title,
            cover=tiles.get(case.id, []),
            event_count=stats.get(case.id, _EMPTY_STATS).event_count,
            in_case=case.id in member_ids,
        )
        for case in cases
    ]

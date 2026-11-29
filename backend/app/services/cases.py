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

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Query as SAQuery
from sqlalchemy.orm import Session, joinedload, selectinload

from app.errors import CodedError, EventNotFoundError
from app.models.case import Case, CaseEvent, CaseSource
from app.models.content_report import ContentReport
from app.models.event import STATUS_GEOLOCATED, Event
from app.models.site import Site
from app.models.source import EventSource, Source
from app.models.user import User
from app.schemas.case import (
    DESCRIPTION_MAX_LENGTH,
    MAX_CREATE_EVENTS,
    CaseDetail,
    CaseMembershipRead,
    EventFilterSchema,
    SearchMatch,
)
from app.schemas.source import SourceCreate
from app.services import search as search_service
from app.services.case_reads import (
    COVER_TILES as COVER_TILES,
)
from app.services.case_reads import (
    EMPTY_STATS,
    build_case_reads,
    chronological_key,
    cover_tiles_for,
    stats_for,
    visible_cases,
)
from app.services.case_reads import (
    cursor_values as cursor_values,
)
from app.services.case_reads import (
    has_showable_item as has_showable_item,
)
from app.services.event_filters import (
    EventFilters,
    collectable_events,
    credited_to,
    located_events,
    visible_events,
)
from app.services.events.errors import SourceNotFoundError
from app.services.events.queries import CARD_LOADS, SOURCE_RELATIONS
from app.services.events.sources import (
    build_source_read,
    create_standalone_source,
    delete_orphan_sources,
)
from app.services.evidence_intake import StoredObject, media_objects, sweep_unreferenced
from app.services.pagination import keyset_after, keyset_before
from app.services.permissions import ensure_owner
from app.services.row_locks import lock_row
from app.services.sanitize import html_text, sanitize_html
from app.services.sites.reads import visible_sites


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


# Rows the add-to-case popover lists, unpaged. Past the cap the older
# cases are absent from it silently.
MAX_POPOVER_CASES = 100

_CASE_READ_LOADS = (joinedload(Case.owner),)

_CASE_SOURCE_LOADS = (
    selectinload(Case.case_sources).joinedload(CaseSource.source).options(*SOURCE_RELATIONS)
)

_CASE_DETAIL_LOADS = (*_CASE_READ_LOADS, _CASE_SOURCE_LOADS)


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
    rows = db.query(Source).options(*SOURCE_RELATIONS).filter(Source.id.in_(source_ids)).all()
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
    return db.query(Source).options(*SOURCE_RELATIONS).filter(Source.id == source_id).one()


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
        query = query.filter(keyset_before((Case.created_at, Case.id), cursor))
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
            event_count=stats.get(case.id, EMPTY_STATS).event_count,
            in_case=case.id in member_ids,
        )
        for case in cases
    ]


class BulkAddOutcome(NamedTuple):
    added: int
    already_in_case: int
    not_collectable: int


def _to_event_filters(schema: EventFilterSchema) -> EventFilters:
    filters = EventFilters(**schema.model_dump())
    filters.validate()
    return filters


def collectable_matches(
    db: Session, *columns: Any, query: str, filters: EventFilters, user: User
) -> SAQuery:
    """``columns`` (``Event.id`` when none) of ``user``'s located collectable matches."""
    return search_service.matching_events(
        db,
        *columns,
        criteria=(*located_events(), credited_to([user.id]), collectable_events()),
        query=query,
        view="located",
        filters=filters,
    )


def count_matches(db: Session, *, match: SearchMatch, user: User) -> int:
    filters = _to_event_filters(match.filters)
    return collectable_matches(db, query=match.q, filters=filters, user=user).count()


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
    filters = _to_event_filters(match.filters)
    query = collectable_matches(
        db,
        Event,
        query=match.q,
        filters=filters,
        user=user,
    ).options(*CARD_LOADS)
    if after is not None:
        query = query.filter(keyset_before((Event.created_at, Event.id), after))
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
    """Put ``event_ids``, or the events ``match`` names, on ``case``. One transaction."""
    case = lock_owned_live_case(db, case=case, user=user)
    if match is not None:
        filters = _to_event_filters(match.filters)
        if len(exclude_event_ids) > MAX_CREATE_EVENTS:
            raise _too_many()
        resolved = collectable_matches(db, query=match.q, filters=filters, user=user)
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

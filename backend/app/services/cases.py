"""Personal cases: create, curate, and read (``docs/api.md#cases``).

What a case shows is one predicate, :func:`services.event_filters.collectable_events`.
An event joins only the cases of an analyst credited on it, and no SQL constraint spans
the tables, so :func:`ensure_collectable` enforces it.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, date, datetime, time
from typing import Any, NamedTuple

from sqlalchemy import ColumnElement, func, select, union
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, joinedload

from app.errors import CodedError
from app.models.case import Case, CaseEvent
from app.models.content_report import ContentReport
from app.models.event import Event
from app.models.media import Media
from app.models.source import EventSource, source_tags
from app.models.tag import Tag, event_tags
from app.models.user import User
from app.schemas.case import (
    DESCRIPTION_MAX_LENGTH,
    CaseCoverTile,
    CaseMembershipRead,
    CaseRead,
)
from app.schemas.tag import TagRead
from app.services.event_filters import collectable_events, credited_to
from app.services.events.errors import EventNotFoundError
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
    """The union of the tags of each case's collectable items and their sources, by name.
    A case with nothing tagged is absent."""
    if not case_ids:
        return {}
    item_tags = union(
        select(event_tags.c.event_id, event_tags.c.tag_id),
        select(EventSource.event_id, source_tags.c.tag_id).join(
            source_tags, source_tags.c.source_id == EventSource.source_id
        ),
    ).subquery()
    rows = (
        db.query(CaseEvent.case_id, Tag)
        .select_from(CaseEvent)
        .join(Event, Event.id == CaseEvent.event_id)
        .join(item_tags, item_tags.c.event_id == Event.id)
        .join(Tag, Tag.id == item_tags.c.tag_id)
        .filter(CaseEvent.case_id.in_(case_ids), collectable_events())
        .distinct()
        .order_by(CaseEvent.case_id, Tag.name)
        .all()
    )
    tags: dict[uuid.UUID, list[TagRead]] = {}
    for case_id, tag in rows:
        tags.setdefault(case_id, []).append(TagRead.model_validate(tag, from_attributes=True))
    return tags


def build_case_reads(db: Session, cases: Sequence[Case]) -> list[CaseRead]:
    case_ids = [case.id for case in cases]
    stats = stats_for(db, case_ids)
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
                first_date=row_stats.first_date,
                last_date=row_stats.last_date,
                created_at=case.created_at,
                hidden_at=case.hidden_at,
            )
        )
    return reads


def build_case_read(db: Session, case: Case) -> CaseRead:
    return build_case_reads(db, [case])[0]


def resolve_case(db: Session, *, case_id: uuid.UUID, viewer: User | None) -> Case:
    """A case :func:`visible_cases` names, or any case for an admin."""
    query = db.query(Case).options(joinedload(Case.owner))
    query = query.filter(Case.id == case_id)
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


def _eligibility(
    db: Session, *, event_ids: Sequence[uuid.UUID], user: User
) -> dict[uuid.UUID, Any]:
    if not event_ids:
        return {}
    return {
        row.id: row
        for row in db.query(
            Event.id,
            credited_to([user.id]).label("credited"),
            collectable_events().label("collectable"),
        ).filter(Event.id.in_(event_ids))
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


def create_case(
    db: Session,
    *,
    owner: User,
    title: str,
    description: str,
    event_ids: Sequence[uuid.UUID] = (),
) -> Case:
    """``event_ids`` join in the same transaction, so one refusal takes the whole create with it.
    The caller de-duplicates and caps them (``schemas/case.CaseCreate``)."""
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
    db.commit()
    return case


def update_case_details(
    db: Session, *, case: Case, user: User, title: str, description: str
) -> Case:
    """Ownership is settled first: a stranger gets a 403 whatever the body."""
    ensure_owned_live(case, user)
    checked = _checked_description(description)
    case.title = title
    case.description = checked.html
    case.description_text = checked.text
    db.commit()
    return case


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
    ensure_owned_live(case, user)
    # Locked like ``services/reports.resolve_report`` locks it, and both decide on the open
    # reports after the lock, so whichever runs second sees the other's write: a delete racing
    # the last verdict either erases at once or is erased by the verdict.
    locked = lock_row(db, Case, Case.id == case.id).first()
    if locked is None:
        return
    if _has_open_report(db, case.id):
        if case.deleted_at is None:
            case.deleted_at = datetime.now(UTC)
    else:
        db.delete(case)
    db.commit()


def erase_if_released(db: Session, *, case: Case) -> bool:
    """Erase a case its owner deleted once no open report names it, and return whether it
    did. The caller holds the row lock and commits."""
    if case.deleted_at is None or _has_open_report(db, case.id):
        return False
    db.delete(case)
    return True


def add_event(db: Session, *, case: Case, event_id: uuid.UUID, user: User) -> None:
    """Idempotent. A foreign-key violation means the case or event vanished, and answering
    204 would claim a shelving that did not happen, so it raises (500).
    """
    ensure_owned_live(case, user)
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
    ensure_owned_live(case, user)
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
    ``include_empty`` is the owner's view. A withheld case is hidden from its owner as
    well."""
    query = db.query(Case).options(joinedload(Case.owner))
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

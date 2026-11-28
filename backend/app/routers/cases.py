"""The ``/cases`` endpoints: one analyst's curated sets of their own events and sources.

Rules live in ``services/cases``; this module resolves the row and hands
the verb its arguments.
"""

import uuid

from fastapi import APIRouter, Query, Request, Response, status

from app.dependencies import DB, CurrentUser, Cursor, OptionalUser
from app.ratelimit import authenticated_read_quota, limiter
from app.routers.events._common import build_event_list
from app.schemas.case import (
    CaseBulkAdd,
    CaseBulkAddResult,
    CaseBulkAddSkipped,
    CaseCreate,
    CaseDetail,
    CaseSourceAdd,
    CaseUpdate,
    CollectableCount,
    SearchMatch,
)
from app.schemas.event import EventList
from app.schemas.source import SourceRead
from app.services import cases as cases_service
from app.services import cases_bulk
from app.services.events.sources import build_source_read
from app.services.pagination import (
    MAX_PAGE_SIZE,
    decode_chronological_cursor,
    decode_cursor,
    encode_chronological_cursor,
    encode_cursor,
    page_size,
    paged,
)

router = APIRouter()


@router.post("", response_model=CaseDetail, status_code=status.HTTP_201_CREATED)
@limiter.limit("30/minute")
def create_case(
    request: Request, body: CaseCreate, db: DB, current_user: CurrentUser
) -> CaseDetail:
    """Open a case under a title, description, optional OSA metadata, and opening events."""
    case = cases_service.create_case(
        db,
        owner=current_user,
        title=body.title,
        description=body.description,
        event_ids=body.event_ids,
        topics=body.topics,
        tag_ids=body.tag_ids,
        conflict_ids=body.conflict_ids,
        source_ids=body.source_ids,
        license=body.license,
        origin=body.origin,
        withdrawn=body.withdrawn,
        osa_id=body.osa_id,
    )
    return cases_service.build_case_detail(db, case)


# Ahead of the ``/{case_id}`` reads (see ``routers/events/item.py``).
@router.post("/collectable-count", response_model=CollectableCount)
@limiter.limit("60/minute")
def count_collectable_matches(
    request: Request, body: SearchMatch, db: DB, current_user: CurrentUser
) -> CollectableCount:
    """Count your events a search lists in its Geolocations group that a case can hold."""
    return CollectableCount(total=cases_bulk.count_matches(db, match=body, user=current_user))


@router.post("/collectable-events", response_model=list[EventList])
@authenticated_read_quota
@limiter.limit("60/minute")
def list_collectable_matches(
    request: Request,
    response: Response,
    body: SearchMatch,
    db: DB,
    current_user: CurrentUser,
    limit: int = Query(20, ge=1),
    cursor: Cursor = None,
) -> list[EventList]:
    """Page through the events ``POST /cases/collectable-count`` counts, newest first."""
    size = page_size(limit)
    window = cases_bulk.list_matches(
        db,
        match=body,
        user=current_user,
        limit=size,
        after=decode_cursor(cursor),
    )
    rows = paged(request, response, window, size, lambda r: encode_cursor(r.created_at, r.id))
    return [build_event_list(event) for event in rows]


@router.get("/{case_id}", response_model=CaseDetail)
@authenticated_read_quota
@limiter.limit("120/minute")
def get_case(
    request: Request, case_id: uuid.UUID, db: DB, current_user: OptionalUser
) -> CaseDetail:
    """One case's header, OSA metadata, and collected sources."""
    case = cases_service.resolve_case(db, case_id=case_id, viewer=current_user)
    return cases_service.build_case_detail(db, case)


@router.patch("/{case_id}", response_model=CaseDetail)
@limiter.limit("30/minute")
def update_case(
    request: Request,
    case_id: uuid.UUID,
    body: CaseUpdate,
    db: DB,
    current_user: CurrentUser,
) -> CaseDetail:
    """Write your case's title, description, and optional OSA metadata (owner only, else 403)."""
    case = cases_service.resolve_case(db, case_id=case_id, viewer=current_user)
    updated = cases_service.update_case_details(
        db,
        case=case,
        user=current_user,
        title=body.title,
        description=body.description,
        fields_set=set(body.model_fields_set),
        topics=body.topics,
        tag_ids=body.tag_ids,
        conflict_ids=body.conflict_ids,
        source_ids=body.source_ids,
        license=body.license,
        origin=body.origin,
        withdrawn=body.withdrawn,
        osa_id=body.osa_id,
    )
    return cases_service.build_case_detail(db, updated)


@router.delete("/{case_id}", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit("30/minute")
def delete_case(request: Request, case_id: uuid.UUID, db: DB, current_user: CurrentUser) -> None:
    """Drop your case (owner only)."""
    case = cases_service.resolve_case(db, case_id=case_id, viewer=current_user)
    cases_service.delete_case(db, case=case, user=current_user)


@router.post("/{case_id}/sources", response_model=SourceRead, status_code=status.HTTP_201_CREATED)
@limiter.limit("30/minute")
def add_source_to_case(
    request: Request,
    case_id: uuid.UUID,
    body: CaseSourceAdd,
    db: DB,
    current_user: CurrentUser,
) -> SourceRead:
    """Attach an existing source or create a new collected source on your case."""
    case = cases_service.resolve_case(db, case_id=case_id, viewer=current_user)
    source = cases_service.add_source(
        db,
        case=case,
        user=current_user,
        source_id=body.source_id,
        source_spec=body.source,
        position=body.position,
    )
    return build_source_read(source, role=None)


@router.delete("/{case_id}/sources/{source_id}", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit("60/minute")
def remove_source_from_case(
    request: Request,
    case_id: uuid.UUID,
    source_id: uuid.UUID,
    db: DB,
    current_user: CurrentUser,
) -> None:
    """Detach one collected source from your case (owner only)."""
    case = cases_service.resolve_case(db, case_id=case_id, viewer=current_user)
    cases_service.remove_source(db, case=case, source_id=source_id, user=current_user)


@router.get("/{case_id}/events", response_model=list[EventList])
@authenticated_read_quota
@limiter.limit("120/minute")
def list_case_events(
    request: Request,
    response: Response,
    case_id: uuid.UUID,
    db: DB,
    current_user: OptionalUser,
    limit: int = Query(MAX_PAGE_SIZE, ge=1),
    cursor: Cursor = None,
):
    """The case's items in the order the events happened."""
    case = cases_service.resolve_case(db, case_id=case_id, viewer=current_user)
    size = page_size(limit)
    window = cases_service.list_items(
        db,
        case_id=case.id,
        limit=size,
        cursor=decode_chronological_cursor(cursor),
    )
    rows = paged(
        request,
        response,
        window,
        size,
        lambda r: encode_chronological_cursor(*cases_service.cursor_values(r)),
    )
    return [build_event_list(event) for event in rows]


@router.post("/{case_id}/events", response_model=CaseBulkAddResult)
@limiter.limit("10/minute")
def add_events_to_case(
    request: Request,
    case_id: uuid.UUID,
    body: CaseBulkAdd,
    db: DB,
    current_user: CurrentUser,
) -> CaseBulkAddResult:
    """Put many of your events on one of your cases, by id or by search, in one write."""
    case = cases_service.resolve_case(db, case_id=case_id, viewer=current_user)
    outcome = cases_bulk.add_events(
        db,
        case=case,
        user=current_user,
        event_ids=body.event_ids,
        match=body.match,
        exclude_event_ids=body.exclude_event_ids,
    )
    return CaseBulkAddResult(
        added=outcome.added,
        skipped=CaseBulkAddSkipped(
            already_in_case=outcome.already_in_case,
            not_collectable=outcome.not_collectable,
        ),
    )


@router.put("/{case_id}/events/{event_id}", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit("60/minute")
def add_event_to_case(
    request: Request,
    case_id: uuid.UUID,
    event_id: uuid.UUID,
    db: DB,
    current_user: CurrentUser,
) -> None:
    """Put one of your events on one of your cases."""
    case = cases_service.resolve_case(db, case_id=case_id, viewer=current_user)
    cases_service.add_event(db, case=case, event_id=event_id, user=current_user)


@router.delete("/{case_id}/events/{event_id}", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit("60/minute")
def remove_event_from_case(
    request: Request,
    case_id: uuid.UUID,
    event_id: uuid.UUID,
    db: DB,
    current_user: CurrentUser,
) -> None:
    """Take one event off your case (owner only)."""
    case = cases_service.resolve_case(db, case_id=case_id, viewer=current_user)
    cases_service.remove_event(db, case=case, event_id=event_id, user=current_user)

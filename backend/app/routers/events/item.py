"""Single-event routes by id."""

import uuid

from fastapi import (
    APIRouter,
    HTTPException,
    Query,
    Request,
    Response,
)
from sqlalchemy.orm import Session

from app.dependencies import DB, CurrentUser, Cursor, OptionalUser
from app.models.event import Event, EventVersion
from app.ratelimit import authenticated_read_quota, limiter
from app.routers.events._common import (
    DETAIL_LOADS,
    build_event_read,
    build_version_read,
    event_form_from,
    readable_events,
    resolve_live_event,
    resolve_readable_event,
)
from app.schemas.collection import CollectionMembershipRead
from app.schemas.event import (
    EventCloseRequest,
    EventRead,
    EventRequestWrite,
    EventVersionCreate,
    EventVersionList,
    EventVersionRead,
)
from app.services import collections as collections_service
from app.services import events as events_service
from app.services import versions as versions_service
from app.services.geolocator_credit import has_pending_invite
from app.services.pagination import (
    decode_ordinal_cursor,
    encode_ordinal_cursor,
    page_size,
    paged,
)

router = APIRouter()


def _serialize_event(db: Session, geo: Event) -> EventRead:
    read = build_event_read(geo)
    read.version_zero = versions_service.version_zero(db, geo)
    return read


@router.get("/{event_id}", response_model=EventRead)
@authenticated_read_quota
@limiter.limit("120/minute")
def get_event(request: Request, event_id: uuid.UUID, db: DB, current_user: OptionalUser):
    """The detail read.

    A withheld event (``hidden_at``) answers 404 for everyone but an admin,
    who must read what was taken down to judge the report.
    """
    geo = (
        db.query(Event)
        .options(*DETAIL_LOADS)
        .filter(Event.id == event_id, *readable_events(current_user))
        .first()
    )
    if geo is None:
        raise HTTPException(status_code=404, detail="Event not found")
    read = _serialize_event(db, geo)
    if current_user is not None:
        read.viewer_invite_pending = has_pending_invite(
            db, event_id=geo.id, user_id=current_user.id
        )
    return read


@router.put("/{event_id}/request", response_model=EventRead)
@limiter.limit("30/minute")
def update_event_request(
    request: Request,
    event_id: uuid.UUID,
    body: EventRequestWrite,
    current_user: CurrentUser,
    db: DB,
):
    """Correct an open request, overwriting it in place (owner-only)."""
    # The service re-checks ownership and status under the row lock (race-free).
    geo = resolve_live_event(db, event_id)
    edited = events_service.update_request(
        db,
        geo=geo,
        current_user=current_user,
        form=event_form_from(body),
        lat=body.lat,
        lng=body.lng,
    )
    return _serialize_event(db, edited)


@router.post("/{event_id}/versions", response_model=EventRead)
@limiter.limit("30/minute")
def save_event_version(
    request: Request,
    event_id: uuid.UUID,
    body: EventVersionCreate,
    current_user: CurrentUser,
    db: DB,
):
    """Publish a request or a detection, or correct a published event, filing a version."""
    # The service re-checks ownership and status under the row lock (race-free).
    geo = resolve_live_event(db, event_id)
    edited = events_service.save_version(
        db,
        geo=geo,
        current_user=current_user,
        form=event_form_from(body),
        lat=body.lat,
        lng=body.lng,
        note=body.note,
        expected_version=body.version_no,
        geolocator_invites=[invite.username for invite in body.geolocator_invites],
    )
    return _serialize_event(db, edited)


@router.get("/{event_id}/versions", response_model=EventVersionList)
@authenticated_read_quota
@limiter.limit("120/minute")
def list_event_versions(
    request: Request,
    response: Response,
    event_id: uuid.UUID,
    db: DB,
    current_user: OptionalUser,
    limit: int = Query(versions_service.HISTORY_PAGE_SIZE, ge=1),
    cursor: Cursor = None,
):
    """The event's superseded versions, newest first."""
    geo = resolve_readable_event(db, event_id, current_user)

    size = page_size(limit)
    window = versions_service.list_versions(
        db,
        EventVersion,
        geo.id,
        limit=size,
        cursor=decode_ordinal_cursor(cursor),
    )
    rows = paged(request, response, window, size, lambda r: encode_ordinal_cursor(r.version_no))
    return EventVersionList(
        items=[build_version_read(row) for row in rows],
        total=versions_service.count_versions(db, EventVersion, geo.id),
    )


@router.get("/{event_id}/versions/{version_no}", response_model=EventVersionRead)
@authenticated_read_quota
@limiter.limit("120/minute")
def get_event_version(
    request: Request, event_id: uuid.UUID, version_no: int, db: DB, current_user: OptionalUser
):
    """One superseded version of an event, by its number."""
    geo = resolve_readable_event(db, event_id, current_user)
    row = versions_service.get_version(db, EventVersion, geo.id, version_no)
    if row is None:
        raise HTTPException(status_code=404, detail="Version not found")
    return build_version_read(row)


@router.get("/{event_id}/collections", response_model=list[CollectionMembershipRead])
@limiter.limit("120/minute")
def list_event_collections(
    request: Request, event_id: uuid.UUID, current_user: CurrentUser, db: DB
):
    """Your collections, each saying whether this event is already on it."""
    geo = resolve_live_event(db, event_id)
    collections_service.ensure_credited(db, event_id=geo.id, user=current_user)
    return collections_service.list_memberships(db, owner=current_user, event_id=geo.id)


@router.post("/{event_id}/close", response_model=EventRead)
@limiter.limit("60/minute")
def close_event(
    request: Request,
    event_id: uuid.UUID,
    body: EventCloseRequest,
    current_user: CurrentUser,
    db: DB,
):
    """Close an event: withdraw, reject or retract it (owner-only)."""
    geo = resolve_live_event(db, event_id)
    closed = events_service.close(
        db, geo=geo, current_user=current_user, close_reason=body.close_reason
    )
    return _serialize_event(db, closed)

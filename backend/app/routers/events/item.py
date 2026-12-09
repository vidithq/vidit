"""Single-event routes by id."""

import uuid

from fastapi import APIRouter, Query, Request, Response

from app.dependencies import DB, CurrentUser, Cursor, OptionalUser
from app.errors import VersionNotFoundError
from app.models.event import EventVersion
from app.ratelimit import authenticated_read_quota, limiter
from app.routers._pagination import paged
from app.schemas.case import CaseMembershipRead
from app.schemas.event import (
    EventClosePreviewRead,
    EventCloseRequest,
    EventRead,
    EventVersionCreate,
    EventVersionList,
    EventVersionRead,
)
from app.services import cases as cases_service
from app.services import events as events_service
from app.services import versions as versions_service
from app.services.pagination import decode_ordinal_cursor, encode_ordinal_cursor, page_size

router = APIRouter()


@router.get("/{event_id}", response_model=EventRead)
@authenticated_read_quota
@limiter.limit("120/minute")
def get_event(request: Request, event_id: uuid.UUID, db: DB, current_user: OptionalUser):
    """The detail read."""
    return events_service.get_event_detail(db, event_id=event_id, current_user=current_user)


@router.post("/{event_id}/versions", response_model=EventRead)
@limiter.limit("30/minute")
def save_event_version(
    request: Request,
    event_id: uuid.UUID,
    body: EventVersionCreate,
    current_user: CurrentUser,
    db: DB,
):
    """Publish a detection or correct a published event, filing a version."""
    edited = events_service.publish_version(
        db,
        event_id=event_id,
        current_user=current_user,
        form=body,
        lat=body.lat,
        lng=body.lng,
        note=body.note,
        expected_version=body.version_no,
        geolocator_invites=[invite.username for invite in body.geolocator_invites],
    )
    return events_service.serialize_event(db, edited, viewer=current_user)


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
    geo = events_service.resolve_readable_event(db, event_id, current_user)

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
        items=events_service.build_version_reads(db, rows, viewer=current_user),
        total=versions_service.count_versions(db, EventVersion, geo.id),
    )


@router.get("/{event_id}/versions/{version_no}", response_model=EventVersionRead)
@authenticated_read_quota
@limiter.limit("120/minute")
def get_event_version(
    request: Request, event_id: uuid.UUID, version_no: int, db: DB, current_user: OptionalUser
):
    """One superseded version of an event, by its number."""
    geo = events_service.resolve_readable_event(db, event_id, current_user)
    row = versions_service.get_version(db, EventVersion, geo.id, version_no)
    if row is None:
        raise VersionNotFoundError("Version not found")
    [read] = events_service.build_version_reads(db, [row], viewer=current_user)
    return read


@router.get("/{event_id}/cases", response_model=list[CaseMembershipRead])
@limiter.limit("120/minute")
def list_event_cases(request: Request, event_id: uuid.UUID, current_user: CurrentUser, db: DB):
    """Your cases, each saying whether this event is already on it."""
    geo = events_service.resolve_live_event(db, event_id)
    cases_service.ensure_credited(db, event_id=geo.id, user=current_user)
    return cases_service.list_memberships(db, owner=current_user, event_id=geo.id)


@router.get("/{event_id}/close-preview", response_model=EventClosePreviewRead)
@limiter.limit("120/minute")
def get_close_preview(
    request: Request,
    event_id: uuid.UUID,
    current_user: CurrentUser,
    db: DB,
):
    """Preview which sources closing this event can delete or must keep (owner-only)."""
    return events_service.close_preview(db, event_id=event_id, current_user=current_user)


@router.post("/{event_id}/close", response_model=EventRead)
@limiter.limit("60/minute")
def close_event(
    request: Request,
    event_id: uuid.UUID,
    body: EventCloseRequest,
    current_user: CurrentUser,
    db: DB,
):
    """Close an event: reject a detection or retract a geolocation (owner-only)."""
    closed = events_service.close(
        db,
        event_id=event_id,
        current_user=current_user,
        close_reason=body.close_reason,
        delete_unused_sources=body.delete_unused_sources,
    )
    return events_service.serialize_event(db, closed, viewer=current_user)

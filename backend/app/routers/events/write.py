"""Event creation routes."""

from fastapi import APIRouter, Request, status

from app.dependencies import DB, CurrentUser
from app.ratelimit import limiter
from app.schemas.event import EventCreate, EventRead, EventRequestWrite
from app.schemas.source import CoordsRead
from app.services import events as events_service

router = APIRouter()


@router.post("", response_model=EventRead, status_code=status.HTTP_201_CREATED)
@limiter.limit("30/minute")
def create_event(
    request: Request,
    body: EventCreate,
    current_user: CurrentUser,
    db: DB,
):
    """Direct geolocate: create an event born ``geolocated``."""
    geo = events_service.create_with_evidence(
        db,
        current_user=current_user,
        form=body,
        lat=body.lat,
        lng=body.lng,
        geolocator_invites=[invite.username for invite in body.geolocator_invites],
    )
    read = events_service.serialize_event(db, geo, viewer=current_user)
    read.coords = CoordsRead(lat=body.lat, lng=body.lng)
    return read


@router.post("/requests", response_model=EventRead, status_code=status.HTTP_201_CREATED)
@limiter.limit("30/minute")
def create_event_request(
    request: Request,
    body: EventRequestWrite,
    current_user: CurrentUser,
    db: DB,
):
    """Open a request (a ``requested`` event)."""
    geo = events_service.submit_request(
        db,
        current_user=current_user,
        form=body,
        lat=body.lat,
        lng=body.lng,
    )
    return events_service.serialize_event(db, geo, viewer=current_user)

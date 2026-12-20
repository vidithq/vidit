"""Event collection endpoints: map points, card lists, drafts, duplicate probe, and create."""

import gzip

from fastapi import APIRouter, Query, Request, status
from fastapi.responses import Response

from app.core.constants import MAX_PAGE_SIZE
from app.dependencies import DB, CurrentUser, Cursor
from app.models.event import LAT_MAX, LAT_MIN, LNG_MAX, LNG_MIN
from app.ratelimit import authenticated_read_quota, limiter
from app.routers._filters import Filters, FiltersWithStatus
from app.routers._pagination import next_link
from app.schemas.event import (
    EventCreate,
    EventList,
    EventListSort,
    EventRead,
    MapPointItem,
    PaginatedEventDetails,
    PointColumnsRead,
    PointIdsRead,
    PossibleDuplicateRead,
)
from app.services import events as events_service
from app.services.events import DraftReadiness
from app.services.events import queries as events_queries
from app.services.pagination import page_size

router = APIRouter()


@router.get("/points", responses={200: {"model": list[MapPointItem]}})
@authenticated_read_quota
@limiter.limit("60/minute")
def list_points(
    request: Request,
    filters: Filters,
    db: DB,
    bbox: str = Query(..., description="south,west,north,east, four floats"),
):
    """Return the map's events inside ``bbox`` as a compact array:
    ``[[id, lat, lng, occurred_date, added_date, is_draft], ...]``."""
    content, cache_status = events_queries.get_points(db, bbox=bbox, filters=filters)
    return Response(
        content=content,
        media_type="application/json",
        headers={"Cache-Control": "public, max-age=30", "X-Cache": cache_status},
    )


def _snapshot_response(request: Request, version: str, body: bytes, cache_status: str) -> Response:
    """Serve one gzip-compressed body of a point snapshot: 304 to a reader that holds this
    ``version``, the stored bytes to one that accepts gzip."""
    etag = f'"{version}"'
    headers = {
        # Revalidated on every read, so the columns and the ids a browser holds never drift apart.
        "Cache-Control": "public, no-cache",
        "ETag": etag,
        "Vary": "Accept-Encoding",
        "X-Cache": cache_status,
    }
    if etag in request.headers.get("if-none-match", ""):
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    if "gzip" in request.headers.get("accept-encoding", ""):
        headers["Content-Encoding"] = "gzip"
    else:
        body = gzip.decompress(body)
    return Response(content=body, media_type="application/json", headers=headers)


@router.get("/points/columns", responses={200: {"model": PointColumnsRead}})
@authenticated_read_quota
@limiter.limit("60/minute")
def list_point_columns(request: Request, filters: Filters, db: DB):
    """Return every map point as parallel arrays, without the ids."""
    snapshot, cache_status = events_queries.get_point_snapshot(db, filters=filters)
    return _snapshot_response(request, snapshot.version, snapshot.columns, cache_status)


@router.get("/points/ids", responses={200: {"model": PointIdsRead}})
@authenticated_read_quota
@limiter.limit("60/minute")
def list_point_ids(request: Request, filters: Filters, db: DB):
    """Return the event id of each index of ``/events/points/columns``."""
    snapshot, cache_status = events_queries.get_point_snapshot(db, filters=filters)
    return _snapshot_response(request, snapshot.version, snapshot.ids, cache_status)


@router.get("", response_model=list[EventList])
@authenticated_read_quota
@limiter.limit("120/minute")
def list_events(
    request: Request,
    response: Response,
    filters: FiltersWithStatus,
    db: DB,
    bbox: str | None = None,
    sort: EventListSort = Query("newest"),
    limit: int = Query(MAX_PAGE_SIZE, ge=1),
    cursor: Cursor = None,
):
    """Event cards, newest or oldest added first, or newest event date first."""
    size = page_size(limit)
    items, next_cursor = events_queries.list_events(
        db,
        filters=filters,
        bbox=bbox,
        sort=sort,
        size=size,
        cursor=cursor,
    )
    if next_cursor is not None:
        response.headers["Link"] = next_link(request, next_cursor)
    return items


@router.get("/drafts", response_model=PaginatedEventDetails)
@authenticated_read_quota
@limiter.limit("120/minute")
def list_drafts(
    request: Request,
    current_user: CurrentUser,
    db: DB,
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1),
    readiness: DraftReadiness = Query("all"),
):
    """The caller's ``draft`` events awaiting a publish, newest first."""
    return events_queries.list_drafts(
        db,
        owner_id=current_user.id,
        page=page,
        per_page=page_size(per_page),
        readiness=readiness,
    )


@router.get("/possible-duplicates", response_model=list[PossibleDuplicateRead])
@authenticated_read_quota
@limiter.limit("60/minute")
def list_possible_duplicates(
    request: Request,
    current_user: CurrentUser,
    db: DB,
    lat: float = Query(..., ge=LAT_MIN, le=LAT_MAX),
    lng: float = Query(..., ge=LNG_MIN, le=LNG_MAX),
    source_url: str | None = Query(None, max_length=2048),
    occurred_date: str | None = Query(None, max_length=32),
):
    """Soft-warning probe returning events that might duplicate the one being submitted."""
    return events_queries.list_possible_duplicates(
        db,
        lat=lat,
        lng=lng,
        source_url=source_url,
        occurred_date=occurred_date,
    )


@router.post("", response_model=EventRead, status_code=status.HTTP_201_CREATED)
@limiter.limit("30/minute")
def create_event(
    request: Request,
    body: EventCreate,
    current_user: CurrentUser,
    db: DB,
):
    """Direct geolocate: create an event born ``geolocated``."""
    geo = events_service.create_with_evidence(db, current_user=current_user, form=body)
    return events_service.serialize_event(db, geo, viewer=current_user)

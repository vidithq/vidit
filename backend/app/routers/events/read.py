"""Read-only event collection endpoints: map points, card lists, and detection queue."""

from fastapi import APIRouter, Query, Request
from fastapi.responses import Response

from app.core.constants import MAX_PAGE_SIZE
from app.dependencies import DB, CurrentUser, Cursor
from app.ratelimit import authenticated_read_quota, limiter
from app.routers._filters import Filters, FiltersWithStatus
from app.routers._pagination import next_link
from app.schemas.event import EventList, EventListSort, MapPointItem, PaginatedEventDetails
from app.services.event_filters import EventView
from app.services.events import DetectionReadiness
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
    ``[[id, lat, lng, occurred_date, added_date, detected], ...]``."""
    content, cache_status = events_queries.get_points(db, bbox=bbox, filters=filters)
    return Response(
        content=content,
        media_type="application/json",
        headers={"Cache-Control": "public, max-age=30", "X-Cache": cache_status},
    )


@router.get("", response_model=list[EventList])
@authenticated_read_quota
@limiter.limit("120/minute")
def list_events(
    request: Request,
    response: Response,
    filters: FiltersWithStatus,
    db: DB,
    view: EventView = Query("located"),
    bbox: str | None = None,
    sort: EventListSort = Query("newest"),
    limit: int = Query(MAX_PAGE_SIZE, ge=1),
    cursor: Cursor = None,
):
    """Cards for one lifecycle view, newest or oldest added first, or newest event date first."""
    size = page_size(limit)
    items, next_cursor = events_queries.list_events(
        db,
        filters=filters,
        view=view,
        bbox=bbox,
        sort=sort,
        size=size,
        cursor=cursor,
    )
    if next_cursor is not None:
        response.headers["Link"] = next_link(request, next_cursor)
    return items


@router.get("/detections", response_model=PaginatedEventDetails)
@authenticated_read_quota
@limiter.limit("120/minute")
def list_detections(
    request: Request,
    current_user: CurrentUser,
    db: DB,
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1),
    readiness: DetectionReadiness = Query("all"),
):
    """The caller's ``detected`` events awaiting a publish, newest first."""
    return events_queries.list_detections(
        db,
        owner_id=current_user.id,
        page=page,
        per_page=page_size(per_page),
        readiness=readiness,
    )

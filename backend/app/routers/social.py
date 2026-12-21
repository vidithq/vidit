from fastapi import APIRouter, Query, Request, Response

from app.dependencies import DB, CurrentUser, Cursor
from app.ratelimit import authenticated_read_quota, limiter
from app.routers._filters import FiltersWithStatus
from app.routers._pagination import paged
from app.schemas.assist import FeedAssistRead
from app.schemas.event import DateHistogram, FeedItemRead
from app.services import social
from app.services.pagination import decode_cursor, encode_cursor, page_size
from app.services.social import FeedScope, FeedType

router = APIRouter()


@router.get("/feed", response_model=list[FeedItemRead | FeedAssistRead])
@authenticated_read_quota
@limiter.limit("120/minute")
def get_feed(
    request: Request,
    response: Response,
    filters: FiltersWithStatus,
    db: DB,
    current_user: CurrentUser,
    scope: FeedScope = Query("all"),
    types: list[FeedType] | None = Query(None, alias="type"),
    limit: int = Query(10, ge=1),
    cursor: Cursor = None,
) -> list[FeedItemRead | FeedAssistRead]:
    """Geolocations, drafts and assist runs, newest first."""
    size = page_size(limit)
    window = social.get_feed(
        db,
        viewer=current_user,
        types=types,
        scope=scope,
        size=size,
        cursor=decode_cursor(cursor),
        filters=filters,
    )
    return paged(request, response, window, size, lambda item: encode_cursor(item.feed_at, item.id))


@router.get("/feed/dates", response_model=DateHistogram)
@authenticated_read_quota
@limiter.limit("120/minute")
def get_feed_dates(
    request: Request,
    filters: FiltersWithStatus,
    db: DB,
    current_user: CurrentUser,
    scope: FeedScope = Query("all"),
    types: list[FeedType] | None = Query(None, alias="type"),
) -> DateHistogram:
    """The rows ``GET /feed`` walks for the request, counted per day on each date axis."""
    return DateHistogram.model_validate(
        social.get_feed_dates(db, viewer=current_user, scope=scope, filters=filters, types=types)
    )

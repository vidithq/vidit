"""``GET /possible-duplicates``: the submit-form duplicate probe."""

from fastapi import APIRouter, Query, Request

from app.dependencies import DB, CurrentUser
from app.models.event import LAT_MAX, LAT_MIN, LNG_MAX, LNG_MIN
from app.ratelimit import authenticated_read_quota, limiter
from app.schemas.event import PossibleDuplicateRead
from app.services.events import queries as events_queries

router = APIRouter()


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

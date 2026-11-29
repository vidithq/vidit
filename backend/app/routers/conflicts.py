from fastapi import APIRouter, Query, Request

from app.dependencies import DB, CurrentUser
from app.ratelimit import authenticated_read_quota, limiter
from app.schemas.conflict import ConflictRead
from app.services.conflicts import (
    SUGGESTED_CONFLICTS_DEFAULT_LIMIT,
    SUGGESTED_CONFLICTS_MAX_LIMIT,
    suggested_conflicts,
)
from app.services.conflicts import (
    list_conflicts as list_conflicts_service,
)

router = APIRouter()


@router.get("", response_model=list[ConflictRead])
@authenticated_read_quota
@limiter.limit("60/minute")
def list_conflicts(request: Request, db: DB, used: bool = False):
    """Return the conflicts referential, ongoing first then by name."""
    return list_conflicts_service(db, used=used)


@router.get("/suggested", response_model=list[ConflictRead])
@limiter.limit("60/minute")
def list_suggested_conflicts(
    request: Request,
    current_user: CurrentUser,
    db: DB,
    limit: int = Query(SUGGESTED_CONFLICTS_DEFAULT_LIMIT, ge=1, le=SUGGESTED_CONFLICTS_MAX_LIMIT),
):
    """Return the conflicts a form offers in one click: your most used, then the platform's."""
    return suggested_conflicts(db, current_user.id, limit=limit)

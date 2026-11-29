from fastapi import APIRouter, Request, Response, status

from app.dependencies import DB, CurrentUser
from app.ratelimit import authenticated_read_quota, limiter
from app.schemas.tag import TagCreate, TagRead
from app.services.tags import get_or_create_tag, live_tags, suggested_tags

router = APIRouter()


@router.get("", response_model=list[TagRead])
@authenticated_read_quota
@limiter.limit("60/minute")
def list_tags(request: Request, db: DB):
    """Return tags referenced by at least one live event or one of its sources."""
    return live_tags(db)


@router.get("/suggested", response_model=list[TagRead])
@limiter.limit("60/minute")
def list_suggested_tags(request: Request, current_user: CurrentUser, db: DB):
    """Return the tags a form offers in one click: your most used tags, then the platform's."""
    return suggested_tags(db, current_user.id)


@router.post("", response_model=TagRead, status_code=status.HTTP_201_CREATED)
@limiter.limit("30/minute")
def create_tag(request: Request, body: TagCreate, current_user: CurrentUser, db: DB):
    """Create a free tag, or return the existing one (200)."""
    tag, created = get_or_create_tag(db, name=body.name)
    if not created:
        return Response(
            content=TagRead.model_validate(tag, from_attributes=True).model_dump_json(),
            media_type="application/json",
            status_code=200,
        )
    return tag

import uuid
from typing import Literal

from fastapi import APIRouter, Query, Request, Response, status

from app.dependencies import DB, CurrentUser, OptionalUser
from app.models.source import CaptureDevice
from app.ratelimit import authenticated_read_quota, limiter
from app.schemas import USERNAME_PATTERN
from app.schemas.source import (
    ImageryProviderRead,
    SourceCheck,
    SourceCheckRead,
    SourceLinkCheckRead,
)
from app.schemas.standalone_source import (
    SourceProbeRead,
    SourceProbeRequest,
    StandaloneSourceCreate,
    StandaloneSourceDetail,
    StandaloneSourceListResponse,
    StandaloneSourceUpdate,
)
from app.services import sources as sources_service
from app.services.events.sources import warning_reads
from app.services.imagery import LinkCheck, provider_of

router = APIRouter()


@router.post("/check", response_model=SourceCheckRead)
@limiter.limit("120/minute")
def check_source(request: Request, body: SourceCheck, current_user: CurrentUser) -> SourceCheckRead:
    """The imagery provider each link opens, and the warnings the source would carry."""
    providers = [provider_of(link.url) for link in body.links]
    return SourceCheckRead(
        links=[
            SourceLinkCheckRead(
                url=link.url,
                provider=ImageryProviderRead.model_validate(provider) if provider else None,
            )
            for link, provider in zip(body.links, providers, strict=True)
        ],
        warnings=warning_reads(
            body.capture_device,
            body.captured_at,
            [LinkCheck(link.url, archived=bool(link.snapshot_url)) for link in body.links],
        ),
    )


@router.post("/probe", response_model=SourceProbeRead)
@limiter.limit("120/minute")
def probe_sources(
    request: Request, body: SourceProbeRequest, db: DB, current_user: CurrentUser
) -> SourceProbeRead:
    """Non-blocking probe for the caller's own sources matching URLs or a staged upload hash."""
    return sources_service.probe_sources(db, body=body, user=current_user)


@router.get("", response_model=StandaloneSourceListResponse)
@authenticated_read_quota
@limiter.limit("120/minute")
def list_sources(
    request: Request,
    db: DB,
    current_user: OptionalUser,
    scope: Literal["mine", "public"] = Query("public"),
    q: str = Query("", max_length=200),
    capture_device: CaptureDevice | None = Query(None),
    author: str | None = Query(None, pattern=r"^$|" + USERNAME_PATTERN),
    is_draft: bool | None = Query(
        None,
        description="Filter by draft state (true: v0 drafts only, false: published v1+ sources only, omitted: all)",
    ),
    limit: int = Query(20, ge=1, le=50),
    offset: int = Query(0, ge=0),
) -> StandaloneSourceListResponse:
    """List publicly visible non-site sources or the signed-in caller's own sources."""
    return sources_service.list_sources(
        db,
        viewer=current_user,
        scope=scope,
        q=q,
        capture_device=capture_device,
        author=author or None,
        is_draft=is_draft,
        limit=limit,
        offset=offset,
    )


@router.post("", response_model=StandaloneSourceDetail, status_code=status.HTTP_201_CREATED)
@limiter.limit("30/minute")
def create_source(
    request: Request, body: StandaloneSourceCreate, db: DB, current_user: CurrentUser
) -> StandaloneSourceDetail:
    """Publish a new standalone source."""
    return sources_service.create_source(db, body=body, owner=current_user)


@router.get("/{source_id}", response_model=StandaloneSourceDetail)
@authenticated_read_quota
@limiter.limit("120/minute")
def get_source(
    request: Request, source_id: uuid.UUID, db: DB, current_user: OptionalUser
) -> StandaloneSourceDetail:
    """Read one non-site source with its citations and versions."""
    return sources_service.get_source_detail(db, source_id=source_id, viewer=current_user)


@router.post(
    "/{source_id}/duplicate",
    response_model=StandaloneSourceDetail,
    status_code=status.HTTP_201_CREATED,
)
@limiter.limit("30/minute")
def duplicate_source(
    request: Request, source_id: uuid.UUID, db: DB, current_user: CurrentUser
) -> StandaloneSourceDetail:
    """Duplicate another analyst's source to your sources, as the version you read."""
    return sources_service.duplicate_source(db, source_id=source_id, user=current_user)


@router.patch("/{source_id}", response_model=StandaloneSourceDetail)
@limiter.limit("30/minute")
def update_source(
    request: Request,
    source_id: uuid.UUID,
    body: StandaloneSourceUpdate,
    db: DB,
    current_user: CurrentUser,
) -> StandaloneSourceDetail:
    """Edit a non-site source you own."""
    return sources_service.update_source(db, source_id=source_id, body=body, user=current_user)


@router.delete("/{source_id}", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit("30/minute")
def delete_source(
    request: Request, source_id: uuid.UUID, db: DB, current_user: CurrentUser
) -> Response:
    """Delete a non-site source you own when no live event of yours cites it."""
    sources_service.delete_source(db, source_id=source_id, user=current_user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)

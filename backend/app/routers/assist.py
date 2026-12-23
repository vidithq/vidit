"""Optional external geolocation assist routes."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Query, Request, Response, status

from app.dependencies import DB, CurrentUser, OptionalUser
from app.ratelimit import authenticated_read_quota, limiter
from app.schemas import USERNAME_PATTERN
from app.schemas.assist import (
    AssistConfigRead,
    AssistDraftCreateRead,
    AssistRunCreate,
    AssistRunListItem,
    AssistRunRead,
    AssistShotsRead,
    AssistShotsRequest,
)
from app.services import assist as assist_service

router = APIRouter()


@router.get("/config", response_model=AssistConfigRead)
@authenticated_read_quota
@limiter.limit("120/minute")
def get_assist_config(
    request: Request,
    db: DB,
    current_user: OptionalUser,
) -> AssistConfigRead:
    """Return whether geolocation assist is enabled, available modes, and caller quota."""
    return assist_service.get_config(db, current_user)


@router.post("/shots", response_model=AssistShotsRead)
@limiter.limit("30/minute")
def detect_assist_shots(
    request: Request,
    body: AssistShotsRequest,
    db: DB,
    current_user: CurrentUser,
) -> AssistShotsRead:
    """Detect shots in a video imported from an X, Telegram, TikTok or Facebook post link."""
    return assist_service.detect_shots(db, user=current_user, payload=body)


@router.post(
    "/runs",
    response_model=AssistRunRead,
    status_code=status.HTTP_201_CREATED,
    responses={
        status.HTTP_200_OK: {
            "model": AssistRunRead,
            "description": "Existing active or verified assist run reused.",
        }
    },
)
@limiter.limit("10/minute")
def create_assist_run(
    request: Request,
    response: Response,
    body: AssistRunCreate,
    db: DB,
    current_user: CurrentUser,
) -> AssistRunRead:
    """Submit a geolocation assist run on files imported from X, Telegram, TikTok or Facebook post links."""
    creation = assist_service.create_run_or_reuse(db, user=current_user, payload=body)
    if creation.reused:
        response.status_code = status.HTTP_200_OK
    return creation.run


@router.get("/runs", response_model=list[AssistRunListItem])
@authenticated_read_quota
@limiter.limit("120/minute")
def list_assist_runs(
    request: Request,
    db: DB,
    current_user: OptionalUser,
    author: str | None = Query(None, pattern=r"^$|" + USERNAME_PATTERN),
    limit: int = Query(20, ge=1, le=50),
    offset: int = Query(0, ge=0),
) -> list[AssistRunListItem]:
    """List geolocation assist runs, newest first, optionally filtered by author."""
    return assist_service.list_runs(
        db, viewer=current_user, username=author or None, limit=limit, offset=offset
    )


@router.get("/runs/{run_id}", response_model=AssistRunRead)
@authenticated_read_quota
@limiter.limit("120/minute")
def get_assist_run(
    request: Request,
    run_id: uuid.UUID,
    db: DB,
    current_user: OptionalUser,
) -> AssistRunRead:
    """Read one geolocation assist run, syncing active runs from the provider."""
    return assist_service.get_run(db, run_id=run_id, viewer=current_user)


@router.get("/runs/{run_id}/osa")
@authenticated_read_quota
@limiter.limit("60/minute")
def download_assist_run_osa(
    request: Request,
    run_id: uuid.UUID,
    db: DB,
    current_user: OptionalUser,
) -> Response:
    """Download the persisted OSA 0.5.0 archive produced by a succeeded place run."""
    data, filename = assist_service.get_run_osa_bytes(db, run_id=run_id, viewer=current_user)
    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/runs/{run_id}/retry-proof", response_model=AssistRunRead, status_code=201)
@limiter.limit("10/minute")
def retry_assist_proof(
    request: Request,
    run_id: uuid.UUID,
    db: DB,
    current_user: CurrentUser,
) -> AssistRunRead:
    """Retry visual proof for an unverified candidate using the original input and analysis."""
    return assist_service.retry_proof(db, user=current_user, run_id=run_id)


@router.post("/runs/{run_id}/draft", response_model=AssistDraftCreateRead)
@limiter.limit("30/minute")
def create_assist_run_draft(
    request: Request,
    run_id: uuid.UUID,
    db: DB,
    current_user: CurrentUser,
) -> AssistDraftCreateRead:
    """Create or return the private draft event for a succeeded place assist run."""
    return assist_service.create_draft_from_run(db, user=current_user, run_id=run_id)


@router.delete("/runs/{run_id}", response_model=AssistRunRead)
@limiter.limit("30/minute")
def cancel_assist_run(
    request: Request,
    run_id: uuid.UUID,
    db: DB,
    current_user: CurrentUser,
) -> AssistRunRead:
    """Cancel a queued or running geolocation assist run owned by the caller."""
    return assist_service.cancel_run(db, user=current_user, run_id=run_id)

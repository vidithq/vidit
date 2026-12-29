import uuid
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Query, Request, Response, status

from app.core.constants import MAX_PAGE_SIZE
from app.dependencies import DB, AdminUser, Cursor
from app.models.assist_run import AssistRun
from app.models.case import Case
from app.models.site import Site
from app.models.source import Source
from app.ratelimit import limiter
from app.routers._pagination import paged
from app.schemas.admin import (
    AdminAssistQuotaResetResponse,
    AdminAssistRunModerationRead,
    AdminAssistRunSummaryRead,
    AdminAssistStatsRead,
    AdminAuditLogRead,
    AdminCaseHideResponse,
    AdminDetectionStatsRead,
    AdminEventDeleteResponse,
    AdminEventModerationRead,
    AdminEventModerationUpdate,
    AdminInviteCodeCreate,
    AdminInviteCodeRead,
    AdminMaintenanceResponse,
    AdminOverviewRead,
    AdminPurgeDraftsResponse,
    AdminSiteModerationRead,
    AdminSourceModerationRead,
    AdminTakedownUpdate,
    AdminUserDeleteResponse,
    AdminUserRead,
    AdminUserRestoreResponse,
    AdminUserUpdate,
)
from app.schemas.event import EventVersionRead
from app.schemas.report import ContentReportList, ContentReportRead, ContentReportUpdate
from app.services import admin as admin_service
from app.services import approvals as approvals_service
from app.services import assist as assist_service
from app.services import invite_codes as invite_codes_service
from app.services import maintenance as maintenance_service
from app.services import moderation as moderation_service
from app.services import reports as reports_service
from app.services.events.queries import build_version_read
from app.services.pagination import decode_cursor, encode_cursor, page_size

router = APIRouter()


@router.get("/overview", response_model=AdminOverviewRead)
def admin_overview(
    db: DB,
    current_user: AdminUser,
    days: int = Query(30, ge=1, le=90),
) -> AdminOverviewRead:
    """Instance-wide KPIs, daily activity series, origin mix, and ingestion health."""
    return admin_service.overview_stats(db, days=days)


@router.get("/detection-stats", response_model=AdminDetectionStatsRead)
def detection_stats(db: DB, current_user: AdminUser) -> AdminDetectionStatsRead:
    """Machine-extraction quality: reject-rate and missing-piece counts on the pending queue."""
    return admin_service.detection_quality_stats(db)


@router.get("/assist-stats", response_model=AdminAssistStatsRead)
def assist_stats(
    db: DB,
    current_user: AdminUser,
    days: int = Query(30, ge=1, le=90),
) -> AdminAssistStatsRead:
    """Geolocation assist operational telemetry, trends, spend, performance, and errors."""
    return assist_service.admin_assist_stats(db, days=days)


@router.get("/assist-runs", response_model=list[AdminAssistRunSummaryRead])
def list_assist_runs(
    request: Request,
    response: Response,
    db: DB,
    current_user: AdminUser,
    limit: int = Query(30, ge=1),
    cursor: Cursor = None,
    status: Literal["active", "queued", "running", "succeeded", "failed", "cancelled"]
    | None = Query(None),
    mode: Literal["geolocate", "prove"] | None = Query(None),
    outcome: Literal["place", "area", "multiple_locations", "none"] | None = Query(None),
    author: str | None = Query(None),
) -> list[AdminAssistRunSummaryRead]:
    """Filterable, keyset-paged list of geolocation assist runs across all accounts."""
    size = page_size(limit)
    window = assist_service.list_admin_assist_runs(
        db,
        limit=size,
        cursor=decode_cursor(cursor),
        status=status,
        mode=mode,
        outcome=outcome,
        author=author,
    )
    rows = paged(request, response, window, size, lambda r: encode_cursor(r.created_at, r.id))
    return assist_service.serialize_admin_assist_runs(db, rows)


@router.get("/audit-log", response_model=list[AdminAuditLogRead])
def list_audit_log(
    request: Request,
    response: Response,
    db: DB,
    current_user: AdminUser,
    limit: int = Query(25, ge=1),
    cursor: Cursor = None,
    scope: Literal["admin", "all"] = Query("admin"),
) -> list[AdminAuditLogRead]:
    """Keyset-paged admin audit trail, newest first."""
    size = page_size(limit)
    window = admin_service.list_audit_log(
        db,
        limit=size,
        cursor=decode_cursor(cursor),
        scope=scope,
    )
    rows = paged(request, response, window, size, lambda r: encode_cursor(r[0].created_at, r[0].id))
    return admin_service.serialize_audit_log(rows)


@router.post(
    "/invite-codes",
    response_model=AdminInviteCodeRead,
    status_code=status.HTTP_201_CREATED,
)
@limiter.limit("30/hour")
def create_invite_code(
    request: Request, body: AdminInviteCodeCreate, db: DB, current_user: AdminUser
) -> AdminInviteCodeRead:
    invite = invite_codes_service.create_invite_code(
        db,
        actor_id=current_user.id,
        expires_in_days=body.expires_in_days,
        x_handle=body.x_handle,
        bluesky_handle=body.bluesky_handle,
        bluesky_did=body.bluesky_did,
    )
    return invite_codes_service.serialize_invite_code(db, invite)


@router.get("/invite-codes", response_model=list[AdminInviteCodeRead])
def list_invite_codes(
    request: Request,
    response: Response,
    db: DB,
    current_user: AdminUser,
    limit: int = Query(MAX_PAGE_SIZE, ge=1),
    cursor: Cursor = None,
) -> list[AdminInviteCodeRead]:
    """Invite codes, newest first, capped at 100 per page (``Link: rel="next"`` cursor)."""
    size = page_size(limit)
    window = invite_codes_service.list_invite_codes(
        db,
        limit=size,
        cursor=decode_cursor(cursor),
    )
    rows = paged(request, response, window, size, lambda r: encode_cursor(r.created_at, r.id))
    return invite_codes_service.serialize_invite_codes(db, rows)


@router.post(
    "/invite-codes/{invite_code_id}/revoke",
    response_model=AdminInviteCodeRead,
)
@limiter.limit("60/hour")
def revoke_invite_code(
    request: Request, invite_code_id: uuid.UUID, db: DB, current_user: AdminUser
) -> AdminInviteCodeRead:
    """Retire a code while keeping its row. The list still shows it."""
    invite = invite_codes_service.revoke_invite_code(
        db, actor_id=current_user.id, invite_code_id=invite_code_id
    )
    return invite_codes_service.serialize_invite_code(db, invite)


@router.delete(
    "/invite-codes/{invite_code_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
@limiter.limit("60/hour")
def delete_invite_code(
    request: Request, invite_code_id: uuid.UUID, db: DB, current_user: AdminUser
) -> Response:
    """Drop the row of a code no account was created from. 409 once it was."""
    invite_codes_service.delete_invite_code(
        db, actor_id=current_user.id, invite_code_id=invite_code_id
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/approvals/{approval_id}", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit("60/hour")
def delete_approval(
    request: Request, approval_id: uuid.UUID, db: DB, current_user: AdminUser
) -> Response:
    """Delete one approval and write it to the admin log."""
    approvals_service.delete_as_admin(db, approval_id=approval_id, actor=current_user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/users", response_model=list[AdminUserRead])
def search_users(db: DB, current_user: AdminUser, q: str = "") -> list[AdminUserRead]:
    """Case-insensitive substring match on username or email."""
    users = admin_service.search_users(db, query=q)
    return admin_service.serialize_users(db, users)


@router.patch("/users/{user_id}", response_model=AdminUserRead)
@limiter.limit("60/hour")
def update_user_admin(
    request: Request, user_id: uuid.UUID, body: AdminUserUpdate, db: DB, current_user: AdminUser
) -> AdminUserRead:
    """Link or clear the bot-attribution X handle, or turn invite minting on or off."""
    user = admin_service.update_user(db, actor_id=current_user.id, user_id=user_id, body=body)
    return admin_service.serialize_user(db, user)


@router.post("/users/{user_id}/assist-quota/reset", response_model=AdminAssistQuotaResetResponse)
@limiter.limit("30/hour")
def reset_user_assist_quota_admin(
    request: Request, user_id: uuid.UUID, db: DB, current_user: AdminUser
) -> AdminAssistQuotaResetResponse:
    """Reset the analyst's daily geolocation assist quotas for the current UTC day."""
    return admin_service.reset_assist_quota(db, actor_id=current_user.id, user_id=user_id)


@router.post("/users/{user_id}/restore", response_model=AdminUserRestoreResponse)
@limiter.limit("30/hour")
def restore_user_admin(
    request: Request, user_id: uuid.UUID, db: DB, current_user: AdminUser
) -> AdminUserRestoreResponse:
    """Undo a soft delete: the account and the events its soft delete hid come back."""
    return admin_service.restore_user(db, actor_id=current_user.id, user_id=user_id)


@router.delete(
    "/users/{user_id}/draft-events",
    response_model=AdminPurgeDraftsResponse,
)
@limiter.limit("30/hour")
def purge_draft_events_admin(
    request: Request, user_id: uuid.UUID, db: DB, current_user: AdminUser
) -> AdminPurgeDraftsResponse:
    """Hard-delete every draft the user owns, keeping the account and everything else."""
    return admin_service.purge_draft_events(db, actor_id=current_user.id, user_id=user_id)


@router.delete(
    "/users/{user_id}",
    response_model=AdminUserDeleteResponse,
)
@limiter.limit("30/hour")
def delete_user_admin(
    request: Request, user_id: uuid.UUID, db: DB, current_user: AdminUser, hard: bool = False
) -> AdminUserDeleteResponse:
    """Remove a user account: soft by default, `?hard=true` for GDPR erasure."""
    delete_user = admin_service.hard_delete_user if hard else admin_service.soft_delete_user
    return delete_user(db, actor_id=current_user.id, user_id=user_id)


@router.delete(
    "/events/{event_id}",
    response_model=AdminEventDeleteResponse,
)
@limiter.limit("60/hour")
def delete_event_admin(
    request: Request,
    event_id: uuid.UUID,
    db: DB,
    current_user: AdminUser,
    hard: bool = False,
    keep_sources: bool = False,
) -> AdminEventDeleteResponse:
    """Remove an event: soft by default, `?hard=true` for GDPR erasure.

    `keep_sources=true` keeps the sources of a hard-deleted event that nothing else cites under
    their owner; a soft delete ignores it.
    """
    if hard:
        return admin_service.hard_delete_event(
            db, actor_id=current_user.id, event_id=event_id, keep_sources=keep_sources
        )
    return admin_service.soft_delete_event(db, actor_id=current_user.id, event_id=event_id)


@router.patch(
    "/cases/{case_id}/moderation",
    response_model=AdminCaseHideResponse,
)
@limiter.limit("60/hour")
def set_case_moderation(
    request: Request,
    case_id: uuid.UUID,
    body: AdminTakedownUpdate,
    db: DB,
    current_user: AdminUser,
) -> AdminCaseHideResponse:
    """Set a case's moderation state: withhold it, or restore it."""
    case = moderation_service.set_takedown(
        db, Case, case_id, hidden=body.hidden, actor_id=current_user.id
    )
    return AdminCaseHideResponse(case_id=case.id, title=case.title, hidden_at=case.hidden_at)


@router.patch("/sites/{site_id}/moderation", response_model=AdminSiteModerationRead)
@limiter.limit("60/hour")
def set_site_moderation(
    request: Request,
    site_id: uuid.UUID,
    body: AdminTakedownUpdate,
    db: DB,
    current_user: AdminUser,
) -> AdminSiteModerationRead:
    """Withhold a site from every read but an admin's, or restore it."""
    site = moderation_service.set_takedown(
        db, Site, site_id, hidden=body.hidden, actor_id=current_user.id
    )
    return AdminSiteModerationRead(site_id=site.id, name=site.name, hidden_at=site.hidden_at)


@router.patch("/sources/{source_id}/moderation", response_model=AdminSourceModerationRead)
@limiter.limit("60/hour")
def set_source_moderation(
    request: Request,
    source_id: uuid.UUID,
    body: AdminTakedownUpdate,
    db: DB,
    current_user: AdminUser,
) -> AdminSourceModerationRead:
    """Withhold a source and every version of it from every read but an admin's, or restore it."""
    source = moderation_service.set_takedown(
        db, Source, source_id, hidden=body.hidden, actor_id=current_user.id
    )
    return AdminSourceModerationRead(
        source_id=source.id, title=source.title, hidden_at=source.hidden_at
    )


@router.patch("/assist-runs/{run_id}/moderation", response_model=AdminAssistRunModerationRead)
@limiter.limit("60/hour")
def set_assist_run_moderation(
    request: Request,
    run_id: uuid.UUID,
    body: AdminTakedownUpdate,
    db: DB,
    current_user: AdminUser,
) -> AdminAssistRunModerationRead:
    """Withhold an assist run from every read but an admin's, or restore it."""
    run = moderation_service.set_takedown(
        db, AssistRun, run_id, hidden=body.hidden, actor_id=current_user.id
    )
    return AdminAssistRunModerationRead(assist_run_id=run.id, hidden_at=run.hidden_at)


@router.get("/reports", response_model=ContentReportList)
def list_reports(
    db: DB,
    current_user: AdminUser,
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1),
    open_only: bool = Query(False),
) -> ContentReportList:
    """The moderation queue: open reports first, newest first within each group."""
    per_page = page_size(per_page)
    rows, total = reports_service.list_reports(
        db, page=page, per_page=per_page, open_only=open_only
    )
    return ContentReportList(
        items=[ContentReportRead.model_validate(row) for row in rows],
        total=total,
        page=page,
        per_page=per_page,
    )


@router.post("/reports/{report_id}/resolve", response_model=ContentReportRead)
@limiter.limit("60/hour")
def resolve_report(
    request: Request,
    report_id: uuid.UUID,
    body: ContentReportUpdate,
    background_tasks: BackgroundTasks,
    db: DB,
    current_user: AdminUser,
) -> ContentReportRead:
    """Close one report with a verdict, applying it to what the report names."""
    report = moderation_service.resolve_report(
        db,
        report_id=report_id,
        resolution=body.resolution,
        resolution_note=body.resolution_note,
        actor_id=current_user.id,
        background_tasks=background_tasks,
    )
    return ContentReportRead.model_validate(report)


@router.patch("/events/{event_id}/moderation", response_model=AdminEventModerationRead)
@limiter.limit("60/hour")
def set_event_moderation(
    request: Request,
    event_id: uuid.UUID,
    body: AdminEventModerationUpdate,
    db: DB,
    current_user: AdminUser,
) -> AdminEventModerationRead:
    """Set an event's moderation state directly, with no report behind it."""
    event = moderation_service.set_event_moderation(
        db,
        event_id=event_id,
        is_graphic=body.is_graphic,
        hidden=body.hidden,
        actor_id=current_user.id,
    )
    return AdminEventModerationRead.model_validate(event)


@router.post(
    "/events/{event_id}/versions/{version_no}/redact",
    response_model=EventVersionRead,
)
@limiter.limit("60/hour")
def redact_event_version(
    request: Request, event_id: uuid.UUID, version_no: int, db: DB, current_user: AdminUser
) -> EventVersionRead:
    """Blank one filed version of an event's history."""
    row = moderation_service.redact_version(
        db,
        actor_id=current_user.id,
        event_id=event_id,
        version_no=version_no,
    )
    return build_version_read(row)


# ── Maintenance ──────────────────────────────────────────────────────────


@router.post("/maintenance/send-completion-digests", response_model=AdminMaintenanceResponse)
@limiter.limit("30/hour")
def maintenance_send_completion_digests(
    request: Request, db: DB, current_user: AdminUser
) -> AdminMaintenanceResponse:
    """Email every analyst holding unpublished drafts."""
    return maintenance_service.send_completion_digests(db, actor_id=current_user.id)

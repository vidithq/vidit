import uuid

from fastapi import APIRouter, HTTPException, Query, Request, Response, status

from app.core.constants import MAX_PAGE_SIZE
from app.dependencies import DB, AdminUser, Cursor
from app.models.audit_log import (
    ACTION_MAINTENANCE_COMPLETION_DIGESTS,
    ACTION_MAINTENANCE_REAP_PENDING,
    ACTION_MAINTENANCE_REAP_RESET_TOKENS,
)
from app.models.case import Case
from app.models.site import Site
from app.models.user import User
from app.ratelimit import limiter
from app.routers._pagination import paged
from app.schemas.admin import (
    AdminCaseHideResponse,
    AdminCaseModerationUpdate,
    AdminDetectionStatsRead,
    AdminEventDeleteResponse,
    AdminEventModerationRead,
    AdminEventModerationUpdate,
    AdminInviteCodeCreate,
    AdminInviteCodeRead,
    AdminMaintenanceResponse,
    AdminPurgeDetectedResponse,
    AdminSiteModerationRead,
    AdminSiteModerationUpdate,
    AdminUserDeleteResponse,
    AdminUserRead,
    AdminUserRestoreResponse,
    AdminUserUpdate,
)
from app.schemas.event import EventVersionRead
from app.schemas.organization import (
    AdminOrganizationRead,
    OrganizationCreate,
    OrganizationManagerAppoint,
    OrganizationMemberRead,
    OrganizationRead,
)
from app.schemas.report import ContentReportList, ContentReportRead, ContentReportUpdate
from app.services import admin as admin_service
from app.services import approvals as approvals_service
from app.services import invite_codes as invite_codes_service
from app.services import maintenance as maintenance_service
from app.services import moderation as moderation_service
from app.services import organizations as organizations_service
from app.services import registration as registration_service
from app.services import reports as reports_service
from app.services.events.queries import build_version_read
from app.services.pagination import decode_cursor, encode_cursor, page_size

router = APIRouter()


@router.get("/detection-stats", response_model=AdminDetectionStatsRead)
def detection_stats(db: DB, current_user: AdminUser) -> AdminDetectionStatsRead:
    """Machine-extraction quality: reject-rate and missing-piece counts on the pending queue."""
    return admin_service.detection_quality_stats(db)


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
    if invite is None:
        raise HTTPException(status_code=404, detail="Invite code not found")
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
    deleted = invite_codes_service.delete_invite_code(
        db, actor_id=current_user.id, invite_code_id=invite_code_id
    )
    if not deleted:
        raise HTTPException(status_code=404, detail="Invite code not found")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/organizations",
    response_model=OrganizationRead,
    status_code=status.HTTP_201_CREATED,
)
@limiter.limit("30/hour")
def create_organization(
    request: Request, body: OrganizationCreate, db: DB, current_user: AdminUser
) -> OrganizationRead:
    """Create an organization and name its first org manager, who joins without an invite."""
    org = organizations_service.create_organization(db, actor=current_user, body=body)
    return organizations_service.build_read(db, org, viewer=current_user)


@router.post(
    "/organizations/{slug}/managers",
    response_model=OrganizationMemberRead,
    status_code=status.HTTP_201_CREATED,
)
@limiter.limit("30/hour")
def appoint_organization_manager(
    request: Request, slug: str, body: OrganizationManagerAppoint, db: DB, current_user: AdminUser
) -> OrganizationMemberRead:
    """Make a live analyst an org manager of the organization, joining it if needed, with audit."""
    org = organizations_service.get_by_slug(db, slug, lock=True)
    return organizations_service.appoint_manager(
        db, actor=current_user, org=org, username=body.username
    )


@router.delete("/organizations/{slug}", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit("30/hour")
def delete_organization(request: Request, slug: str, db: DB, current_user: AdminUser) -> Response:
    """Delete an organization with its memberships, invites, approval requests and approvals."""
    organizations_service.delete_organization(db, actor=current_user, slug=slug)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/approvals/{approval_id}", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit("60/hour")
def delete_approval(
    request: Request, approval_id: uuid.UUID, db: DB, current_user: AdminUser
) -> Response:
    """Delete one approval, as themselves or for an organization, and write it to the admin log."""
    approvals_service.delete_as_admin(db, approval_id=approval_id, actor=current_user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/organizations", response_model=list[AdminOrganizationRead])
def list_organizations(db: DB, current_user: AdminUser) -> list[AdminOrganizationRead]:
    """Every organization with live member and org manager counts, un-managed first."""
    return organizations_service.list_for_admin(db)


@router.get("/users", response_model=list[AdminUserRead])
def search_users(db: DB, current_user: AdminUser, q: str = "") -> list[User]:
    """Case-insensitive substring match on username or email."""
    return admin_service.search_users(db, query=q)


@router.patch("/users/{user_id}", response_model=AdminUserRead)
@limiter.limit("60/hour")
def update_user_admin(
    request: Request, user_id: uuid.UUID, body: AdminUserUpdate, db: DB, current_user: AdminUser
) -> User:
    """Link or clear the bot-attribution X handle, or turn invite minting on or off."""
    return admin_service.update_user(db, actor_id=current_user.id, user_id=user_id, body=body)


@router.post("/users/{user_id}/restore", response_model=AdminUserRestoreResponse)
@limiter.limit("30/hour")
def restore_user_admin(
    request: Request, user_id: uuid.UUID, db: DB, current_user: AdminUser
) -> AdminUserRestoreResponse:
    """Undo a soft delete: the account and the events its soft delete hid come back."""
    return admin_service.restore_user(db, actor_id=current_user.id, user_id=user_id)


@router.delete(
    "/users/{user_id}/detected-events",
    response_model=AdminPurgeDetectedResponse,
)
@limiter.limit("30/hour")
def purge_detected_events_admin(
    request: Request, user_id: uuid.UUID, db: DB, current_user: AdminUser
) -> AdminPurgeDetectedResponse:
    """Hard-delete every detection the user owns, keeping the account and everything else."""
    return admin_service.purge_detected_events(db, actor_id=current_user.id, user_id=user_id)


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
    request: Request, event_id: uuid.UUID, db: DB, current_user: AdminUser, hard: bool = False
) -> AdminEventDeleteResponse:
    """Remove an event: soft by default, `?hard=true` for GDPR erasure."""
    delete_event = admin_service.hard_delete_event if hard else admin_service.soft_delete_event
    return delete_event(db, actor_id=current_user.id, event_id=event_id)


@router.patch(
    "/cases/{case_id}/moderation",
    response_model=AdminCaseHideResponse,
)
@limiter.limit("60/hour")
def set_case_moderation(
    request: Request,
    case_id: uuid.UUID,
    body: AdminCaseModerationUpdate,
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
    body: AdminSiteModerationUpdate,
    db: DB,
    current_user: AdminUser,
) -> AdminSiteModerationRead:
    """Withhold a site from every read but an admin's, or restore it."""
    site = moderation_service.set_takedown(
        db, Site, site_id, hidden=body.hidden, actor_id=current_user.id
    )
    return AdminSiteModerationRead(site_id=site.id, name=site.name, hidden_at=site.hidden_at)


@router.get("/reports", response_model=ContentReportList)
def list_reports(
    db: DB, current_user: AdminUser, page: int = Query(1, ge=1), per_page: int = Query(20, ge=1)
) -> ContentReportList:
    """The moderation queue: open reports first, newest first within each group."""
    per_page = page_size(per_page)
    rows, total = reports_service.list_reports(db, page=page, per_page=per_page)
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
    db: DB,
    current_user: AdminUser,
) -> ContentReportRead:
    """Close one report with a verdict, applying it to what the report names."""
    report = moderation_service.resolve_report(
        db,
        report_id=report_id,
        resolution=body.resolution,
        actor_id=current_user.id,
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


@router.post("/maintenance/reap-password-reset-tokens", response_model=AdminMaintenanceResponse)
@limiter.limit("30/hour")
def maintenance_reap_password_reset_tokens(
    request: Request, db: DB, current_user: AdminUser
) -> AdminMaintenanceResponse:
    """Drop expired and old-consumed password_reset_tokens rows."""
    result = maintenance_service.run_logged(
        db,
        actor_id=current_user.id,
        action=ACTION_MAINTENANCE_REAP_RESET_TOKENS,
        job=lambda session: maintenance_service.reap_password_reset_tokens(session, commit=False),
    )
    return AdminMaintenanceResponse(**result)


@router.post("/maintenance/reap-pending-registrations", response_model=AdminMaintenanceResponse)
@limiter.limit("30/hour")
def maintenance_reap_pending_registrations(
    request: Request, db: DB, current_user: AdminUser
) -> AdminMaintenanceResponse:
    """Drop expired ``pending_registrations`` rows."""
    result = maintenance_service.run_logged(
        db,
        actor_id=current_user.id,
        action=ACTION_MAINTENANCE_REAP_PENDING,
        job=lambda session: registration_service.reap_pending_registrations(session, commit=False),
    )
    return AdminMaintenanceResponse(**result)


@router.post("/maintenance/send-completion-digests", response_model=AdminMaintenanceResponse)
@limiter.limit("30/hour")
def maintenance_send_completion_digests(
    request: Request, db: DB, current_user: AdminUser
) -> AdminMaintenanceResponse:
    """Email every analyst holding unpublished detections."""
    result = maintenance_service.run_logged(
        db,
        actor_id=current_user.id,
        action=ACTION_MAINTENANCE_COMPLETION_DIGESTS,
        job=maintenance_service.send_completion_digests,
    )
    return AdminMaintenanceResponse(**result)

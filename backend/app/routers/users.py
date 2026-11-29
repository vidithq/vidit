import uuid

from fastapi import APIRouter, File, Query, Request, Response, UploadFile, status
from sqlalchemy.orm import Session

from app.core.constants import MAX_PAGE_SIZE
from app.dependencies import DB, CurrentUser, Cursor, OptionalUser
from app.models.user import User
from app.ratelimit import authenticated_read_quota, limiter
from app.routers._pagination import paged
from app.routers._uploads import read_avatar_bytes
from app.schemas.case import CaseRead
from app.schemas.invite_code import (
    SponsoredInviteCodeCreate,
    SponsoredInviteCodeList,
    SponsoredInviteCodeRead,
)
from app.schemas.organization import OrganizationMembershipRead
from app.schemas.preferences import UserPreferencesRead, UserPreferencesUpdate
from app.schemas.profile import UserProfile
from app.schemas.standalone_source import StandaloneSourceListItem
from app.schemas.user import AuthorRef, UserRead, UserStatsRead, UserUpdate
from app.services import cases as cases_service
from app.services import organizations as organizations_service
from app.services import preferences as preferences_service
from app.services import social, sponsored_invites, user_stats
from app.services import sources as sources_service
from app.services import users as users_service
from app.services.pagination import (
    decode_cursor,
    encode_cursor,
    page_size,
)

router = APIRouter()


def _get_live_user_or_404(db: Session, username: str) -> User:
    """Unknown and soft-deleted both 404 so the URL space isn't a soft-delete oracle."""
    user = users_service.get_live_by_username(db, username)
    if user is None:
        raise users_service.UserNotFoundError("User not found")
    return user


@router.patch("/me", response_model=UserRead)
@limiter.limit("30/minute")
def update_my_profile(
    request: Request, body: UserUpdate, db: DB, current_user: CurrentUser
) -> User:
    """Edit your own profile."""
    return users_service.update_profile(db, user=current_user, body=body)


# Ahead of the ``/{username}`` routes so ``/me/avatar`` isn't read as a
# username. Plain ``def`` runs in FastAPI's threadpool (``engineering.md``, Request concurrency).
@router.put("/me/avatar", response_model=UserRead)
@limiter.limit("20/minute")
def set_my_avatar(
    request: Request, db: DB, current_user: CurrentUser, file: UploadFile = File(...)
) -> User:
    """Replace your profile picture with an uploaded image."""
    data, content_type = read_avatar_bytes(file)
    return users_service.set_avatar(db, owner=current_user, data=data, content_type=content_type)


@router.delete("/me/avatar", response_model=UserRead)
@limiter.limit("20/minute")
def delete_my_avatar(request: Request, db: DB, current_user: CurrentUser) -> User:
    """Drop your profile picture (surfaces fall back to the monogram)."""
    return users_service.clear_avatar(db, owner=current_user)


@router.get("/me/preferences", response_model=UserPreferencesRead)
@limiter.limit("120/minute")
def get_my_preferences(request: Request, db: DB, current_user: CurrentUser) -> UserPreferencesRead:
    """Your display and notification preferences, each beside its default."""
    return preferences_service.get_preferences(db, user=current_user)


@router.patch("/me/preferences", response_model=UserPreferencesRead)
@limiter.limit("60/minute")
def update_my_preferences(
    request: Request, body: UserPreferencesUpdate, db: DB, current_user: CurrentUser
) -> UserPreferencesRead:
    """Change some of your preferences; omitted fields keep their value."""
    return preferences_service.update_preferences(db, user=current_user, body=body)


@router.get("/me/invite-codes", response_model=SponsoredInviteCodeList)
@limiter.limit("120/minute")
def list_my_invite_codes(
    request: Request, db: DB, current_user: CurrentUser
) -> SponsoredInviteCodeList:
    """The invite codes you minted, newest first, and your daily quota."""
    return sponsored_invites.list_own(db, sponsor=current_user)


@router.post(
    "/me/invite-codes",
    response_model=SponsoredInviteCodeRead,
    status_code=status.HTTP_201_CREATED,
)
@limiter.limit("30/hour")
def mint_my_invite_code(
    request: Request, body: SponsoredInviteCodeCreate, db: DB, current_user: CurrentUser
) -> SponsoredInviteCodeRead:
    """Mint a single-use invite code bound to the invitee's X handle."""
    return sponsored_invites.mint(db, sponsor=current_user, x_handle=body.x_handle)


@router.post("/me/invite-codes/{invite_code_id}/revoke", response_model=SponsoredInviteCodeRead)
@limiter.limit("30/hour")
def revoke_my_invite_code(
    request: Request, invite_code_id: uuid.UUID, db: DB, current_user: CurrentUser
) -> SponsoredInviteCodeRead:
    """Revoke an active invite code you minted. The row stays in your list."""
    return sponsored_invites.revoke_own(db, sponsor=current_user, invite_code_id=invite_code_id)


@router.get("/{username}", response_model=UserProfile)
@authenticated_read_quota
@limiter.limit("120/minute")
def get_user_profile(
    request: Request, username: str, db: DB, current_user: OptionalUser
) -> UserProfile:
    user = _get_live_user_or_404(db, username)
    return social.build_profile(
        db,
        user,
        viewer=current_user,
        organizations=organizations_service.list_memberships(db, user),
    )


@router.get("/{username}/stats", response_model=UserStatsRead)
@authenticated_read_quota
@limiter.limit("120/minute")
def get_user_stats(request: Request, username: str, db: DB) -> UserStatsRead:
    """Aggregated shape-of-work stats for a public profile."""
    user = _get_live_user_or_404(db, username)
    return user_stats.get_user_stats(db, user_id=user.id)


@router.get("/{username}/cases", response_model=list[CaseRead])
@authenticated_read_quota
@limiter.limit("120/minute")
def get_user_cases(
    request: Request,
    response: Response,
    username: str,
    db: DB,
    current_user: OptionalUser,
    limit: int = Query(MAX_PAGE_SIZE, ge=1),
    cursor: Cursor = None,
) -> list[CaseRead]:
    """One analyst's cases, newest first (``Link: rel="next"`` cursor)."""
    user = _get_live_user_or_404(db, username)
    size = page_size(limit)
    window = cases_service.list_owned_cases(
        db,
        owner_id=user.id,
        include_empty=current_user is not None and current_user.id == user.id,
        limit=size,
        cursor=decode_cursor(cursor),
    )
    rows = paged(request, response, window, size, lambda r: encode_cursor(r.created_at, r.id))
    return cases_service.build_case_reads(db, rows, viewer=current_user)


@router.get("/{username}/sources", response_model=list[StandaloneSourceListItem])
@authenticated_read_quota
@limiter.limit("120/minute")
def get_user_sources(
    request: Request,
    response: Response,
    username: str,
    db: DB,
    current_user: OptionalUser,
    limit: int = Query(MAX_PAGE_SIZE, ge=1),
    cursor: Cursor = None,
) -> list[StandaloneSourceListItem]:
    """One analyst's non-site sources, newest first (``Link: rel="next"`` cursor)."""
    user = _get_live_user_or_404(db, username)
    size = page_size(limit)
    window = sources_service.list_user_sources(
        db,
        owner_id=user.id,
        viewer=current_user,
        limit=size,
        cursor=decode_cursor(cursor),
    )
    rows = paged(request, response, window, size, lambda r: encode_cursor(r.created_at, r.id))
    return sources_service.build_source_list_items(db, rows, viewer=current_user)


@router.get("/{username}/organizations", response_model=list[OrganizationMembershipRead])
@authenticated_read_quota
@limiter.limit("120/minute")
def get_user_organizations(
    request: Request, username: str, db: DB
) -> list[OrganizationMembershipRead]:
    """The organizations an analyst belongs to, by name, with their role in each."""
    user = _get_live_user_or_404(db, username)
    return organizations_service.list_memberships(db, user)


def _follow_list(
    request: Request,
    response: Response,
    db: Session,
    *,
    username: str,
    direction: social.FollowDirection,
    limit: int,
    cursor: str | None,
) -> list[AuthorRef]:
    user = _get_live_user_or_404(db, username)
    size = page_size(limit)
    window = social.list_follows(
        db,
        user_id=user.id,
        direction=direction,
        limit=size,
        cursor=decode_cursor(cursor),
    )
    rows = paged(request, response, window, size, lambda row: encode_cursor(row[1], row[0].id))
    return [AuthorRef.model_validate(row[0]) for row in rows]


@router.get("/{username}/followers", response_model=list[AuthorRef])
@authenticated_read_quota
@limiter.limit("120/minute")
def get_user_followers(
    request: Request,
    response: Response,
    username: str,
    db: DB,
    limit: int = Query(MAX_PAGE_SIZE, ge=1),
    cursor: Cursor = None,
) -> list[AuthorRef]:
    """Analysts following an analyst, newest first (``Link: rel="next"`` cursor)."""
    return _follow_list(
        request, response, db, username=username, direction="followers", limit=limit, cursor=cursor
    )


@router.get("/{username}/following", response_model=list[AuthorRef])
@authenticated_read_quota
@limiter.limit("120/minute")
def get_user_following(
    request: Request,
    response: Response,
    username: str,
    db: DB,
    limit: int = Query(MAX_PAGE_SIZE, ge=1),
    cursor: Cursor = None,
) -> list[AuthorRef]:
    """Analysts an analyst follows, newest first (``Link: rel="next"`` cursor)."""
    return _follow_list(
        request, response, db, username=username, direction="following", limit=limit, cursor=cursor
    )


@router.post("/{username}/follow", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit("60/minute")
def follow_user(request: Request, username: str, db: DB, current_user: CurrentUser) -> None:
    """Follow another analyst."""
    target = _get_live_user_or_404(db, username)
    social.follow_user(db, follower_id=current_user.id, followed_user=target)


@router.delete("/{username}/follow", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit("60/minute")
def unfollow_user(request: Request, username: str, db: DB, current_user: CurrentUser) -> None:
    """Unfollow an analyst."""
    target = _get_live_user_or_404(db, username)
    social.unfollow_user(db, follower_id=current_user.id, followed_user=target)

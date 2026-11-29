"""Organizations: the site admin's create and delete, the public reads, and membership.

Entry is by invitation only. An org manager invites an analyst in mutual follow
with them, and the invitee accepts or declines. Every write that can remove an
org manager (a demotion, a removal, a leave) locks the organization row first,
so two concurrent writes cannot both pass the last-manager check.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import ColumnExpressionArgument, Select, case, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Query, Session, joinedload

from app.database import integrity_error_constraint
from app.errors import CodedError
from app.errors import OrganizationNotFoundError as OrganizationNotFoundError
from app.models.approval import EventApproval
from app.models.approval_request import ApprovalRequest
from app.models.audit_log import (
    ACTION_ORGANIZATION_CREATED,
    ACTION_ORGANIZATION_DELETED,
    ACTION_ORGANIZATION_MANAGER_APPOINTED,
)
from app.models.event import Event
from app.models.organization import (
    Organization,
    OrganizationMember,
    OrganizationRole,
)
from app.models.user import User
from app.schemas.organization import (
    AdminOrganizationRead,
    OrganizationCreate,
    OrganizationInviteRead,
    OrganizationMemberRead,
    OrganizationMembershipRead,
    OrganizationRead,
    OrganizationUpdate,
)
from app.schemas.user import AuthorRef, ExternalLinksRead
from app.services import audit, notifications, social
from app.services.row_locks import lock_row
from app.services.storage import avatar_key_of, sweep_keys
from app.services.users import (
    UserNotFoundError,
    XHandleConflictError,
    apply_profile_update,
    assert_x_handle_free,
    get_live_by_username,
)


class OrganizationError(CodedError):
    code: str = "organization_error"
    status_code = 400


class SlugTakenError(OrganizationError):
    code = "slug_taken"
    status_code = 409


class NotOrganizationManagerError(OrganizationError):
    code = "not_organization_manager"
    status_code = 403


class NotOrganizationMemberError(OrganizationError):
    code = "not_organization_member"
    status_code = 403


class NotMutualFollowError(OrganizationError):
    code = "not_mutual_follow"
    status_code = 403


class AlreadyMemberError(OrganizationError):
    code = "already_member"
    status_code = 409


class AlreadyInvitedError(OrganizationError):
    code = "already_invited"
    status_code = 409


class InviteNotFoundError(OrganizationError):
    code = "invite_not_found"
    status_code = 404


class MemberNotFoundError(OrganizationError):
    code = "member_not_found"
    status_code = 404


class LastManagerError(OrganizationError):
    """The action would leave the organization without a live org manager."""

    code = "last_manager"
    status_code = 409


def get_by_slug(db: Session, slug: str, *, lock: bool = False) -> Organization:
    query = (
        lock_row(db, Organization, func.lower(Organization.slug) == slug.lower())
        if lock
        else db.query(Organization).filter(func.lower(Organization.slug) == slug.lower())
    )
    org = query.first()
    if org is None:
        raise OrganizationNotFoundError("Organization not found")
    return org


def _live_user(db: Session, username: str) -> User:
    user = get_live_by_username(db, username)
    if user is None:
        raise UserNotFoundError("User not found")
    return user


def _row(db: Session, org_id: uuid.UUID, user_id: uuid.UUID) -> OrganizationMember | None:
    return db.get(OrganizationMember, (org_id, user_id))


def _membership(db: Session, org_id: uuid.UUID, user_id: uuid.UUID) -> OrganizationMember | None:
    row = _row(db, org_id, user_id)
    return row if row is not None and row.state == "active" else None


def _invitation(db: Session, org_id: uuid.UUID, user_id: uuid.UUID) -> OrganizationMember | None:
    row = _row(db, org_id, user_id)
    return row if row is not None and row.state == "invited" else None


def is_organization_manager(db: Session, *, org_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    """Whether ``user_id`` holds the membership powers: invite, remove, promote, and set the
    organization's approval request audience."""
    member = _membership(db, org_id, user_id)
    return member is not None and member.role == "manager"


def is_organization_member(db: Session, *, org_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    """Whether ``user_id`` acts in the organization's name: any member approves for it and
    answers its approval requests."""
    return _membership(db, org_id, user_id) is not None


def _live[Q: (Select[Any], Query[Any])](query: Q) -> Q:
    """``query`` narrowed to the memberships of live analysts."""
    return query.join(User, User.id == OrganizationMember.user_id).filter(
        OrganizationMember.state == "active", User.is_live
    )


def live_member_ids(
    org_id: uuid.UUID | ColumnExpressionArgument[uuid.UUID],
) -> Select[tuple[uuid.UUID]]:
    """The live members of ``org_id``, the analysts who act in its name. ``org_id`` may be a
    column, to correlate with an outer query."""
    return _live(select(OrganizationMember.user_id)).where(
        OrganizationMember.organization_id == org_id
    )


def live_manager_ids(
    org_id: uuid.UUID | ColumnExpressionArgument[uuid.UUID],
) -> Select[tuple[uuid.UUID]]:
    return live_member_ids(org_id).where(OrganizationMember.role == "manager")


def require_manager(db: Session, org: Organization, user: User) -> None:
    """Org managers manage their organization; a site admin manages any."""
    if not (user.is_admin or is_organization_manager(db, org_id=org.id, user_id=user.id)):
        raise NotOrganizationManagerError("Only an org manager can do this")


def get_managed(db: Session, slug: str, user: User, *, lock: bool = False) -> Organization:
    """The organization ``slug`` names, for an org manager of it or a site admin."""
    org = get_by_slug(db, slug, lock=lock)
    require_manager(db, org, user)
    return org


def require_member(db: Session, org: Organization, user: User) -> None:
    """Members act in the organization's name; a site admin reads what they read."""
    if not (user.is_admin or is_organization_member(db, org_id=org.id, user_id=user.id)):
        raise NotOrganizationMemberError("Only a member of the organization can do this")


def _live_members(db: Session, org_id: uuid.UUID) -> Query[OrganizationMember]:
    return _live(db.query(OrganizationMember)).filter(OrganizationMember.organization_id == org_id)


def hand_over_manager_roles(db: Session, *, leaving_user_id: uuid.UUID) -> None:
    """Keep each organization ``leaving_user_id`` manages with a live org manager.

    Runs in the transaction that erases or soft-deletes the account. Where they
    are the last live org manager, the earliest-joined live member becomes
    org manager and is notified. An organization with no other live member keeps
    no admin, and ``GET /admin/organizations`` flags it.
    """
    org_ids = [
        org_id
        for (org_id,) in db.query(OrganizationMember.organization_id).filter(
            OrganizationMember.user_id == leaving_user_id,
            OrganizationMember.state == "active",
            OrganizationMember.role == "manager",
        )
    ]
    for org_id in sorted(org_ids):
        lock_row(db, Organization, Organization.id == org_id).one()
        others = _live_members(db, org_id).filter(OrganizationMember.user_id != leaving_user_id)
        if others.filter(OrganizationMember.role == "manager").first() is not None:
            continue
        heir = others.order_by(OrganizationMember.joined_at, OrganizationMember.user_id).first()
        if heir is None:
            continue
        heir.role = "manager"
        # No actor: the notification never says whose account was erased.
        notifications.emit(
            db,
            recipient_id=heir.user_id,
            kind="organization_manager_inherited",
            organization_id=org_id,
        )


def live_member_counts(db: Session):
    """Subquery of ``org_id``, ``members`` and ``managers``: each organization's
    live member and org manager counts. An organization without a live member
    has no row, so outer-join it and coalesce to 0."""
    counts = db.query(
        OrganizationMember.organization_id.label("org_id"),
        func.count().label("members"),
        func.count().filter(OrganizationMember.role == "manager").label("managers"),
    )
    return _live(counts).group_by(OrganizationMember.organization_id).subquery()


def list_for_admin(db: Session) -> list[AdminOrganizationRead]:
    """Those without an org manager first."""
    live = live_member_counts(db)
    managers = func.coalesce(live.c.managers, 0)
    rows = (
        db.query(Organization, func.coalesce(live.c.members, 0), managers)
        .outerjoin(live, live.c.org_id == Organization.id)
        .order_by(case((managers == 0, 0), else_=1), Organization.name)
        .all()
    )
    return [
        AdminOrganizationRead(
            slug=org.slug,
            name=org.name,
            member_count=members,
            manager_count=manager_count,
            created_at=org.created_at,
        )
        for org, members, manager_count in rows
    ]


_ORG_SLUG_CONSTRAINT = "organizations_slug_key"
_ORG_X_HANDLE_CONSTRAINT = "organizations_x_handle_key"


def create_organization(db: Session, *, actor: User, body: OrganizationCreate) -> Organization:
    first_manager = _live_user(db, body.manager_username)
    if (
        db.query(Organization.id).filter(func.lower(Organization.slug) == body.slug.lower()).first()
        is not None
    ):
        raise SlugTakenError("An organization already uses this slug")
    if body.x_handle is not None:
        assert_x_handle_free(db, body.x_handle)

    org = Organization(
        slug=body.slug, name=body.name, x_handle=body.x_handle, created_by_id=actor.id
    )
    apply_update(org, body)
    try:
        db.add(org)
        db.flush()
        db.add(
            OrganizationMember(
                organization_id=org.id,
                user_id=first_manager.id,
                state="active",
                role="manager",
                joined_at=datetime.now(UTC),
            )
        )
        audit.log_admin_event(
            db,
            actor_id=actor.id,
            action=ACTION_ORGANIZATION_CREATED,
            target={
                "organization_id": str(org.id),
                "slug": org.slug,
                "manager_user_id": str(first_manager.id),
            },
        )
        db.commit()
    except IntegrityError as exc:
        # A concurrent create took the slug or the handle between the checks and the flush/commit.
        db.rollback()
        constraint = integrity_error_constraint(
            exc, (_ORG_SLUG_CONSTRAINT, _ORG_X_HANDLE_CONSTRAINT)
        )
        if constraint == _ORG_X_HANDLE_CONSTRAINT:
            raise XHandleConflictError("X handle already linked to another organization") from exc
        raise SlugTakenError("An organization already uses this slug") from exc
    db.refresh(org)
    return org


def appoint_manager(
    db: Session, *, actor: User, org: Organization, username: str
) -> OrganizationMemberRead:
    """A site admin's way back into an organization left without an org manager. ``org`` must be
    locked by the caller."""
    user = _live_user(db, username)
    member = _row(db, org.id, user.id)
    if member is None:
        member = OrganizationMember(organization_id=org.id, user_id=user.id)
        db.add(member)
    if member.state != "active":
        member.state = "active"
        member.joined_at = datetime.now(UTC)
    member.role = "manager"
    db.flush()
    audit.log_admin_event(
        db,
        actor_id=actor.id,
        action=ACTION_ORGANIZATION_MANAGER_APPOINTED,
        target={"organization_id": str(org.id), "slug": org.slug, "user_id": str(user.id)},
    )
    db.commit()
    return _member_read(member, manager_count=_live_manager_count(db, org.id))


def delete_organization(db: Session, *, actor: User, slug: str) -> None:
    """Delete the organization ``slug`` and everything in its name in one transaction, under the
    organization row lock, then sweep its picture."""
    org = get_by_slug(db, slug, lock=True)
    affected = list(
        db.execute(
            select(Event.id, Event.owner_id)
            .join(EventApproval, EventApproval.event_id == Event.id)
            .where(EventApproval.organization_id == org.id)
            .distinct()
        ).tuples()
    )
    avatar_key = avatar_key_of(org.avatar_url)
    approvals = (
        db.query(EventApproval)
        .filter(EventApproval.organization_id == org.id)
        .delete(synchronize_session=False)
    )
    requests = (
        db.query(ApprovalRequest)
        .filter(ApprovalRequest.target_organization_id == org.id)
        .delete(synchronize_session=False)
    )
    db.query(OrganizationMember).filter(
        OrganizationMember.organization_id == org.id, OrganizationMember.state == "invited"
    ).delete(synchronize_session=False)
    members = (
        db.query(OrganizationMember)
        .filter(OrganizationMember.organization_id == org.id)
        .delete(synchronize_session=False)
    )
    target: dict[str, object] = {
        "organization_id": str(org.id),
        "slug": org.slug,
        "name": org.name,
        "approvals_removed": approvals,
        "approval_requests_removed": requests,
        "members_removed": members,
    }
    name = org.name
    db.delete(org)
    db.flush()
    notifications.notify_organization_approval_removed(db, organization_name=name, events=affected)
    audit.log_admin_event(db, actor_id=actor.id, action=ACTION_ORGANIZATION_DELETED, target=target)
    db.commit()
    sweep_keys([avatar_key] if avatar_key else [], context=f"organization {slug} delete")


def apply_update(org: Organization, body: OrganizationUpdate) -> None:
    apply_profile_update(org, body)
    if body.approval_request_audience is not None:
        org.approval_request_audience = body.approval_request_audience


def update_organization(db: Session, org: Organization, body: OrganizationUpdate) -> Organization:
    apply_update(org, body)
    db.commit()
    db.refresh(org)
    return org


def build_read(db: Session, org: Organization, *, viewer: User | None) -> OrganizationRead:
    """The organization as ``viewer`` reads it. The ``viewer_*`` flags follow the viewer's own
    membership: a site admin's manager powers (:func:`require_manager`) serve the admin panel,
    so they do not raise ``viewer_can_manage``."""
    role: OrganizationRole | None = None
    invited = False
    can_manage = False
    if viewer is not None:
        member = _membership(db, org.id, viewer.id)
        role = member.role if member is not None else None
        invited = _invitation(db, org.id, viewer.id) is not None
        can_manage = role == "manager"
    return OrganizationRead(
        id=org.id,
        slug=org.slug,
        name=org.name,
        x_handle=org.x_handle,
        bio=org.bio,
        avatar_url=org.avatar_url,
        external_links=ExternalLinksRead.model_validate(org.external_links or {}),
        created_at=org.created_at,
        member_count=_live_members(db, org.id).count(),
        approval_request_audience=org.approval_request_audience if can_manage else None,
        viewer_role=role,
        viewer_invited=invited,
        viewer_can_manage=can_manage,
    )


def _live_manager_count(db: Session, org_id: uuid.UUID) -> int:
    return _live_members(db, org_id).filter(OrganizationMember.role == "manager").count()


def _member_read(row: OrganizationMember, *, manager_count: int) -> OrganizationMemberRead:
    assert row.joined_at is not None
    not_last_manager = row.role != "manager" or manager_count > 1
    return OrganizationMemberRead(
        user=AuthorRef.model_validate(row.user),
        role=row.role,
        joined_at=row.joined_at,
        can_leave=not_last_manager,
        can_demote=row.role == "manager" and manager_count > 1,
    )


def list_members(db: Session, org: Organization) -> list[OrganizationMemberRead]:
    rows = (
        _live_members(db, org.id)
        .options(joinedload(OrganizationMember.user))
        .order_by(
            case((OrganizationMember.role == "manager", 0), else_=1),
            OrganizationMember.joined_at,
            User.username,
        )
        .all()
    )
    manager_count = sum(1 for row in rows if row.role == "manager")
    return [_member_read(row, manager_count=manager_count) for row in rows]


def list_memberships(db: Session, user: User) -> list[OrganizationMembershipRead]:
    rows = (
        db.query(OrganizationMember)
        .join(Organization, Organization.id == OrganizationMember.organization_id)
        .options(joinedload(OrganizationMember.organization))
        .filter(OrganizationMember.user_id == user.id, OrganizationMember.state == "active")
        .order_by(Organization.name)
        .all()
    )
    return [OrganizationMembershipRead.model_validate(row) for row in rows]


def invite_candidates(db: Session, org: Organization, *, inviter: User) -> list[User]:
    """Analysts ``inviter`` may invite: in mutual follow, live, neither member nor invited."""
    present = db.query(OrganizationMember.user_id).filter(
        OrganizationMember.organization_id == org.id
    )
    return (
        db.query(User)
        .filter(
            User.id.in_(social.mutual_follow_ids(inviter.id)),
            User.is_live,
            User.id.not_in(present),
        )
        .order_by(User.username)
        .all()
    )


def invite(db: Session, org: Organization, *, inviter: User, username: str) -> OrganizationMember:
    """Only an org manager invites, and only an analyst in mutual follow with them."""
    if not is_organization_manager(db, org_id=org.id, user_id=inviter.id):
        raise NotOrganizationManagerError("Only an org manager can invite")
    invitee = _live_user(db, username)
    existing = _row(db, org.id, invitee.id)
    if existing is not None and existing.state == "active":
        raise AlreadyMemberError("Already a member")
    if not social.is_mutual_follow(db, a_id=inviter.id, b_id=invitee.id):
        raise NotMutualFollowError("You can invite only an analyst you follow who follows you back")
    if existing is not None:
        raise AlreadyInvitedError("Already invited")
    row = OrganizationMember(
        organization_id=org.id,
        user_id=invitee.id,
        invited_by_id=inviter.id,
        state="invited",
        role="member",
        invited_at=datetime.now(UTC),
    )
    try:
        with db.begin_nested():
            db.add(row)
    except IntegrityError as exc:
        raise AlreadyInvitedError("Already invited") from exc
    notifications.emit(
        db,
        recipient_id=row.user_id,
        kind="organization_invite",
        actor_id=inviter.id,
        organization_id=org.id,
    )
    org_id = org.id
    invitee_id = invitee.id
    db.commit()
    return (
        db.query(OrganizationMember)
        .options(joinedload(OrganizationMember.user), joinedload(OrganizationMember.invited_by))
        .filter(
            OrganizationMember.organization_id == org_id,
            OrganizationMember.user_id == invitee_id,
        )
        .one()
    )


def list_invites(db: Session, org: Organization) -> list[OrganizationInviteRead]:
    rows = (
        db.query(OrganizationMember)
        .join(User, User.id == OrganizationMember.user_id)
        .options(joinedload(OrganizationMember.user), joinedload(OrganizationMember.invited_by))
        .filter(
            OrganizationMember.organization_id == org.id,
            OrganizationMember.state == "invited",
            User.is_live,
        )
        .order_by(OrganizationMember.invited_at.desc())
        .all()
    )
    return [OrganizationInviteRead.model_validate(row) for row in rows]


def cancel_invite(db: Session, org: Organization, *, username: str) -> None:
    invitee = get_live_by_username(db, username)
    if invitee is None:
        raise InviteNotFoundError("Invite not found")
    db.delete(_locked_invitation(db, org, invitee.id, message="Invite not found"))
    db.commit()


def _locked_invitation(
    db: Session, org: Organization, user_id: uuid.UUID, *, message: str = "No pending invite"
) -> OrganizationMember:
    row = lock_row(
        db,
        OrganizationMember,
        OrganizationMember.organization_id == org.id,
        OrganizationMember.user_id == user_id,
        OrganizationMember.state == "invited",
    ).first()
    if row is None:
        raise InviteNotFoundError(message)
    return row


def accept_invite(db: Session, org: Organization, *, user: User) -> None:
    row = _locked_invitation(db, org, user.id)
    row.state = "active"
    row.role = "member"
    row.joined_at = datetime.now(UTC)
    notifications.notify_organization_invite_accepted(db, invite=row, member_id=user.id)
    db.commit()


def decline_invite(db: Session, org: Organization, *, user: User) -> None:
    db.delete(_locked_invitation(db, org, user.id))
    db.commit()


def _member_or_404(db: Session, org: Organization, username: str) -> OrganizationMember:
    target = _live_user(db, username)
    member = _membership(db, org.id, target.id)
    if member is None:
        raise MemberNotFoundError("Not a member")
    return member


def _guard_last_manager(db: Session, org: Organization, member: OrganizationMember) -> None:
    if member.role == "manager" and _live_manager_count(db, org.id) <= 1:
        raise LastManagerError("The last org manager cannot leave or be demoted")


def change_role(
    db: Session, org: Organization, *, username: str, role: OrganizationRole
) -> OrganizationMemberRead:
    """Set a member's role. ``org`` must be locked by the caller."""
    member = _member_or_404(db, org, username)
    if role == "member":
        _guard_last_manager(db, org, member)
    member.role = role
    db.flush()
    result = _member_read(member, manager_count=_live_manager_count(db, org.id))
    db.commit()
    return result


def remove_member(db: Session, org: Organization, *, actor: User, username: str) -> None:
    """Remove a member, or leave when ``username`` is the actor. ``org`` must be
    locked by the caller."""
    member = _member_or_404(db, org, username)
    if member.user_id != actor.id:
        require_manager(db, org, actor)
    _guard_last_manager(db, org, member)
    db.delete(member)
    db.commit()

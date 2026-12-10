"""Approvals: an analyst attests that one version of a published event holds.

An approval binds to ``(event_id, version_no)``. It is current while that version is the live
one, so a new version ends every approval without a write here
(``services/versions.file_version`` notifies the reviewers).
Placing one locks the event row and compares the version the client read with the live one, so
an approval never lands on a version its reviewer did not see.

The event's geolocators (its owner and every credited co-geolocator) cannot approve it, and
neither can a former co-geolocator, removed or gone.

An approval is final: nobody revokes it. Two paths delete one. Accepting a co-geolocator
invitation deletes the invitee's approvals of the event
(``geolocator_credit.delete_approvals_on_join``), and a site admin deletes any approval
(:func:`delete_as_admin`), which writes an ``audit_log`` row. An approval resolves every open
approval request the reviewer received for the event, and the requesters hear of it as the owner
does.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import Select, select, update
from sqlalchemy.orm import Session, joinedload

from app.errors import CodedError
from app.models.approval import EventApproval
from app.models.approval_request import ApprovalRequest
from app.models.audit_log import ACTION_APPROVAL_DELETED
from app.models.event import (
    STATUS_GEOLOCATED,
    Event,
    EventGeolocator,
)
from app.models.user import User
from app.schemas.approval import ApprovalList, ApprovalRead
from app.schemas.user import AuthorRef
from app.services import notifications
from app.services.audit import log_admin_event
from app.services.event_filters import (
    ever_credited_ids,
    owner_username_matches,
)
from app.services.events.errors import VersionMismatchError
from app.services.row_locks import lock_live_event, lock_row


class ApprovalError(CodedError):
    """An approval write the rules refuse, with a stable ``code``."""

    code: str


class EventNotApprovableError(ApprovalError):
    code = "invalid_state"
    status_code = 409


class GeolocatorCannotApproveError(ApprovalError):
    code = "geolocator_cannot_approve"
    status_code = 403


class AlreadyApprovedError(ApprovalError):
    code = "already_approved"
    status_code = 409


class ApprovalNotFoundError(ApprovalError):
    # Mirrored by the frontend's components/event/Approvals.deleteErrorMessage; change both.
    code = "approval_not_found"
    status_code = 404


def is_geolocator(db: Session, *, geo: Event, user_id: uuid.UUID) -> bool:
    """Whether ``user_id`` is credited on ``geo``: its owner or an accepted co-geolocator."""
    credit = db.get(EventGeolocator, (geo.id, user_id))
    return geo.owner_id == user_id or (credit is not None and credit.state == "active")


def ever_credited(db: Session, *, geo: Event, user_id: uuid.UUID) -> bool:
    """Whether ``user_id`` is in :func:`services.event_filters.ever_credited_ids` for ``geo``."""
    return user_id in db.scalars(ever_credited_ids(geo.id)).all()


def may_approve(db: Session, *, geo: Event, user: User | None) -> bool:
    """Whether ``user`` may approve ``geo``: signed in, the event published, and never credited
    on it. ``approve`` also checks the version and an earlier review of it."""
    return (
        user is not None
        and geo.status == STATUS_GEOLOCATED
        and not ever_credited(db, geo=geo, user_id=user.id)
    )


def may_request_approval(db: Session, *, geo: Event, user: User | None) -> bool:
    """Whether ``user`` may request approval on ``geo``: active geolocator on a published event."""
    return (
        user is not None
        and geo.status == STATUS_GEOLOCATED
        and is_geolocator(db, geo=geo, user_id=user.id)
    )


def build_list(
    db: Session, *, geo: Event, rows: list[EventApproval], user: User | None
) -> ApprovalList:
    """Serialize ``rows`` with server-computed viewer capabilities."""
    can_approve = may_approve(db, geo=geo, user=user)
    return ApprovalList(
        items=[build_read(row) for row in rows],
        viewer_can_approve=can_approve,
        viewer_can_request_approval=may_request_approval(db, geo=geo, user=user),
    )


def approved_reviewer_ids(geo: Event) -> Select[tuple[uuid.UUID]]:
    """The analysts who approved the live version of ``geo``."""
    return select(EventApproval.reviewer_id).where(
        EventApproval.event_id == geo.id,
        EventApproval.version_no == geo.version_no,
    )


def build_read(row: EventApproval) -> ApprovalRead:
    """``current`` holds while the approval covers the live version of a published event: a
    closed event keeps its approvals readable, none of them current."""
    return ApprovalRead(
        id=row.id,
        version_no=row.version_no,
        reviewer=AuthorRef.model_validate(row.reviewer),
        created_at=row.created_at,
        current=row.version_no == row.event.version_no and row.event.status == STATUS_GEOLOCATED,
    )


# One read returns at most this many reviews: far past any event's reviewers on one version,
# while bounding the read of an event approved over many versions.
MAX_APPROVALS_LISTED = 500


def list_approvals(
    db: Session, *, geo: Event, version_no: int | None, reviewer: str | None
) -> list[EventApproval]:
    """The reviews of ``geo``, by version then oldest first.

    ``version_no`` keeps one version and ``reviewer`` one analyst's reviews (by username);
    either may be omitted. A soft-deleted analyst's review is left out, as a soft-deleted
    geolocator is. Past ``MAX_APPROVALS_LISTED`` the newest stay, so a read of every version
    keeps the live version's.
    """
    query = (
        db.query(EventApproval)
        .join(User, User.id == EventApproval.reviewer_id)
        .options(joinedload(EventApproval.reviewer))
        .filter(EventApproval.event_id == geo.id, User.deleted_at.is_(None))
    )
    if version_no is not None:
        query = query.filter(EventApproval.version_no == version_no)
    if reviewer is not None:
        query = query.filter(owner_username_matches(reviewer))
    newest = (
        query.order_by(
            EventApproval.version_no.desc(),
            EventApproval.created_at.desc(),
            EventApproval.id.desc(),
        )
        .limit(MAX_APPROVALS_LISTED)
        .all()
    )
    return newest[::-1]


def approve(
    db: Session,
    *,
    event_id: uuid.UUID,
    reviewer: User,
    version_no: int,
) -> EventApproval:
    """Approve the live version of ``event_id`` as ``reviewer``. Resolve the approval requests
    ``reviewer`` received for the event, and notify the owner and those requesters."""
    geo = lock_live_event(db, event_id)
    if geo.status != STATUS_GEOLOCATED:
        raise EventNotApprovableError("Only a published geolocation can be approved")
    if ever_credited(db, geo=geo, user_id=reviewer.id):
        raise GeolocatorCannotApproveError(
            "A geolocator of this event, current or former, cannot approve it"
        )
    if version_no != geo.version_no:
        raise VersionMismatchError(
            f"This event is at version {geo.version_no}; reload it before approving"
        )
    mine = db.query(EventApproval).filter(
        EventApproval.event_id == geo.id,
        EventApproval.version_no == version_no,
        EventApproval.reviewer_id == reviewer.id,
    )
    if mine.first() is not None:
        raise AlreadyApprovedError("You already approved this version")
    row = EventApproval(
        event_id=geo.id,
        version_no=version_no,
        reviewer_id=reviewer.id,
    )
    db.add(row)
    db.flush()
    approval_id = row.id
    requester_ids = db.scalars(
        update(ApprovalRequest)
        .where(
            ApprovalRequest.event_id == geo.id,
            ApprovalRequest.target_user_id == reviewer.id,
            ApprovalRequest.status == "open",
        )
        .values(status="approved", resolved_at=datetime.now(UTC))
        .returning(ApprovalRequest.requester_id)
    ).all()
    notifications.notify_approval_received(db, event=geo, approval=row, requester_ids=requester_ids)
    db.commit()
    return (
        db.query(EventApproval)
        .options(
            joinedload(EventApproval.reviewer),
            joinedload(EventApproval.event),
        )
        .filter(EventApproval.id == approval_id)
        .one()
    )


def delete_as_admin(db: Session, *, approval_id: uuid.UUID, actor: User) -> None:
    """Delete one approval as a site admin and write an ``audit_log`` row. The notifications
    that reported it go with it. 404 ``approval_not_found`` for an unknown id. The caller checks
    that ``actor`` is a site admin."""
    event_id = db.scalar(select(EventApproval.event_id).where(EventApproval.id == approval_id))
    if event_id is None:
        raise ApprovalNotFoundError("No such approval")
    if lock_row(db, Event, Event.id == event_id).first() is None:
        raise ApprovalNotFoundError("No such approval")
    row = db.get(EventApproval, approval_id)
    if row is None:
        raise ApprovalNotFoundError("No such approval")
    log_admin_event(
        db,
        actor_id=actor.id,
        action=ACTION_APPROVAL_DELETED,
        target={
            "event_id": str(row.event_id),
            "approval_id": str(row.id),
            "reviewer_id": str(row.reviewer_id),
            "version_no": row.version_no,
        },
    )
    db.delete(row)
    db.commit()

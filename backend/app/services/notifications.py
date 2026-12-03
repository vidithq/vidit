"""Stored notifications: emitting a row, the feed, and per-row read state.

An emitter adds its row to the caller's session and never commits, so the row
lands in the transaction of the action it reports. When the recipient's email
switch for the kind is on, a ``notification_deliveries`` row joins it for the worker to send. An actor who queued
``settings.notification_email_daily_cap_per_actor`` emails of the kinds they send straight at
someone (:data:`ACTOR_CAPPED_KINDS`) in the trailing day queues no more of them: the row still
reaches the feed. Reads hide a
row whose event or source is soft-deleted or taken down, or whose actor is soft-deleted or
deactivated, whenever that happened.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Query, Session, aliased, contains_eager, joinedload

from app.config import settings
from app.errors import CodedError
from app.models.approval import EventApproval
from app.models.approval_request import ApprovalRequest, ApprovalRequestStatus
from app.models.event import (
    Event,
)
from app.models.notification import (
    Notification,
    NotificationDelivery,
    NotificationKind,
)
from app.models.organization import OrganizationMember
from app.models.source import EventSource, Source
from app.models.user import User
from app.models.user_preferences import UserPreferences
from app.schemas.notification import (
    ApprovalRequestOutcome,
    NotificationEventRef,
    NotificationRead,
    NotificationSourceRef,
)
from app.schemas.organization import OrganizationRef
from app.schemas.user import AuthorRef
from app.services.event_filters import ever_credited_ids, published_events, visible_events
from app.services.pagination import keyset_before
from app.services.preferences import effective_email
from app.services.row_locks import lock_row

_Actor = aliased(User)

ACTOR_EMAIL_WINDOW = timedelta(hours=24)
# An invitation withdrawn and sent again inside this window raises no second notification: the
# first row in the feed offers the answer again while the invitation is pending.
REINVITE_QUIET_PERIOD = timedelta(days=7)


# The kinds an analyst sends straight at another analyst, whose emails the per-actor cap counts
# and limits. Fan-out an action sets off for everyone concerned (a new version's re-approval
# requests, an approval's notices) is neither counted nor capped.
ACTOR_CAPPED_KINDS: frozenset[NotificationKind] = frozenset(
    {"co_geolocator_invite", "organization_invite", "approval_request_received"}
)


@dataclass(frozen=True)
class NotificationTarget:
    recipient_id: uuid.UUID
    event_id: uuid.UUID | None = None
    organization_id: uuid.UUID | None = None
    source_id: uuid.UUID | None = None


def _actor_email_queued_count(db: Session, actor_id: uuid.UUID) -> int:
    queued = (
        db.query(func.count(NotificationDelivery.id))
        .join(Notification, NotificationDelivery.notification_id == Notification.id)
        .filter(
            Notification.actor_id == actor_id,
            Notification.kind.in_(ACTOR_CAPPED_KINDS),
            NotificationDelivery.created_at >= datetime.now(UTC) - ACTOR_EMAIL_WINDOW,
        )
        .scalar()
    )
    return int(queued or 0)


def emit_many(
    db: Session,
    *,
    kind: NotificationKind,
    targets: Sequence[NotificationTarget],
    actor_id: uuid.UUID | None = None,
    organization_name: str | None = None,
    approval: EventApproval | None = None,
    source_version_no: int | None = None,
) -> None:
    """Stage ``Notification`` and eligible ``NotificationDelivery`` rows in batched queries."""
    kept = [t for t in targets if t.recipient_id != actor_id]
    if not kept:
        return
    recipient_ids = sorted({t.recipient_id for t in kept})
    live_ids = set(db.scalars(select(User.id).where(User.id.in_(recipient_ids), User.is_live)))
    live_targets = [t for t in kept if t.recipient_id in live_ids]
    if not live_targets:
        return
    rows = [
        Notification(
            user_id=target.recipient_id,
            kind=kind,
            actor_id=actor_id,
            event_id=target.event_id,
            organization_id=target.organization_id,
            source_id=target.source_id,
            source_version_no=source_version_no,
            organization_name=organization_name,
            approval=approval,
        )
        for target in live_targets
    ]
    db.add_all(rows)

    prefs_by_user = {
        pref.user_id: pref
        for pref in db.scalars(
            select(UserPreferences).where(UserPreferences.user_id.in_(sorted(live_ids)))
        )
    }
    remaining: int | None = None
    if actor_id is not None and kind in ACTOR_CAPPED_KINDS:
        queued = _actor_email_queued_count(db, actor_id)
        remaining = max(0, settings.notification_email_daily_cap_per_actor - queued)

    deliveries: list[NotificationDelivery] = []
    for target, row in zip(live_targets, rows, strict=True):
        if not effective_email(prefs_by_user.get(target.recipient_id), kind):
            continue
        if remaining is not None:
            if remaining <= 0:
                continue
            remaining -= 1
        deliveries.append(NotificationDelivery(notification=row))
    if deliveries:
        db.add_all(deliveries)


def emit(
    db: Session,
    *,
    recipient_id: uuid.UUID,
    kind: NotificationKind,
    actor_id: uuid.UUID | None = None,
    event_id: uuid.UUID | None = None,
    organization_id: uuid.UUID | None = None,
    organization_name: str | None = None,
    approval: EventApproval | None = None,
) -> None:
    emit_many(
        db,
        kind=kind,
        targets=[
            NotificationTarget(
                recipient_id=recipient_id,
                event_id=event_id,
                organization_id=organization_id,
            )
        ],
        actor_id=actor_id,
        organization_name=organization_name,
        approval=approval,
    )


def notify_request_fulfilled(db: Session, *, event: Event, fulfiller: User) -> None:
    """Tell the analyst who opened ``event`` that ``fulfiller`` answered it.

    Silent on a self-fulfilment and on a request whose opener was erased.
    """
    if event.requested_by_id is None:
        return
    emit(
        db,
        recipient_id=event.requested_by_id,
        kind="request_fulfilled",
        actor_id=fulfiller.id,
        event_id=event.id,
    )


def notify_new_follower(db: Session, *, follower_id: uuid.UUID, followed_id: uuid.UUID) -> None:
    """Tell ``followed_id`` that ``follower_id`` follows them.

    One row per follower: an unfollow and re-follow does not notify again.
    """
    seen = (
        db.query(Notification.id)
        .filter(
            Notification.user_id == followed_id,
            Notification.kind == "new_follower",
            Notification.actor_id == follower_id,
        )
        .first()
    )
    if seen is None:
        emit(db, recipient_id=followed_id, kind="new_follower", actor_id=follower_id)


def notify_co_geolocator_invite(db: Session, *, event: Event, invitee_id: uuid.UUID) -> None:
    """Tell ``invitee_id`` that the owner of ``event`` invites them to share its credit.

    Silent when an invitation to the same event reached them within
    :data:`REINVITE_QUIET_PERIOD`, so a withdraw and invite loop sends one notification.
    """
    recent = (
        db.query(Notification.id)
        .filter(
            Notification.user_id == invitee_id,
            Notification.kind == "co_geolocator_invite",
            Notification.event_id == event.id,
            Notification.created_at >= datetime.now(UTC) - REINVITE_QUIET_PERIOD,
        )
        .first()
    )
    if recent is not None:
        return
    emit(
        db,
        recipient_id=invitee_id,
        kind="co_geolocator_invite",
        actor_id=event.owner_id,
        event_id=event.id,
    )


def notify_co_geolocator_removed(db: Session, *, event: Event, removed_id: uuid.UUID) -> None:
    """Tell ``removed_id`` that the owner of ``event`` took their credit off it."""
    emit(
        db,
        recipient_id=removed_id,
        kind="co_geolocator_removed",
        actor_id=event.owner_id,
        event_id=event.id,
    )


def notify_ownership_transferred(db: Session, *, event: Event, heir_id: uuid.UUID) -> None:
    """Tell ``heir_id`` that ``event`` is now theirs because its owner's account was erased.

    No actor: the row must not name the erased analyst.
    """
    emit(db, recipient_id=heir_id, kind="ownership_transferred", event_id=event.id)


def notify_organization_invite_accepted(
    db: Session, *, invite: OrganizationMember, member_id: uuid.UUID
) -> None:
    """Tell the org manager who sent ``invite`` that it was accepted.

    Silent when that org manager's account is gone. A decline notifies nobody.
    """
    if invite.invited_by_id is None:
        return
    emit(
        db,
        recipient_id=invite.invited_by_id,
        kind="organization_invite_accepted",
        actor_id=member_id,
        organization_id=invite.organization_id,
    )


def notify_organization_approval_removed(
    db: Session, *, organization_name: str, events: Collection[tuple[uuid.UUID, uuid.UUID]]
) -> None:
    """Tell the owner of each event in ``events`` (``(event_id, owner_id)`` pairs, one per
    event) that the approval ``organization_name`` gave it went with the organization.

    Names no actor: a site admin deleted the organization, and the row keeps its name, since
    the organization row is gone.
    """
    emit_many(
        db,
        kind="organization_approval_removed",
        targets=[
            NotificationTarget(recipient_id=owner_id, event_id=event_id)
            for event_id, owner_id in events
        ],
        organization_name=organization_name,
    )


def notify_approval_received(
    db: Session,
    *,
    event: Event,
    approval: EventApproval,
    requester_ids: Collection[uuid.UUID] = (),
) -> None:
    """Tell the owner of ``event``, and every geolocator whose approval request the approval
    resolved (``requester_ids``), that ``approval``'s reviewer approved its live version, for its
    organization when set. Each row points at ``approval`` and goes when it is deleted."""
    emit_many(
        db,
        kind="approval_received",
        targets=[
            NotificationTarget(
                recipient_id=recipient_id,
                event_id=event.id,
                organization_id=approval.organization_id,
            )
            for recipient_id in {event.owner_id, *requester_ids}
        ],
        actor_id=approval.reviewer_id,
        approval=approval,
    )


def notify_approval_request_received(
    db: Session,
    *,
    event: Event,
    requester_id: uuid.UUID,
    recipient_ids: Collection[uuid.UUID],
    organization_id: uuid.UUID | None = None,
) -> None:
    """Tell the target that ``requester_id`` asks them to approve ``event``: one analyst, or the
    members of ``organization_id`` who never held credit on it."""
    credited = (
        set(db.scalars(ever_credited_ids(event.id))) if organization_id is not None else set()
    )
    emit_many(
        db,
        kind="approval_request_received",
        targets=[
            NotificationTarget(
                recipient_id=recipient_id,
                event_id=event.id,
                organization_id=organization_id,
            )
            for recipient_id in set(recipient_ids) - credited
        ],
        actor_id=requester_id,
    )


def notify_approval_request_declined(
    db: Session,
    *,
    event: Event,
    requester_id: uuid.UUID,
    target_id: uuid.UUID,
    organization_id: uuid.UUID | None = None,
) -> None:
    """Tell ``requester_id`` that ``target_id`` declined to approve ``event``, for
    ``organization_id`` when set."""
    emit(
        db,
        recipient_id=requester_id,
        kind="approval_request_declined",
        actor_id=target_id,
        event_id=event.id,
        organization_id=organization_id,
    )


def notify_re_approve_requested(
    db: Session, *, event: Event, editor_id: uuid.UUID, superseded_version: int
) -> None:
    """Ask every analyst whose own approval of ``superseded_version`` stood to review the new
    one, and every live member outside the event's current and former geolocators of an
    organization whose approval of it stood.
    """
    approvals = (
        db.execute(
            select(EventApproval.reviewer_id, EventApproval.organization_id).where(
                EventApproval.event_id == event.id,
                EventApproval.version_no == superseded_version,
            )
        )
        .tuples()
        .all()
    )
    if not approvals:
        return
    org_ids = {org_id for _reviewer_id, org_id in approvals if org_id is not None}
    members_by_org: dict[uuid.UUID, list[uuid.UUID]] = {}
    if org_ids:
        for member_id, org_id in db.execute(
            select(OrganizationMember.user_id, OrganizationMember.organization_id)
            .join(User, User.id == OrganizationMember.user_id)
            .where(
                OrganizationMember.organization_id.in_(org_ids),
                OrganizationMember.state == "active",
                User.is_live,
            )
        ).tuples():
            members_by_org.setdefault(org_id, []).append(member_id)
    credited = set(db.scalars(ever_credited_ids(event.id)))
    targets: list[NotificationTarget] = []
    for reviewer_id, organization_id in approvals:
        if organization_id is None:
            assert reviewer_id is not None  # ck_event_approvals_reviewer
            targets.append(NotificationTarget(recipient_id=reviewer_id, event_id=event.id))
        else:
            for member_id in members_by_org.get(organization_id, ()):
                if member_id not in credited:
                    targets.append(
                        NotificationTarget(
                            recipient_id=member_id,
                            event_id=event.id,
                            organization_id=organization_id,
                        )
                    )
    emit_many(db, kind="re_approve_requested", targets=targets, actor_id=editor_id)


def notify_source_version_published(db: Session, *, head: Source, actor_id: uuid.UUID) -> None:
    """Tell each analyst whose published event cites an earlier version of ``head`` that
    ``actor_id`` published its version ``head.version_no``: one row per analyst, however many
    of their events cite it."""
    owner_ids = db.scalars(
        select(Event.owner_id)
        .join(EventSource, EventSource.event_id == Event.id)
        .join(Source, Source.id == EventSource.source_id)
        .where(Source.head_id == head.id, published_events(), *visible_events())
        .distinct()
    ).all()
    emit_many(
        db,
        kind="source_version_published",
        targets=[
            NotificationTarget(recipient_id=owner_id, source_id=head.id)
            for owner_id in sorted(owner_ids)
        ],
        actor_id=actor_id,
        source_version_no=head.version_no,
    )


def _visible_rows(db: Session, user: User) -> Query[Notification]:
    """``user``'s rows whose event, source and actor a reader may still see: the actor is
    neither soft-deleted nor deactivated, the rule the drain applies to the recipient."""
    return (
        db.query(Notification)
        .outerjoin(Event, Notification.event_id == Event.id)
        .outerjoin(Source, Notification.source_id == Source.id)
        .outerjoin(_Actor, Notification.actor_id == _Actor.id)
        .filter(
            Notification.user_id == user.id,
            or_(Notification.event_id.is_(None), and_(*visible_events())),
            or_(
                Notification.source_id.is_(None),
                and_(Source.deleted_at.is_(None), Source.hidden_at.is_(None)),
            ),
            or_(
                Notification.actor_id.is_(None),
                and_(_Actor.deleted_at.is_(None), _Actor.is_active.is_(True)),
            ),
        )
    )


def is_visible(db: Session, *, notification_id: uuid.UUID, user: User) -> bool:
    """Whether ``user``'s row ``notification_id`` still passes the feed filter."""
    return _visible_rows(db, user).filter(Notification.id == notification_id).first() is not None


def list_feed(
    db: Session,
    *,
    user: User,
    limit: int,
    cursor: tuple[datetime, uuid.UUID] | None,
) -> list[Notification]:
    """One window of the feed, newest first, over-fetched by one row for
    ``pagination.paged``."""
    query = _visible_rows(db, user).options(
        contains_eager(Notification.event),
        contains_eager(Notification.source),
        contains_eager(Notification.actor.of_type(_Actor)),
        joinedload(Notification.organization),
    )
    if cursor is not None:
        query = query.filter(keyset_before((Notification.created_at, Notification.id), cursor))
    return (
        query.order_by(Notification.created_at.desc(), Notification.id.desc())
        .limit(limit + 1)
        .all()
    )


def _newest_rows(
    db: Session, *, user: User, kind: NotificationKind, rows: list[Notification], by: tuple
) -> set[uuid.UUID]:
    """The ids of ``user``'s newest ``kind`` row per key ``by``, over the whole feed, for the
    events ``rows`` name. Only the newest row of a key answers: an older one stands for a request
    already answered."""
    event_ids = {r.event_id for r in rows if r.kind == kind and r.event_id}
    if not event_ids:
        return set()
    return set(
        db.scalars(
            select(Notification.id)
            .where(
                Notification.user_id == user.id,
                Notification.kind == kind,
                Notification.event_id.in_(event_ids),
            )
            .order_by(*by, Notification.created_at.desc(), Notification.id.desc())
            .distinct(*by)
        )
    )


# An approval request's key in the feed: the event, the requester, and the organization it targets
# (None for one addressed to the reader). There is one open request per requester, target and
# event.
RequestKey = tuple[uuid.UUID, uuid.UUID, uuid.UUID | None]


def answered_approval_requests(
    db: Session, *, user: User, rows: list[Notification]
) -> dict[uuid.UUID, ApprovalRequestOutcome]:
    """The outcome, ``approved`` or ``declined``, of the request behind each of ``rows``'
    ``approval_request_received`` rows, by notification id. Only the newest row of a key carries
    it, read off the newest request of that key; an older row stands for an earlier request."""
    received = [r for r in rows if r.kind == "approval_request_received" and r.event_id]
    if not received:
        return {}
    org_ids = {r.organization_id for r in received if r.organization_id is not None}
    latest: dict[RequestKey, ApprovalRequestStatus] = {}
    for event_id, requester_id, org_id, status in db.execute(
        select(
            ApprovalRequest.event_id,
            ApprovalRequest.requester_id,
            ApprovalRequest.target_organization_id,
            ApprovalRequest.status,
        )
        .where(
            or_(
                ApprovalRequest.target_user_id == user.id,
                ApprovalRequest.target_organization_id.in_(org_ids),
            ),
            ApprovalRequest.event_id.in_({r.event_id for r in received}),
        )
        .order_by(ApprovalRequest.created_at, ApprovalRequest.id)
    ).tuples():
        latest[(event_id, requester_id, org_id)] = status
    newest = _newest_rows(
        db,
        user=user,
        kind="approval_request_received",
        rows=received,
        by=(Notification.event_id, Notification.actor_id, Notification.organization_id),
    )
    answered: dict[uuid.UUID, ApprovalRequestOutcome] = {}
    for r in received:
        if r.id not in newest or r.event_id is None or r.actor_id is None:
            continue
        outcome = latest.get((r.event_id, r.actor_id, r.organization_id))
        if outcome == "approved" or outcome == "declined":
            answered[r.id] = outcome
    return answered


def build_read(
    row: Notification, *, answered: dict[uuid.UUID, ApprovalRequestOutcome]
) -> NotificationRead:
    return NotificationRead(
        id=row.id,
        kind=row.kind,
        created_at=row.created_at,
        actor=AuthorRef.model_validate(row.actor) if row.actor is not None else None,
        event=NotificationEventRef.model_validate(row.event) if row.event is not None else None,
        source=(
            NotificationSourceRef(
                id=row.source.id, title=row.source.title, version_no=row.source_version_no
            )
            if row.source is not None and row.source_version_no is not None
            else None
        ),
        organization=(
            OrganizationRef.model_validate(row.organization)
            if row.organization is not None
            else None
        ),
        organization_name=row.organization_name,
        read_at=row.read_at,
        approval_request_status=answered.get(row.id),
    )


def unread_count(db: Session, *, user: User) -> int:
    return (
        _visible_rows(db, user)
        .filter(Notification.read_at.is_(None))
        .with_entities(func.count(Notification.id))
        .scalar()
        or 0
    )


class NotificationNotFoundError(CodedError):
    code = "notification_not_found"
    status_code = 404


def delete(db: Session, *, user: User, notification_id: uuid.UUID) -> None:
    """Delete one row ``user`` owns; raise 404 when no such row is theirs. Its deliveries that
    never left go with it; a row that may have reached the provider stays, its ``notification_id``
    set NULL, so the daily email cap keeps counting it."""
    owned = lock_row(
        db,
        Notification,
        Notification.id == notification_id,
        Notification.user_id == user.id,
    ).first()
    if owned is None:
        raise NotificationNotFoundError("Notification not found")
    db.query(NotificationDelivery).filter(
        NotificationDelivery.notification_id == notification_id,
        NotificationDelivery.status.in_(("queued", "skipped")),
    ).delete(synchronize_session=False)
    db.query(Notification).filter(Notification.id == notification_id).delete(
        synchronize_session=False
    )
    db.commit()


def mark_read(db: Session, *, user: User, ids: list[uuid.UUID]) -> None:
    """Stamp ``read_at`` on the listed rows ``user`` owns. Another analyst's id
    and an already-read row are left as they are."""
    db.query(Notification).filter(
        Notification.id.in_(ids),
        Notification.user_id == user.id,
        Notification.read_at.is_(None),
    ).update({Notification.read_at: datetime.now(UTC)}, synchronize_session=False)
    db.commit()

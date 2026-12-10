"""Approval requests: a geolocator of a published event asks an analyst to review it.

The requester is one of the event's geolocators (its owner or an accepted co-geolocator). The
target must be able to approve the event, so a current or former geolocator of it cannot be
asked. The target's ``approval_request_audience`` decides who may ask: analysts they follow
(the default), everyone, or nobody. A request is open until the target approves the event,
any version (``approvals.approve`` resolves it), or declines it.

There is one open request per requester, target and event, a declined request is not sent
again for :data:`DECLINE_COOLDOWN`, and a requester sends at most
``settings.approval_request_daily_cap`` requests in a trailing 24 hours. Every write locks the event
row first, as approvals do, so a request, its decline and an approval serialize.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, Select, and_, exists, func, or_, select
from sqlalchemy.orm import Session, aliased, joinedload

from app.config import settings
from app.errors import CodedError
from app.models.approval import EventApproval
from app.models.approval_request import ApprovalRequest
from app.models.event import STATUS_GEOLOCATED, Event
from app.models.follow import Follow
from app.models.user import User
from app.models.user_preferences import (
    APPROVAL_REQUEST_AUDIENCE_DEFAULT,
    UserPreferences,
)
from app.schemas.approval_request import (
    ApprovalRequestRead,
    ApprovalRequestTargetList,
)
from app.schemas.user import AuthorRef
from app.services import notifications
from app.services.approvals import (
    AlreadyApprovedError,
    approved_reviewer_ids,
    ever_credited,
    is_geolocator,
)
from app.services.event_filters import (
    ever_credited_ids,
    owner_username_matches,
)
from app.services.row_locks import lock_live_event
from app.services.users import UserNotFoundError

MAX_TARGET_SUGGESTIONS = 20
# After a decline, the same requester waits this long before asking the same target about the
# same event again.
DECLINE_COOLDOWN = timedelta(days=7)


class ApprovalRequestError(CodedError):
    """An approval request write the rules refuse, with a stable ``code``."""

    code: str


class EventNotReviewableError(ApprovalRequestError):
    code = "invalid_state"
    status_code = 409


class NotAGeolocatorError(ApprovalRequestError):
    code = "not_a_geolocator"
    status_code = 403


class TargetIsGeolocatorError(ApprovalRequestError):
    code = "target_is_geolocator"
    status_code = 403


class RequestsNotAcceptedError(ApprovalRequestError):
    code = "requests_not_accepted"
    status_code = 403


class AlreadyRequestedError(ApprovalRequestError):
    code = "already_requested"
    status_code = 409


class RecentlyDeclinedError(ApprovalRequestError):
    code = "recently_declined"
    status_code = 409


class DailyCapReachedError(ApprovalRequestError):
    code = "daily_cap_reached"
    status_code = 429


class ApprovalRequestNotFoundError(ApprovalRequestError):
    code = "approval_request_not_found"
    status_code = 404


class AlreadyResolvedError(ApprovalRequestError):
    code = "already_resolved"
    status_code = 409


# One answer for every audience that refuses, so a refusal never tells the requester which rule
# the target chose.
REFUSAL_MESSAGE = "This analyst does not take approval requests from you"
_DECLINED_MESSAGE = "They declined your request for this event less than 7 days ago"

_Requester = aliased(User)
_Target = aliased(User)


def _audience() -> ColumnElement[str]:
    """The ``approval_request_audience`` of the analyst in scope (``User``), its default when the
    analyst has no preferences row."""
    stored = (
        select(UserPreferences.approval_request_audience)
        .where(UserPreferences.user_id == User.id)
        .scalar_subquery()
    )
    return func.coalesce(stored, APPROVAL_REQUEST_AUDIENCE_DEFAULT)


def _follows(requester_id: uuid.UUID) -> ColumnElement[bool]:
    """The analyst in scope (``User``) follows ``requester_id``."""
    return exists().where(Follow.follower_id == User.id, Follow.followed_id == requester_id)


def accepts_requests_from(requester_id: uuid.UUID) -> ColumnElement[bool]:
    """The predicate for an analyst (``User``) whose audience admits ``requester_id``."""
    audience = _audience()
    return or_(audience == "everyone", and_(audience == "following", _follows(requester_id)))


def _suggested_analyst(requester_id: uuid.UUID, q: str) -> ColumnElement[bool]:
    """The analysts (``User``) the picker suggests to ``requester_id``: those who follow them and
    take requests, and the one whose username is ``q``, whatever their audience. Listing an
    ``everyone`` analyst who does not follow the requester would reveal their setting."""
    return or_(
        and_(_audience() != "nobody", _follows(requester_id)),
        func.lower(User.username) == q.lower(),
    )


def _require_requester(db: Session, *, geo: Event, requester: User) -> None:
    if geo.status != STATUS_GEOLOCATED:
        raise EventNotReviewableError("Only a published geolocation can be reviewed")
    if not is_geolocator(db, geo=geo, user_id=requester.id):
        raise NotAGeolocatorError("Only a geolocator of this event can request approval")


def build_read(row: ApprovalRequest) -> ApprovalRequestRead:
    return ApprovalRequestRead.model_validate(row)


def _open_query(db: Session):
    """Open requests whose requester and target are live."""
    return (
        db.query(ApprovalRequest)
        .join(_Requester, _Requester.id == ApprovalRequest.requester_id)
        .join(_Target, _Target.id == ApprovalRequest.target_user_id)
        .options(
            joinedload(ApprovalRequest.requester),
            joinedload(ApprovalRequest.target_user),
        )
        .filter(
            ApprovalRequest.status == "open",
            _Requester.deleted_at.is_(None),
            _Target.deleted_at.is_(None),
        )
    )


def list_open(db: Session, *, geo: Event, viewer: User) -> list[ApprovalRequest]:
    """The open requests on ``geo`` that ``viewer`` may see, oldest first.

    A geolocator sees every one; anyone else sees those addressed to them. A request whose
    requester or target is soft-deleted is left out.
    """
    query = _open_query(db).filter(ApprovalRequest.event_id == geo.id)
    if not is_geolocator(db, geo=geo, user_id=viewer.id):
        query = query.filter(ApprovalRequest.target_user_id == viewer.id)
    return query.order_by(ApprovalRequest.created_at, ApprovalRequest.id).all()


def _sent(
    geo: Event, requester: User, to: ColumnElement[bool], *, declined: bool = False
) -> ColumnElement[bool]:
    """``requester`` holds an open request about ``geo`` to the target ``to`` matches, or with
    ``declined``, that target declined one within :data:`DECLINE_COOLDOWN`. ``to`` compares a
    target column with a value, or with the correlated row in scope."""
    state = (
        and_(
            ApprovalRequest.status == "declined",
            ApprovalRequest.resolved_at >= datetime.now(UTC) - DECLINE_COOLDOWN,
        )
        if declined
        else ApprovalRequest.status == "open"
    )
    return exists().where(
        ApprovalRequest.event_id == geo.id,
        ApprovalRequest.requester_id == requester.id,
        state,
        to,
    )


def _eligible_analysts(db: Session, *, geo: Event, requester: User, q: str) -> list[User]:
    stmt = select(User).where(
        User.is_live,
        User.id.not_in(ever_credited_ids(geo.id)),
        User.id.not_in(approved_reviewer_ids(geo)),
        ~_sent(geo, requester, ApprovalRequest.target_user_id == User.id),
        ~_sent(geo, requester, ApprovalRequest.target_user_id == User.id, declined=True),
        _suggested_analyst(requester.id, q),
    )
    if q:
        stmt = stmt.where(User.username.icontains(q, autoescape=True)).order_by(
            User.username.istartswith(q, autoescape=True).desc()
        )
    return list(db.scalars(stmt.order_by(User.username).limit(MAX_TARGET_SUGGESTIONS)))


def eligible_targets(
    db: Session, *, geo: Event, requester: User, query: str
) -> ApprovalRequestTargetList:
    """The analysts to suggest to ``requester`` for approval of ``geo``.

    Live, outside the event's current and former geolocators, who have not reviewed the live
    version and hold no open request from ``requester`` on it, and who follow ``requester`` and
    take requests, or whose username is ``query``. ``query`` narrows by a case-insensitive
    substring of the username, prefix matches first. An exact match may still refuse the
    request, so the list never reveals an ``everyone`` audience.
    """
    _require_requester(db, geo=geo, requester=requester)
    exact = query.strip()
    analysts = _eligible_analysts(db, geo=geo, requester=requester, q=exact)
    listed = {u.username.lower() for u in analysts}
    return ApprovalRequestTargetList(
        analysts=[AuthorRef.model_validate(u) for u in analysts],
        refusal=(
            _exact_refusal(db, geo=geo, requester=requester, exact=exact)
            if exact and exact.lower() not in listed
            else None
        ),
    )


def _exact_refusal(db: Session, *, geo: Event, requester: User, exact: str) -> str | None:
    """Why the analyst whose username is ``exact`` cannot be asked. The audience is left out: an
    exact match is listed whatever its audience, so the reason never reveals it."""
    username = db.scalar(
        select(User.username).where(
            func.lower(User.username) == exact.lower(),
            User.is_live,
        )
    )
    try:
        if username is not None:
            _check_analyst_target(
                db, geo=geo, requester=requester, username=username, check_audience=False
            )
    except CodedError as exc:
        return str(exc)
    return None


def _check_daily_cap(db: Session, *, requester: User) -> None:
    # Two requests on different events lock different event rows; this per-requester lock,
    # held to the commit, keeps them from both counting under the cap.
    db.execute(
        select(func.pg_advisory_xact_lock(func.hashtext(f"approval-request-cap:{requester.id}")))
    )
    sent_today = db.scalar(
        select(func.count())
        .select_from(ApprovalRequest)
        .where(
            ApprovalRequest.requester_id == requester.id,
            ApprovalRequest.created_at >= datetime.now(UTC) - timedelta(days=1),
        )
    )
    if (sent_today or 0) >= settings.approval_request_daily_cap:
        raise DailyCapReachedError(
            f"You can send {settings.approval_request_daily_cap} approval requests a day"
        )


def _check_standing(
    db: Session,
    *,
    geo: Event,
    requester: User,
    audience: Select[Any] | None,
    reviewed: Select[Any],
    to: ColumnElement[bool],
) -> None:
    """Standing refusals in order: audience, already reviewed, open request, decline cooldown."""
    if audience is not None and not db.scalar(audience):
        raise RequestsNotAcceptedError(REFUSAL_MESSAGE)
    if db.scalar(select(exists(reviewed))):
        raise AlreadyApprovedError("This analyst already reviewed the live version")
    if db.scalar(select(_sent(geo, requester, to))):
        raise AlreadyRequestedError("You already asked this analyst to approve this event")
    if db.scalar(select(_sent(geo, requester, to, declined=True))):
        raise RecentlyDeclinedError(_DECLINED_MESSAGE)


def _check_analyst_target(
    db: Session, *, geo: Event, requester: User, username: str, check_audience: bool = True
) -> User:
    target = db.query(User).filter(owner_username_matches(username), User.is_live).first()
    if target is None:
        raise UserNotFoundError("No analyst with that username")
    if ever_credited(db, geo=geo, user_id=target.id):
        raise TargetIsGeolocatorError(
            "A geolocator of this event, current or former, cannot review it"
        )
    _check_standing(
        db,
        geo=geo,
        requester=requester,
        audience=(
            select(accepts_requests_from(requester.id))
            .select_from(User)
            .where(User.id == target.id)
            if check_audience
            else None
        ),
        reviewed=approved_reviewer_ids(geo).where(EventApproval.reviewer_id == target.id),
        to=ApprovalRequest.target_user_id == target.id,
    )
    return target


def _reload_request(db: Session, request_id: uuid.UUID) -> ApprovalRequest:
    return (
        db.query(ApprovalRequest)
        .options(
            joinedload(ApprovalRequest.requester),
            joinedload(ApprovalRequest.target_user),
        )
        .filter(ApprovalRequest.id == request_id)
        .one()
    )


def request_approval(
    db: Session,
    *,
    event_id: uuid.UUID,
    requester: User,
    username: str,
) -> ApprovalRequest:
    """Ask the analyst ``username`` to approve the live version of ``event_id``, and notify them."""
    geo = lock_live_event(db, event_id)
    _require_requester(db, geo=geo, requester=requester)
    target_user_id = _check_analyst_target(db, geo=geo, requester=requester, username=username).id
    _check_daily_cap(db, requester=requester)
    row = ApprovalRequest(
        event_id=geo.id,
        version_no=geo.version_no,
        requester_id=requester.id,
        target_user_id=target_user_id,
    )
    db.add(row)
    db.flush()
    request_id = row.id
    notifications.notify_approval_request_received(
        db,
        event=geo,
        requester_id=requester.id,
        recipient_id=target_user_id,
    )
    db.commit()
    return _reload_request(db, request_id)


def decline(
    db: Session, *, event_id: uuid.UUID, request_id: uuid.UUID, user: User
) -> ApprovalRequest:
    """Decline a request addressed to ``user``, and tell the requester."""
    geo = lock_live_event(db, event_id)
    row = (
        db.query(ApprovalRequest)
        .filter(
            ApprovalRequest.id == request_id,
            ApprovalRequest.event_id == geo.id,
            ApprovalRequest.target_user_id == user.id,
        )
        .first()
    )
    if row is None:
        raise ApprovalRequestNotFoundError("No such approval request for you on this event")
    if row.status != "open":
        raise AlreadyResolvedError("This approval request is already resolved")
    row.status = "declined"
    row.resolved_at = datetime.now(UTC)
    notifications.notify_approval_request_declined(
        db,
        event=geo,
        requester_id=row.requester_id,
        target_id=user.id,
    )
    db.commit()
    return _reload_request(db, request_id)

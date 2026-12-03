"""The notification delivery queue: the worker's drain of ``notification_deliveries``.

A row is claimed with ``FOR UPDATE SKIP LOCKED``, set ``running`` and committed
before the provider call, so a crash mid-send leaves it ``running`` and it is
never sent twice. A provider refusal puts it back in ``queued`` for another
try after ``RETRY_AFTER``, up to ``MAX_ATTEMPTS``. Each email claim first
checks the daily caps, which count every row that may have gone out
(:func:`possibly_sent_since`), so notification email never takes the share of the auth
emails, which are sent inline and never wait here.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import astuple, dataclass
from datetime import UTC, datetime, timedelta
from functools import partial

import httpx
from sqlalchemy import ColumnElement, and_, func, or_, select
from sqlalchemy.orm import Session, joinedload

from app.config import settings
from app.models.notification import (
    NOTIFICATION_KIND_LABELS,
    DeliveryOutcome,
    Notification,
    NotificationDelivery,
    NotificationKind,
)
from app.models.user import User
from app.services import email
from app.services.email_layout import Action, app_url
from app.services.notifications import is_visible
from app.services.preferences import email_enabled, email_unsubscribe_token

logger = logging.getLogger(__name__)

CAP_WINDOW = timedelta(hours=24)
MAX_ATTEMPTS = 3
RETRY_AFTER = timedelta(minutes=5)
STALE_RUNNING_AFTER = timedelta(hours=1)
QUEUED_EXPIRES_AFTER = timedelta(hours=48)


def _possibly_sent_since(cutoff: datetime) -> ColumnElement[bool]:
    """The rows that may have reached the provider since ``cutoff``: sent, or claimed and left
    ``running``, or failed stale out of ``running``. A daily cap counts them all, since the
    provider may have counted them too. A row failed by refusals never left."""
    return or_(
        and_(NotificationDelivery.status == "done", NotificationDelivery.sent_at >= cutoff),
        and_(
            NotificationDelivery.status.in_(("running", "failed")),
            NotificationDelivery.attempt_count < MAX_ATTEMPTS,
            NotificationDelivery.claimed_at >= cutoff,
        ),
    )


def _emails_sent_count(db: Session, *, now: datetime) -> int:
    return (
        db.query(func.count(NotificationDelivery.id))
        .filter(_possibly_sent_since(now - CAP_WINDOW))
        .scalar()
        or 0
    )


def _expire(db: Session, *, now: datetime) -> None:
    """Fail the rows left ``running`` past ``STALE_RUNNING_AFTER``: the provider may have taken
    them, so they are never retried. Skip the rows queued past ``QUEUED_EXPIRES_AFTER``."""
    db.query(NotificationDelivery).filter(
        NotificationDelivery.status == "running",
        NotificationDelivery.claimed_at < now - STALE_RUNNING_AFTER,
    ).update({"status": "failed"}, synchronize_session=False)
    db.query(NotificationDelivery).filter(
        NotificationDelivery.status == "queued",
        NotificationDelivery.created_at < now - QUEUED_EXPIRES_AFTER,
    ).update({"status": "skipped"}, synchronize_session=False)
    db.commit()


def _claim_next(db: Session, *, now: datetime) -> NotificationDelivery | None:
    if _emails_sent_count(db, now=now) >= settings.notification_email_daily_cap:
        return None
    capped_users = (
        select(Notification.user_id)
        .join(NotificationDelivery, NotificationDelivery.notification_id == Notification.id)
        .where(_possibly_sent_since(now - CAP_WINDOW))
        .group_by(Notification.user_id)
        .having(func.count() >= settings.notification_email_daily_cap_per_user)
    )
    row = (
        db.query(NotificationDelivery)
        .join(Notification, NotificationDelivery.notification_id == Notification.id)
        .filter(
            Notification.user_id.not_in(capped_users),
            NotificationDelivery.status == "queued",
            or_(
                NotificationDelivery.claimed_at.is_(None),
                NotificationDelivery.claimed_at < now - RETRY_AFTER,
            ),
        )
        .order_by(NotificationDelivery.created_at, NotificationDelivery.id)
        .with_for_update(skip_locked=True, of=NotificationDelivery)
        .first()
    )
    if row is None:
        return None
    # Committed before the provider call, so a crash mid-send never sends twice.
    row.status = "running"
    row.claimed_at = now
    db.commit()
    return (
        db.query(NotificationDelivery)
        .options(
            joinedload(NotificationDelivery.notification).options(
                joinedload(Notification.actor),
                joinedload(Notification.event),
                joinedload(Notification.organization),
                joinedload(Notification.source),
            )
        )
        .filter(NotificationDelivery.id == row.id)
        .one()
    )


@dataclass(frozen=True)
class _Copy:
    """One notification in words. ``title`` is the email subject, ``text`` the email's sentence
    above its ``action`` button, ``path`` the app page the button opens, and ``setting`` the
    kind's label in Settings."""

    title: str
    text: str
    action: str
    path: str
    setting: str


def _event_path(n: Notification) -> str:
    return f"/events/{n.event.id}"


def _organization_name(n: Notification) -> str | None:
    """The organization an approval or approval request row is about, when it names one."""
    return n.organization.name if n.organization is not None else None


# Read only when a template names them: a kind without an actor or an organization never
# touches that relationship.
_FIELDS: dict[str, Callable[[Notification], object]] = {
    "actor": lambda n: n.actor.username,
    "title": lambda n: n.event.title,
    "event_id": lambda n: n.event.id,
    "name": lambda n: n.organization.name,
    "slug": lambda n: n.organization.slug,
    "former": lambda n: n.organization_name or "An organization",
}


class _Fields(dict[str, object]):
    def __init__(self, n: Notification) -> None:
        super().__init__()
        self._n = n

    def __missing__(self, key: str) -> object:
        return _FIELDS[key](self._n)


def _fill(template: _Copy, n: Notification) -> _Copy:
    fields = _Fields(n)
    return _Copy(*(part.format_map(fields) for part in astuple(template)))


_EVENT = "/events/{event_id}"
_ORGANIZATION = "/organizations/{slug}"

# The kinds whose copy does not branch on an organization.
_TEMPLATES: dict[NotificationKind, _Copy] = {
    "request_fulfilled": _Copy(
        title="{actor} geolocated your request",
        text="{actor} answered your request “{title}” with a geolocation.",
        action="View the geolocation",
        path=_EVENT,
        setting=NOTIFICATION_KIND_LABELS["request_fulfilled"],
    ),
    "new_follower": _Copy(
        title="{actor} follows you on Vidit",
        text="{actor} now follows your work on Vidit.",
        action="View their profile",
        path="/profile/{actor}",
        setting=NOTIFICATION_KIND_LABELS["new_follower"],
    ),
    "co_geolocator_invite": _Copy(
        title="{actor} invites you to share a geolocation",
        text="{actor} invites you to be credited as a geolocator of “{title}”. "
        "Accept or decline on the geolocation's page. Editing and closing stay with the owner.",
        action="View the invitation",
        path=_EVENT,
        setting=NOTIFICATION_KIND_LABELS["co_geolocator_invite"],
    ),
    "co_geolocator_removed": _Copy(
        title="{actor} removed you from a geolocation",
        text="{actor} removed you from the geolocators of “{title}”.",
        action="View the geolocation",
        path=_EVENT,
        setting=NOTIFICATION_KIND_LABELS["co_geolocator_removed"],
    ),
    "ownership_transferred": _Copy(
        title="A geolocation you share is now yours",
        text="You now own “{title}”: the account of its previous owner was removed. "
        "You can edit, correct and close it.",
        action="View the geolocation",
        path=_EVENT,
        setting=NOTIFICATION_KIND_LABELS["ownership_transferred"],
    ),
    "organization_invite": _Copy(
        title="{actor} invites you to join {name}",
        text="{actor}, an org manager of {name}, invites you to join the organization on Vidit. "
        "Accept or decline on its page.",
        action="View the invitation",
        path=_ORGANIZATION,
        setting=NOTIFICATION_KIND_LABELS["organization_invite"],
    ),
    "organization_invite_accepted": _Copy(
        title="{actor} joined {name}",
        text="{actor} accepted your invitation and is now a member of {name}.",
        action="View the organization",
        path=_ORGANIZATION,
        setting=NOTIFICATION_KIND_LABELS["organization_invite_accepted"],
    ),
    "organization_manager_inherited": _Copy(
        title="You are now an org manager of {name}",
        text="The account of the last org manager of {name} was removed, and you were its "
        "earliest member, so you are now its org manager. You can invite analysts, "
        "change roles and edit its profile.",
        action="View the organization",
        path=_ORGANIZATION,
        setting=NOTIFICATION_KIND_LABELS["organization_manager_inherited"],
    ),
    "organization_approval_removed": _Copy(
        title="{former} was removed from Vidit",
        text="{former} was removed from Vidit, and its approval of “{title}” "
        "went with it. The event and its other approvals are unchanged.",
        action="View the geolocation",
        path=_EVENT,
        setting=NOTIFICATION_KIND_LABELS["organization_approval_removed"],
    ),
}


def _re_approve_requested(n: Notification) -> _Copy:
    actor, title, org = n.actor.username, n.event.title, _organization_name(n)
    whose = f"{org}'s approval" if org else "Your approval"
    again = f"approve again as {org}" if org else "approve again"
    return _Copy(
        title=f"{actor} saved a new version of a geolocation {org or 'you'} approved",
        text=f"{actor} saved a new version of “{title}”. {whose} covered the version "
        f"before it, so it no longer stands. See what changed and {again}.",
        action="Review the new version",
        path=_event_path(n),
        setting=NOTIFICATION_KIND_LABELS["re_approve_requested"],
    )


def _approval_received(n: Notification) -> _Copy:
    actor, title, org = n.actor.username, n.event.title, _organization_name(n)
    on_behalf = f" for {org}" if org else ""
    return _Copy(
        title=f"{actor} approved your geolocation{on_behalf}",
        text=f"{actor} approved the current version of “{title}”{on_behalf}.",
        action="View the geolocation",
        path=_event_path(n),
        setting=NOTIFICATION_KIND_LABELS["approval_received"],
    )


def _approval_request_received(n: Notification) -> _Copy:
    actor, title, org = n.actor.username, n.event.title, _organization_name(n)
    target = org or "you"
    as_target = f" as {org}" if org else ""
    return _Copy(
        title=f"{actor} asks {target} to approve a geolocation",
        text=f"{actor} asks {target} to approve “{title}”. Approve its current "
        f"version{as_target}, or decline the request, from the geolocation's page.",
        action="Review the geolocation",
        path=_event_path(n),
        setting=NOTIFICATION_KIND_LABELS["approval_request_received"],
    )


def _approval_request_declined(n: Notification) -> _Copy:
    actor, title, org = n.actor.username, n.event.title, _organization_name(n)
    on_behalf = f" for {org}" if org else ""
    return _Copy(
        title=f"{org or actor} declined to approve your geolocation",
        text=f"{actor} declined{on_behalf} your request to approve “{title}”.",
        action="View the geolocation",
        path=_event_path(n),
        setting=NOTIFICATION_KIND_LABELS["approval_request_declined"],
    )


def _source_version_published(n: Notification) -> _Copy:
    actor, title, version = n.actor.username, n.source.title.strip(), n.source_version_no
    named = f" “{title}”" if title else ""
    return _Copy(
        title=f"{actor} published version {version} of a source you cite",
        text=f"{actor} published version {version} of the source{named}. Your published "
        "geolocations that cite it keep the version they cite. To show the new version on one, "
        "open its edit form and use the current version of the source.",
        action="View the source",
        path=f"/sources/{n.source.id}",
        setting=NOTIFICATION_KIND_LABELS["source_version_published"],
    )


# One entry per kind; a kind missing here is skipped.
_COPY: dict[NotificationKind, Callable[[Notification], _Copy]] = {
    **{kind: partial(_fill, template) for kind, template in _TEMPLATES.items()},
    "re_approve_requested": _re_approve_requested,
    "approval_received": _approval_received,
    "approval_request_received": _approval_request_received,
    "approval_request_declined": _approval_request_declined,
    "source_version_published": _source_version_published,
}


def _email_for(n: Notification, to: str) -> email.Email:
    copy = _COPY[n.kind](n)
    return email.notification_email(
        to=to,
        subject=copy.title,
        text=copy.text,
        action=Action(copy.action, app_url(copy.path)),
        setting=copy.setting,
    )


def _send_email(
    row: NotificationDelivery, recipient: User, *, client: httpx.Client | None = None
) -> DeliveryOutcome:
    n = row.notification
    if n.kind not in _COPY:
        logger.warning("notification email %s skipped: no copy for kind %r", row.id, n.kind)
        return "skipped"
    token = email_unsubscribe_token(recipient.id, n.kind)
    message = email.one_click_unsubscribe(
        _email_for(n, recipient.email),
        f"{settings.api_url.rstrip('/')}/notifications/unsubscribe?token={token}",
    )
    try:
        email.send(message, client=client)
    except email.EmailRejectedError as exc:
        logger.warning("notification email %s refused: %s", row.id, exc)
        return "refused"
    except email.EmailSendError as exc:
        logger.warning("notification email %s outcome unknown: %s", row.id, exc)
        return "unknown"
    return "sent"


def _recipient(db: Session, row: NotificationDelivery) -> User | None:
    """The live recipient, or None when the row must be skipped: the recipient
    is soft-deleted or deactivated, the switch is off, or the feed would hide
    the notification."""
    n = row.notification
    if n is None:
        return None
    recipient = db.get(User, n.user_id)
    if (
        recipient is None
        or not recipient.is_live
        or not email_enabled(db, user_id=recipient.id, kind=n.kind)
        or not is_visible(db, notification_id=n.id, user=recipient)
    ):
        return None
    return recipient


def _count_failure(row: NotificationDelivery) -> None:
    row.attempt_count += 1
    row.status = "failed" if row.attempt_count >= MAX_ATTEMPTS else "queued"


def _land(row: NotificationDelivery, outcome: DeliveryOutcome) -> None:
    if outcome == "sent":
        row.status = "done"
        row.sent_at = datetime.now(UTC)
    elif outcome == "skipped":
        row.status = "skipped"
    elif outcome == "refused":
        _count_failure(row)


def deliver(
    db: Session,
    row: NotificationDelivery,
    attempt: Callable[[], DeliveryOutcome],
    *,
    what: str,
) -> None:
    """Run ``attempt`` for a row claimed ``running`` and land its outcome. Any
    other error counts as a refusal, so one bad row never stops a drain, except
    after an outcome that may have reached the recipient: that row stays
    ``running`` and goes stale, so it is never sent twice."""
    row_id = row.id
    outcome: DeliveryOutcome | None = None
    try:
        outcome = attempt()
        _land(row, outcome)
        db.commit()
    except Exception:
        logger.exception("%s %s raised", what, row_id)
        db.rollback()
        if outcome in ("sent", "unknown"):
            return
        fresh = db.get(NotificationDelivery, row_id)
        if fresh is not None:
            _count_failure(fresh)
            db.commit()


def _attempt(
    db: Session, row: NotificationDelivery, *, client: httpx.Client | None = None
) -> DeliveryOutcome:
    recipient = _recipient(db, row)
    return _send_email(row, recipient, client=client) if recipient is not None else "skipped"


def drain(db: Session) -> int:
    """Send every claimable row; return the rows handled."""
    _expire(db, now=datetime.now(UTC))
    first = _claim_next(db, now=datetime.now(UTC))
    if first is None:
        return 0
    handled = 0
    with httpx.Client(timeout=10.0) as client:
        row: NotificationDelivery | None = first
        while row is not None:
            deliver(db, row, partial(_attempt, db, row, client=client), what="notification email")
            handled += 1
            row = _claim_next(db, now=datetime.now(UTC))
    return handled

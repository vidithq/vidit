"""Admin user account lifecycle, event deletion/purge, and detection quality stats."""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.cache import invalidate_points
from app.database import integrity_error_constraint
from app.errors import EventNotFoundError
from app.models.approval import EventApproval
from app.models.archive_import_job import ArchiveImportJob
from app.models.assist_run import AssistRun
from app.models.audit_log import (
    ACTION_ASSIST_QUOTA_RESET,
    ACTION_BLUESKY_HANDLE_CLEARED,
    ACTION_BLUESKY_HANDLE_LINKED,
    ACTION_DRAFT_EVENTS_PURGED,
    ACTION_EVENT_HARD_DELETED,
    ACTION_EVENT_SOFT_DELETED,
    ACTION_FAILED_LOGIN,
    ACTION_INVITE_MINTING_DISABLED,
    ACTION_INVITE_MINTING_ENABLED,
    ACTION_LOGIN,
    ACTION_LOGOUT,
    ACTION_PASSWORD_CHANGED,
    ACTION_PASSWORD_RESET_COMPLETED,
    ACTION_PASSWORD_RESET_REQUESTED,
    ACTION_REGISTER_CONFIRMED,
    ACTION_REGISTER_PENDING,
    ACTION_REGISTER_RESENT,
    ACTION_TERMS_ACCEPTED,
    ACTION_USER_HARD_DELETED,
    ACTION_USER_RESTORED,
    ACTION_USER_SOFT_DELETED,
    ACTION_X_HANDLE_CLEARED,
    ACTION_X_HANDLE_LINKED,
    AuditLog,
)
from app.models.bot_mention import (
    BlueskyBotCursor,
    BlueskyBotMention,
    BotCatchUpCursor,
    BotMention,
)
from app.models.case import Case
from app.models.content_report import ContentReport
from app.models.event import (
    STATUS_CLOSED,
    STATUS_DRAFT,
    STATUS_GEOLOCATED,
    Event,
)
from app.models.invite_code import InviteCode
from app.models.media import Media
from app.models.site import Site
from app.models.source import EVIDENCE_ROLES, EventSource, Source, SourceLink
from app.models.upload import Upload
from app.models.user import User
from app.schemas.admin import (
    AdminActivityDayBucketRead,
    AdminAssistQuotaResetResponse,
    AdminAuditLogRead,
    AdminBotAnalystStatRead,
    AdminDetectionStatsRead,
    AdminEventDeleteResponse,
    AdminEventDeleteSourceRead,
    AdminNamedCountRead,
    AdminOverviewRead,
    AdminPipelineHealthRead,
    AdminPurgeDraftsResponse,
    AdminUserDeleteResponse,
    AdminUserRead,
    AdminUserRestoreResponse,
    AdminUserUpdate,
    SourceOutcome,
)
from app.services import api_tokens, geolocator_credit
from app.services.assist_reads import user_assist_quota_reads, user_daily_quota_counts
from app.services.audit import log_admin_event
from app.services.bluesky_api import resolve_handle_best_effort
from app.services.events.sources import cited_head_ids, delete_orphan_sources, hand_over_citations
from app.services.evidence_intake import (
    StoredObject,
    event_objects,
    sweep_unreferenced,
    unreferenced,
)
from app.services.pagination import keyset_before
from app.services.row_locks import lock_row
from app.services.security import bump_token_version
from app.services.sites.reads import owned_site_objects
from app.services.sources import delete_heads
from app.services.storage import avatar_key_of, sweep_keys
from app.services.uploads import upload_object
from app.services.users import (
    BlueskyHandleConflictError,
    UserNotFoundError,
    XHandleConflictError,
    assert_bluesky_did_free,
    assert_bluesky_handle_free,
    assert_x_handle_free,
)

_EVENT_CLEANUP_LOADS = (
    selectinload(Event.media),
    selectinload(Event.event_sources).joinedload(EventSource.source).selectinload(Source.media),
)


def _purge_events(
    db: Session, events: list[Event], *, keep_sources: bool = False
) -> list[StoredObject]:
    """Collect stored objects of ``events``, delete the events, flush, and purge unused owned
    sources unless ``keep_sources`` is true."""
    objects: list[StoredObject] = []
    source_ids: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
    for geo in events:
        objects.extend(event_objects(db, geo))
        source_ids[geo.owner_id].extend(es.source_id for es in geo.event_sources)
    for geo in events:
        db.delete(geo)
    db.flush()
    if not keep_sources:
        for owner_id, ids in source_ids.items():
            objects.extend(
                delete_orphan_sources(db, ids, owner_id=owner_id, preserve_case_links=False)
            )
    return objects


def _source_outcomes(db: Session, titles: dict[uuid.UUID, str]) -> list[AdminEventDeleteSourceRead]:
    """What became of each head in ``titles`` once the event that cited it is gone."""
    left = set(db.scalars(select(Source.id).where(Source.id.in_(list(titles)))))
    by_event, by_case = cited_head_ids(db, left)

    def outcome(head_id: uuid.UUID) -> SourceOutcome:
        if head_id not in left:
            return "deleted"
        if head_id in by_event:
            return "cited_by_event"
        if head_id in by_case:
            return "cited_by_case"
        return "kept_in_owner_sources"

    return [
        AdminEventDeleteSourceRead(source_id=head_id, title=title, outcome=outcome(head_id))
        for head_id, title in titles.items()
    ]


def search_users(db: Session, *, query: str, limit: int = 20) -> list[User]:
    """``ILIKE`` search across active username or email."""
    cleaned = query.strip()
    if not cleaned:
        return []
    return (
        db.query(User)
        .options(selectinload(User.sponsor))
        .filter(
            User.deleted_at.is_(None),
            or_(
                User.username.icontains(cleaned, autoescape=True),
                User.email.icontains(cleaned, autoescape=True),
            ),
        )
        .order_by(User.username.asc())
        .limit(limit)
        .all()
    )


def update_user(
    db: Session,
    *,
    actor_id: uuid.UUID,
    user_id: uuid.UUID,
    body: AdminUserUpdate,
) -> User:
    """Apply the fields ``body`` sets in one transaction with one audit row per field."""
    user = lock_row(db, User, User.id == user_id).first()
    if user is None or user.deleted_at is not None:
        raise UserNotFoundError("User not found")

    if "x_handle" in body.model_fields_set:
        x_handle = body.x_handle
        if x_handle is not None:
            assert_x_handle_free(db, x_handle, exclude_user_id=user_id)
            action = ACTION_X_HANDLE_LINKED
            target = {"user_id": str(user.id), "x_handle": x_handle}
        else:
            action = ACTION_X_HANDLE_CLEARED
            target = {"user_id": str(user.id)}
        user.x_handle = x_handle
        log_admin_event(db, actor_id=actor_id, action=action, target=target)

    if "bluesky_handle" in body.model_fields_set or "bluesky_did" in body.model_fields_set:
        bsky_handle = (
            body.bluesky_handle
            if "bluesky_handle" in body.model_fields_set
            else user.bluesky_handle
        )
        if bsky_handle is None:
            user.bluesky_handle = None
            user.bluesky_did = None
            log_admin_event(
                db,
                actor_id=actor_id,
                action=ACTION_BLUESKY_HANDLE_CLEARED,
                target={"user_id": str(user.id)},
            )
        else:
            assert_bluesky_handle_free(db, bsky_handle, exclude_user_id=user_id)
            bsky_did = (
                body.bluesky_did
                if "bluesky_did" in body.model_fields_set
                else resolve_handle_best_effort(bsky_handle)
            )
            if bsky_did is not None:
                assert_bluesky_did_free(db, bsky_did, exclude_user_id=user_id)
            user.bluesky_handle = bsky_handle
            user.bluesky_did = bsky_did
            bsky_target: dict[str, object] = {
                "user_id": str(user.id),
                "bluesky_handle": bsky_handle,
            }
            if bsky_did is not None:
                bsky_target["bluesky_did"] = bsky_did
            log_admin_event(
                db,
                actor_id=actor_id,
                action=ACTION_BLUESKY_HANDLE_LINKED,
                target=bsky_target,
            )

    enabled = body.invite_minting
    if enabled is not None and user.is_invite_minting_enabled != enabled:
        user.is_invite_minting_enabled = enabled
        log_admin_event(
            db,
            actor_id=actor_id,
            action=ACTION_INVITE_MINTING_ENABLED if enabled else ACTION_INVITE_MINTING_DISABLED,
            target={"user_id": str(user.id)},
        )

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        constraint = integrity_error_constraint(
            exc, ("users_bluesky_handle_key", "users_bluesky_did_key", "users_x_handle_key")
        )
        if constraint in ("users_bluesky_handle_key", "users_bluesky_did_key"):
            raise BlueskyHandleConflictError(
                "Bluesky account already linked to another user"
            ) from exc
        raise XHandleConflictError("X handle already linked to another user") from exc
    db.refresh(user)
    return user


def serialize_users(db: Session, users: list[User]) -> list[AdminUserRead]:
    """Serialize ``users`` for admin responses, attaching each analyst's current Assist quota."""
    quotas = user_assist_quota_reads(db, users)
    return [
        AdminUserRead.model_validate(u).model_copy(update={"assist_quota": quotas.get(u.id)})
        for u in users
    ]


def serialize_user(db: Session, user: User) -> AdminUserRead:
    return serialize_users(db, [user])[0]


def reset_assist_quota(
    db: Session,
    *,
    actor_id: uuid.UUID,
    user_id: uuid.UUID,
) -> AdminAssistQuotaResetResponse:
    """Reset ``user_id``'s daily geolocation assist quotas for the current UTC day."""
    user = lock_row(db, User, User.id == user_id).first()
    if user is None or user.deleted_at is not None:
        raise UserNotFoundError("User not found")

    now = datetime.now(UTC)
    geolocate_cleared, prove_cleared = user_daily_quota_counts(db, [user], now=now)[user.id]
    user.assist_quota_reset_at = now
    result = AdminAssistQuotaResetResponse(
        user_id=user.id,
        username=user.username,
        geolocate_cleared=geolocate_cleared,
        prove_cleared=prove_cleared,
        reset_at=now,
    )
    log_admin_event(
        db,
        actor_id=actor_id,
        action=ACTION_ASSIST_QUOTA_RESET,
        target=result.model_dump(mode="json"),
    )
    db.commit()
    return result


def soft_delete_event(
    db: Session,
    *,
    actor_id: uuid.UUID,
    event_id: uuid.UUID,
) -> AdminEventDeleteResponse:
    geo = lock_row(db, Event, Event.id == event_id).first()
    if geo is None:
        raise EventNotFoundError("Event not found")
    if geo.deleted_at is None:
        geo.deleted_at = datetime.now(UTC)
        log_admin_event(
            db,
            actor_id=actor_id,
            action=ACTION_EVENT_SOFT_DELETED,
            target={"event_id": str(geo.id), "title": geo.title},
        )
        db.commit()
        invalidate_points()
    return AdminEventDeleteResponse(
        event_id=geo.id, title=geo.title, mode="soft", deleted_at=geo.deleted_at
    )


def hard_delete_event(
    db: Session,
    *,
    actor_id: uuid.UUID,
    event_id: uuid.UUID,
    keep_sources: bool = False,
) -> AdminEventDeleteResponse:
    """Commit-then-sweep (:func:`services.evidence_intake.sweep_unreferenced`)."""
    geo = lock_row(db, Event, Event.id == event_id).options(*_EVENT_CLEANUP_LOADS).first()
    if geo is None:
        raise EventNotFoundError("Event not found")

    title = geo.title
    head_ids = list(dict.fromkeys(es.source.head_id or es.source_id for es in geo.event_sources))
    stored = dict(
        db.execute(select(Source.id, Source.title).where(Source.id.in_(head_ids))).tuples().all()
    )
    titles = {head_id: stored[head_id] for head_id in head_ids}
    objects = _purge_events(db, [geo], keep_sources=keep_sources)
    media_count = len(unreferenced(db, (obj.storage_url for obj in objects)))
    result = AdminEventDeleteResponse(
        event_id=event_id,
        title=title,
        mode="hard",
        media_count=media_count,
        sources=_source_outcomes(db, titles),
    )
    target = {
        "event_id": str(event_id),
        "title": title,
        "keep_sources": keep_sources,
        "media_count": media_count,
    }
    log_admin_event(db, actor_id=actor_id, action=ACTION_EVENT_HARD_DELETED, target=target)
    db.commit()
    invalidate_points()

    sweep_unreferenced(db, objects, context=f"event {event_id} hard-delete")
    return result


def _hand_over_on_departure(
    db: Session, user: User, *, live_only: bool
) -> tuple[list[Event], set[uuid.UUID]]:
    """Lock events ``user`` owns and hand over shared ones."""
    query = lock_row(db, Event, Event.owner_id == user.id)
    if live_only:
        query = query.filter(Event.deleted_at.is_(None))
    else:
        query = query.options(*_EVENT_CLEANUP_LOADS)
    owned = query.order_by(Event.id).all()
    handed_over = geolocator_credit.hand_over_owned_events(db, owner=user, events=owned)
    db.flush()
    return owned, handed_over


def _owned_heads(db: Session, user_id: uuid.UUID) -> list[uuid.UUID]:
    return list(
        db.scalars(
            select(Source.id).where(
                Source.owner_id == user_id,
                Source.site_id.is_(None),
                Source.head_id.is_(None),
            )
        ).all()
    )


def soft_delete_user(
    db: Session,
    *,
    actor_id: uuid.UUID,
    user_id: uuid.UUID,
) -> AdminUserDeleteResponse:
    """Idempotent on an already-deleted user: same timestamp, no audit row, counts zero."""
    user = lock_row(db, User, User.id == user_id).first()
    if user is None:
        raise UserNotFoundError("User not found")
    if user.deleted_at is not None:
        return AdminUserDeleteResponse(
            user_id=user.id, username=user.username, mode="soft", deleted_at=user.deleted_at
        )

    _, handed_over = _hand_over_on_departure(db, user, live_only=True)
    # The sources stay with the account, which can no longer write them.
    hand_over_citations(db, _owned_heads(db, user.id))

    now = datetime.now(UTC)
    bump_token_version(db, user)
    user.deleted_at = now
    api_tokens.revoke_all(db, user_id=user.id)
    freed_x_handle = user.x_handle
    user.x_handle = None
    freed_bluesky_handle = user.bluesky_handle
    freed_bluesky_did = user.bluesky_did
    user.bluesky_handle = None
    user.bluesky_did = None

    cascaded_events = (
        db.query(Event)
        .filter(
            Event.owner_id == user.id,
            Event.deleted_at.is_(None),
        )
        .update({Event.deleted_at: now}, synchronize_session=False)
    )

    log_admin_event(
        db,
        actor_id=actor_id,
        action=ACTION_USER_SOFT_DELETED,
        target={
            "user_id": str(user.id),
            "username": user.username,
            "cascaded_events": cascaded_events,
            "transferred_events": len(handed_over),
            "freed_x_handle": freed_x_handle,
            "freed_bluesky_handle": freed_bluesky_handle,
            "freed_bluesky_did": freed_bluesky_did,
        },
    )
    db.commit()
    invalidate_points()
    return AdminUserDeleteResponse(
        user_id=user.id,
        username=user.username,
        mode="soft",
        deleted_at=user.deleted_at,
        cascaded_events=cascaded_events,
        transferred_events=len(handed_over),
    )


def restore_user(
    db: Session, *, actor_id: uuid.UUID, user_id: uuid.UUID
) -> AdminUserRestoreResponse:
    """Undo a soft delete: clear ``users.deleted_at`` and restore the events it hid."""
    user = lock_row(db, User, User.id == user_id).first()
    if user is None:
        raise UserNotFoundError("User not found")
    if user.deleted_at is None:
        return AdminUserRestoreResponse(user_id=user.id, username=user.username, restored_events=0)

    restored_events = (
        db.query(Event)
        .filter(Event.owner_id == user.id, Event.deleted_at == user.deleted_at)
        .update({Event.deleted_at: None}, synchronize_session=False)
    )
    user.deleted_at = None
    result = AdminUserRestoreResponse(
        user_id=user.id, username=user.username, restored_events=restored_events
    )
    log_admin_event(
        db, actor_id=actor_id, action=ACTION_USER_RESTORED, target=result.model_dump(mode="json")
    )
    db.commit()
    invalidate_points()
    return result


def hard_delete_user(
    db: Session,
    *,
    actor_id: uuid.UUID,
    user_id: uuid.UUID,
) -> AdminUserDeleteResponse:
    """GDPR-grade erasure: drop the user, unshared events, and referenced S3 objects."""
    user = lock_row(db, User, User.id == user_id).first()
    if user is None:
        raise UserNotFoundError("User not found")

    owned, handed_over = _hand_over_on_departure(db, user, live_only=False)
    deleted_events = [geo for geo in owned if geo.id not in handed_over]

    username = user.username
    objects: list[StoredObject] = [
        upload_object(upload) for upload in db.query(Upload).filter(Upload.uploader_id == user.id)
    ]
    objects.extend(owned_site_objects(db, user.id))
    avatar_key = avatar_key_of(user.avatar_url)

    objects.extend(_purge_events(db, deleted_events))
    objects.extend(delete_heads(db, _owned_heads(db, user.id)))

    result = AdminUserDeleteResponse(
        user_id=user.id,
        username=username,
        mode="hard",
        cascaded_events=len(deleted_events),
        transferred_events=len(handed_over),
        media_count=len(objects),
    )
    target = {
        "user_id": str(user.id),
        "username": username,
        "event_count": len(deleted_events),
        "transferred_count": len(handed_over),
        "media_count": len(objects),
    }

    db.delete(user)
    db.flush()

    log_admin_event(db, actor_id=actor_id, action=ACTION_USER_HARD_DELETED, target=target)
    db.commit()
    invalidate_points()

    sweep_unreferenced(db, objects, context=f"user {user_id} hard-delete")
    sweep_keys([avatar_key] if avatar_key else [], context=f"user {user_id} avatar")
    return result


def purge_draft_events(
    db: Session,
    *,
    actor_id: uuid.UUID,
    user_id: uuid.UUID,
) -> AdminPurgeDraftsResponse:
    """Hard-delete live or soft-deleted drafts owned by ``user_id``; closed rows stay."""
    user = lock_row(db, User, User.id == user_id).first()
    if user is None:
        raise UserNotFoundError("User not found")

    drafts = (
        lock_row(db, Event, Event.owner_id == user.id, Event.status == STATUS_DRAFT)
        .options(*_EVENT_CLEANUP_LOADS)
        .order_by(Event.id)
        .all()
    )
    username = user.username
    objects = _purge_events(db, drafts)

    result = AdminPurgeDraftsResponse(
        user_id=user.id,
        username=username,
        deleted_events=len(drafts),
        media_count=len(objects),
    )
    log_admin_event(
        db,
        actor_id=actor_id,
        action=ACTION_DRAFT_EVENTS_PURGED,
        target=result.model_dump(mode="json"),
    )
    db.commit()
    invalidate_points()

    sweep_unreferenced(db, objects, context=f"user {user_id} draft purge")
    return result


def detection_quality_stats(db: Session) -> AdminDetectionStatsRead:
    """Two grouped aggregates; :class:`AdminDetectionStatsRead` defines each count."""
    machine = Event.is_machine_detection
    rejected = or_(
        and_(Event.status == STATUS_CLOSED, Event.version_no == 0),
        and_(Event.deleted_at.isnot(None), Event.status == STATUS_DRAFT),
    )
    machine_total, machine_rejected = (
        db.query(
            func.count(),
            func.count().filter(rejected),
        )
        .filter(machine)
        .one()
    )

    pending = and_(Event.status == STATUS_DRAFT, Event.deleted_at.is_(None), machine)
    has_source = Event.event_sources.any(
        and_(EventSource.role.in_(EVIDENCE_ROLES), EventSource.source.has(Source.media.has()))
    )
    has_proof = Event.media.any(Media.kind == "image")
    has_url = Event.sources.any(Source.links.any(SourceLink.id.isnot(None)))
    (
        pending_total,
        missing_source_media,
        missing_proof_image,
        missing_source_url,
    ) = (
        db.query(
            func.count(),
            func.count().filter(~has_source),
            func.count().filter(~has_proof),
            func.count().filter(~has_url),
        )
        .filter(pending)
        .one()
    )

    return AdminDetectionStatsRead(
        machine_total=int(machine_total),
        machine_rejected=int(machine_rejected),
        reject_rate=(int(machine_rejected) / int(machine_total)) if machine_total else 0.0,
        pending=int(pending_total),
        pending_missing_source_media=int(missing_source_media),
        pending_missing_proof_image=int(missing_proof_image),
        pending_missing_source_url=int(missing_source_url),
    )


_SELF_SERVICE_AUDIT_ACTIONS = (
    ACTION_LOGIN,
    ACTION_FAILED_LOGIN,
    ACTION_LOGOUT,
    ACTION_REGISTER_PENDING,
    ACTION_REGISTER_RESENT,
    ACTION_REGISTER_CONFIRMED,
    ACTION_PASSWORD_RESET_REQUESTED,
    ACTION_PASSWORD_RESET_COMPLETED,
    ACTION_PASSWORD_CHANGED,
    ACTION_TERMS_ACCEPTED,
)


def overview_stats(db: Session, *, days: int = 30) -> AdminOverviewRead:
    """Aggregate platform KPIs, daily activity series, origin mix, and ingestion pipeline health."""
    now = datetime.now(UTC)
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    hourly = days == 1
    if hourly:
        current_hour = now.replace(minute=0, second=0, microsecond=0)
        window_start = current_hour - timedelta(hours=23)
        prev_window_start = window_start - timedelta(hours=24)
    else:
        window_start = today_start - timedelta(days=days - 1)
        prev_window_start = window_start - timedelta(days=days)

    def _bucket_key(stamp: datetime) -> str:
        utc_dt = stamp.astimezone(UTC)
        return utc_dt.strftime("%Y-%m-%dT%H:00:00Z") if hourly else utc_dt.date().isoformat()

    total_users, active_users, new_users, prev_new_users = (
        db.query(
            func.count(User.id),
            func.count(User.id).filter(User.last_seen_at >= window_start),
            func.count(User.id).filter(User.created_at >= window_start),
            func.count(User.id).filter(
                User.created_at >= prev_window_start, User.created_at < window_start
            ),
        )
        .filter(User.deleted_at.is_(None))
        .one()
    )

    (
        total_geolocated,
        period_geolocated,
        prev_period_geolocated,
        total_drafts,
        period_drafts,
        prev_period_drafts,
        period_closed_drafts,
    ) = (
        db.query(
            func.count(Event.id).filter(Event.status == STATUS_GEOLOCATED),
            func.count(Event.id).filter(
                Event.status == STATUS_GEOLOCATED,
                func.coalesce(Event.geolocated_at, Event.created_at) >= window_start,
            ),
            func.count(Event.id).filter(
                Event.status == STATUS_GEOLOCATED,
                func.coalesce(Event.geolocated_at, Event.created_at) >= prev_window_start,
                func.coalesce(Event.geolocated_at, Event.created_at) < window_start,
            ),
            func.count(Event.id).filter(Event.status == STATUS_DRAFT),
            func.count(Event.id).filter(
                Event.status == STATUS_DRAFT,
                Event.created_at >= window_start,
            ),
            func.count(Event.id).filter(
                Event.status == STATUS_DRAFT,
                Event.created_at >= prev_window_start,
                Event.created_at < window_start,
            ),
            func.count(Event.id).filter(
                Event.status == STATUS_CLOSED,
                Event.version_no == 0,
                func.coalesce(Event.closed_at, Event.created_at) >= window_start,
            ),
        )
        .filter(Event.deleted_at.is_(None))
        .one()
    )

    total_cases, period_cases = (
        db.query(
            func.count(Case.id),
            func.count(Case.id).filter(Case.created_at >= window_start),
        )
        .filter(Case.deleted_at.is_(None))
        .one()
    )
    total_sites, period_sites = db.query(
        func.count(Site.id),
        func.count(Site.id).filter(Site.created_at >= window_start),
    ).one()
    total_sources, period_sources, prev_period_sources, draft_sources = (
        db.query(
            func.count(Source.id),
            func.count(Source.id).filter(Source.created_at >= window_start),
            func.count(Source.id).filter(
                Source.created_at >= prev_window_start, Source.created_at < window_start
            ),
            func.count(Source.id).filter(Source.version_no == 0),
        )
        .filter(Source.deleted_at.is_(None), Source.head_id.is_(None))
        .one()
    )
    total_approvals, period_approvals, prev_period_approvals = db.query(
        func.count(EventApproval.id),
        func.count(EventApproval.id).filter(EventApproval.created_at >= window_start),
        func.count(EventApproval.id).filter(
            EventApproval.created_at >= prev_window_start,
            EventApproval.created_at < window_start,
        ),
    ).one()

    total_reports, open_reports = db.query(
        func.count(ContentReport.id),
        func.count(ContentReport.id).filter(ContentReport.resolved_at.is_(None)),
    ).one()

    active_invite_codes, redeemed_invite_codes = db.query(
        func.count(InviteCode.id).filter(
            InviteCode.used_at.is_(None),
            InviteCode.revoked_at.is_(None),
            or_(InviteCode.expires_at.is_(None), InviteCode.expires_at > now),
        ),
        func.count(InviteCode.id).filter(InviteCode.used_at.is_not(None)),
    ).one()
    analysts_with_geolocations = (
        db.query(func.count(func.distinct(Event.owner_id)))
        .filter(Event.status == STATUS_GEOLOCATED, Event.deleted_at.is_(None))
        .scalar()
        or 0
    )

    # Zero-filled activity buckets (hourly for 24h, daily otherwise) over the selected window.
    activity_map: dict[str, dict[str, int]] = {}
    bucket_count = 24 if hourly else days
    for offset in range(bucket_count):
        step = timedelta(hours=offset) if hourly else timedelta(days=offset)
        day_key = _bucket_key(window_start + step)
        activity_map[day_key] = {
            "geolocated_events": 0,
            "draft_events": 0,
            "assist_runs": 0,
            "new_users": 0,
            "new_sources": 0,
            "bot_mentions": 0,
            "x_bot_mentions": 0,
            "bluesky_bot_mentions": 0,
        }

    event_rows = (
        db.query(Event.status, Event.origin, Event.created_at, Event.geolocated_at)
        .filter(
            Event.deleted_at.is_(None),
            or_(Event.created_at >= window_start, Event.geolocated_at >= window_start),
        )
        .all()
    )
    origin_counts: dict[str, int] = defaultdict(int)
    for status_val, origin, created_at, geolocated_at in event_rows:
        if created_at >= window_start:
            origin_counts[origin] += 1
        if status_val == STATUS_GEOLOCATED:
            stamp = geolocated_at or created_at
            if stamp >= window_start:
                day_key = _bucket_key(stamp)
                if day_key in activity_map:
                    activity_map[day_key]["geolocated_events"] += 1
        elif status_val == STATUS_DRAFT and created_at >= window_start:
            day_key = _bucket_key(created_at)
            if day_key in activity_map:
                activity_map[day_key]["draft_events"] += 1

    assist_dates = db.query(AssistRun.created_at).filter(AssistRun.created_at >= window_start).all()
    for (created_at,) in assist_dates:
        day_key = _bucket_key(created_at)
        if day_key in activity_map:
            activity_map[day_key]["assist_runs"] += 1

    user_dates = (
        db.query(User.created_at)
        .filter(User.deleted_at.is_(None), User.created_at >= window_start)
        .all()
    )
    for (created_at,) in user_dates:
        day_key = _bucket_key(created_at)
        if day_key in activity_map:
            activity_map[day_key]["new_users"] += 1

    source_rows = (
        db.query(Source.capture_device, Source.created_at)
        .filter(
            Source.deleted_at.is_(None),
            Source.head_id.is_(None),
            Source.created_at >= window_start,
        )
        .all()
    )
    device_counts: dict[str, int] = defaultdict(int)
    for capture_device, created_at in source_rows:
        device_counts[capture_device or "unspecified"] += 1
        day_key = _bucket_key(created_at)
        if day_key in activity_map:
            activity_map[day_key]["new_sources"] += 1

    # Bot mentions across both current and previous windows for trend, daily chart, outcomes, top users.
    x_mention_rows = (
        db.query(
            BotMention.author_x_handle,
            BotMention.status,
            BotMention.outcome,
            BotMention.created_event_count,
            BotMention.created_at,
        )
        .filter(BotMention.created_at >= prev_window_start)
        .all()
    )
    bsky_mention_rows = (
        db.query(
            BlueskyBotMention.author_handle,
            BlueskyBotMention.status,
            BlueskyBotMention.outcome,
            BlueskyBotMention.created_event_count,
            BlueskyBotMention.created_at,
        )
        .filter(BlueskyBotMention.created_at >= prev_window_start)
        .all()
    )

    period_bot_mentions = 0
    prev_period_bot_mentions = 0
    period_bot_events_created = 0
    bot_outcome_counts: dict[str, int] = defaultdict(int)
    bot_analyst_acc: dict[tuple[str, str], dict[str, int]] = defaultdict(
        lambda: {"mentions": 0, "events": 0}
    )

    for platform, mention_rows in (("x", x_mention_rows), ("bluesky", bsky_mention_rows)):
        for handle, status_val, outcome, created_ev_count, created_at in mention_rows:
            if created_at < window_start:
                prev_period_bot_mentions += 1
                continue
            period_bot_mentions += 1
            ev_count = int(created_ev_count or 0)
            period_bot_events_created += ev_count
            day_key = _bucket_key(created_at)
            if day_key in activity_map:
                activity_map[day_key]["bot_mentions"] += 1
                if platform == "x":
                    activity_map[day_key]["x_bot_mentions"] += 1
                else:
                    activity_map[day_key]["bluesky_bot_mentions"] += 1
            outcome_key = outcome if outcome is not None else status_val
            bot_outcome_counts[outcome_key] += 1
            if handle:
                key = (platform, handle)
                bot_analyst_acc[key]["mentions"] += 1
                bot_analyst_acc[key]["events"] += ev_count

    daily_activity = [
        AdminActivityDayBucketRead(date=day_key, **counts)
        for day_key, counts in activity_map.items()
    ]
    events_by_origin = [
        AdminNamedCountRead(key=k, count=v)
        for k, v in sorted(origin_counts.items(), key=lambda kv: (-kv[1], kv[0]))
    ]
    bot_outcomes = [
        AdminNamedCountRead(key=k, count=v)
        for k, v in sorted(bot_outcome_counts.items(), key=lambda kv: (-kv[1], kv[0]))
    ]
    top_bot_analysts = [
        AdminBotAnalystStatRead(
            handle=handle,
            platform="x" if platform == "x" else "bluesky",
            mention_count=stats["mentions"],
            events_created=stats["events"],
        )
        for (platform, handle), stats in sorted(
            bot_analyst_acc.items(),
            key=lambda kv: (-kv[1]["mentions"], -kv[1]["events"], kv[0][1]),
        )[:6]
    ]
    sources_by_capture_device = [
        AdminNamedCountRead(key=k, count=v)
        for k, v in sorted(device_counts.items(), key=lambda kv: (-kv[1], kv[0]))
    ]

    x_queued, x_done, x_failed = db.query(
        func.count(BotMention.id).filter(BotMention.status.in_(("queued", "running"))),
        func.count(BotMention.id).filter(
            BotMention.status == "done", BotMention.created_at >= window_start
        ),
        func.count(BotMention.id).filter(
            BotMention.status == "failed", BotMention.created_at >= window_start
        ),
    ).one()
    x_cursor = db.query(BotCatchUpCursor.pulled_at).first()

    bsky_queued, bsky_done, bsky_failed = db.query(
        func.count(BlueskyBotMention.id).filter(
            BlueskyBotMention.status.in_(("queued", "running"))
        ),
        func.count(BlueskyBotMention.id).filter(
            BlueskyBotMention.status == "done", BlueskyBotMention.created_at >= window_start
        ),
        func.count(BlueskyBotMention.id).filter(
            BlueskyBotMention.status == "failed", BlueskyBotMention.created_at >= window_start
        ),
    ).one()
    bsky_cursor = db.query(BlueskyBotCursor.polled_at).first()

    archive_active, archive_done, archive_failed = db.query(
        func.count(ArchiveImportJob.id).filter(ArchiveImportJob.status.in_(("queued", "running"))),
        func.count(ArchiveImportJob.id).filter(
            ArchiveImportJob.status == "done", ArchiveImportJob.created_at >= window_start
        ),
        func.count(ArchiveImportJob.id).filter(
            ArchiveImportJob.status == "failed", ArchiveImportJob.created_at >= window_start
        ),
    ).one()

    pipelines = AdminPipelineHealthRead(
        x_bot_queued=int(x_queued),
        x_bot_done_window=int(x_done),
        x_bot_failed_window=int(x_failed),
        x_bot_last_polled_at=x_cursor[0] if x_cursor is not None else None,
        bluesky_bot_queued=int(bsky_queued),
        bluesky_bot_done_window=int(bsky_done),
        bluesky_bot_failed_window=int(bsky_failed),
        bluesky_bot_last_polled_at=bsky_cursor[0] if bsky_cursor is not None else None,
        archive_imports_active=int(archive_active),
        archive_imports_done_window=int(archive_done),
        archive_imports_failed_window=int(archive_failed),
    )

    return AdminOverviewRead(
        window_days=days,
        total_users=int(total_users),
        active_users=int(active_users),
        new_users=int(new_users),
        prev_new_users=int(prev_new_users),
        total_geolocated_events=int(total_geolocated),
        period_geolocated_events=int(period_geolocated),
        prev_period_geolocated_events=int(prev_period_geolocated),
        total_draft_events=int(total_drafts),
        period_draft_events=int(period_drafts),
        prev_period_draft_events=int(prev_period_drafts),
        period_closed_drafts=int(period_closed_drafts),
        total_cases=int(total_cases),
        period_cases=int(period_cases),
        total_sites=int(total_sites),
        period_sites=int(period_sites),
        total_sources=int(total_sources),
        period_sources=int(period_sources),
        prev_period_sources=int(prev_period_sources),
        draft_sources=int(draft_sources),
        total_approvals=int(total_approvals),
        period_approvals=int(period_approvals),
        prev_period_approvals=int(prev_period_approvals),
        period_bot_mentions=period_bot_mentions,
        prev_period_bot_mentions=prev_period_bot_mentions,
        period_bot_events_created=period_bot_events_created,
        period_bot_unique_analysts=len(bot_analyst_acc),
        open_reports=int(open_reports),
        total_reports=int(total_reports),
        active_invite_codes=int(active_invite_codes),
        redeemed_invite_codes=int(redeemed_invite_codes),
        analysts_with_geolocations=int(analysts_with_geolocations),
        daily_activity=daily_activity,
        events_by_origin=events_by_origin,
        bot_outcomes=bot_outcomes,
        top_bot_analysts=top_bot_analysts,
        sources_by_capture_device=sources_by_capture_device,
        pipelines=pipelines,
        detection_stats=detection_quality_stats(db),
    )


def list_audit_log(
    db: Session,
    *,
    limit: int,
    cursor: tuple[datetime, uuid.UUID] | None = None,
    scope: str = "admin",
) -> list[tuple[AuditLog, str | None]]:
    """Keyset-paged audit trail, newest first."""
    query = db.query(AuditLog, User.username).outerjoin(User, AuditLog.actor_id == User.id)
    if scope == "admin":
        query = query.filter(AuditLog.action.notin_(_SELF_SERVICE_AUDIT_ACTIONS))
    if cursor is not None:
        query = query.filter(keyset_before((AuditLog.created_at, AuditLog.id), cursor))
    rows = query.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(limit + 1).all()
    return [(row, username) for row, username in rows]


def serialize_audit_log(rows: list[tuple[AuditLog, str | None]]) -> list[AdminAuditLogRead]:
    return [
        AdminAuditLogRead(
            id=row.id,
            action=row.action,
            actor_username=username,
            target=row.target,
            created_at=row.created_at,
        )
        for row, username in rows
    ]

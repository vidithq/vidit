"""Admin user account lifecycle, event deletion/purge, and detection quality stats."""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import UTC, datetime

from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.cache import points_cache
from app.database import integrity_error_constraint
from app.errors import EventNotFoundError
from app.models.audit_log import (
    ACTION_BLUESKY_HANDLE_CLEARED,
    ACTION_BLUESKY_HANDLE_LINKED,
    ACTION_DRAFT_EVENTS_PURGED,
    ACTION_EVENT_HARD_DELETED,
    ACTION_EVENT_SOFT_DELETED,
    ACTION_INVITE_MINTING_DISABLED,
    ACTION_INVITE_MINTING_ENABLED,
    ACTION_USER_HARD_DELETED,
    ACTION_USER_RESTORED,
    ACTION_USER_SOFT_DELETED,
    ACTION_X_HANDLE_CLEARED,
    ACTION_X_HANDLE_LINKED,
)
from app.models.event import (
    STATUS_CLOSED,
    STATUS_DRAFT,
    Event,
)
from app.models.media import Media
from app.models.source import EVIDENCE_ROLES, EventSource, Source, SourceLink
from app.models.upload import Upload
from app.models.user import User
from app.schemas.admin import (
    AdminDetectionStatsRead,
    AdminEventDeleteResponse,
    AdminEventDeleteSourceRead,
    AdminPurgeDraftsResponse,
    AdminUserDeleteResponse,
    AdminUserRestoreResponse,
    AdminUserUpdate,
    SourceOutcome,
)
from app.services import api_tokens, geolocator_credit
from app.services.audit import log_admin_event
from app.services.bluesky_api import resolve_handle_best_effort
from app.services.events.sources import cited_head_ids, delete_orphan_sources, hand_over_citations
from app.services.evidence_intake import (
    StoredObject,
    event_objects,
    sweep_unreferenced,
    unreferenced,
)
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
        points_cache.invalidate()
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
    points_cache.invalidate()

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
    points_cache.invalidate()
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
    points_cache.invalidate()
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
    points_cache.invalidate()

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
    points_cache.invalidate()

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

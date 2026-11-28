import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, delete, func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, selectinload

from app.errors import CodedError
from app.models.approval import EventApproval
from app.models.archive_import_job import ArchiveImportJob
from app.models.audit_log import ACTION_LOGIN, AuditLog
from app.models.bot_mention import BotMention
from app.models.case import Case
from app.models.event import (
    STATUS_CLOSED,
    STATUS_DETECTED,
    STATUS_GEOLOCATED,
    Event,
    EventVersion,
)
from app.models.invite_code import InviteCode
from app.models.media import Media
from app.models.site import Site
from app.models.source import EVIDENCE_ROLES, EventSource, Source, SourceLink
from app.models.upload import Upload
from app.models.user import User
from app.schemas.admin import (
    AdminDetectionStatsRead,
    AdminEventDeleteResponse,
    AdminInviteCodeRead,
    AdminInviteRedeemerRead,
    AdminPurgeDetectedResponse,
    AdminUserDeleteResponse,
    AdminUserRestoreResponse,
    AdminUserUpdate,
)
from app.schemas.user import AuthorRef
from app.services import api_tokens, geolocator_credit, organizations, versions
from app.services.auth import bump_token_version, generate_invite_code, invite_code_status
from app.services.cases import CaseNotFoundError, owned_case_source_cleanup_targets
from app.services.events.errors import EventNotFoundError
from app.services.events.sources import delete_orphan_sources
from app.services.evidence_intake import (
    StoredObject,
    event_objects,
    orphaned_source_media,
    prune_unreferenced_proof_media,
    sweep_snapshot_media,
    sweep_unreferenced,
)
from app.services.pagination import keyset_before
from app.services.sites import SiteNotFoundError, owned_site_objects
from app.services.storage import avatar_key_of, sweep_keys
from app.services.uploads import upload_object
from app.services.users import UserNotFoundError, XHandleConflictError, x_handle_holder


class AdminError(CodedError):
    code: str = "admin_error"
    status_code = 400


class VersionNotFoundError(AdminError):
    code = "version_not_found"
    status_code = 404


class InviteCodeUsedError(AdminError):
    """The code names a redeemer, so its row belongs to the audit trail."""

    code = "invite_code_used"
    status_code = 409


def _redeemer_reads(db: Session, users: list[User]) -> dict[uuid.UUID, AdminInviteRedeemerRead]:
    """One grouped aggregate per source, so the invite list stays O(1) queries."""
    if not users:
        return {}
    ids = [u.id for u in users]
    handles = [u.x_handle for u in users if u.x_handle]

    archives: dict[uuid.UUID, int] = {
        owner_id: count
        for owner_id, count in db.query(ArchiveImportJob.owner_id, func.count())
        .filter(ArchiveImportJob.owner_id.in_(ids), ArchiveImportJob.status == "done")
        .group_by(ArchiveImportJob.owner_id)
        .all()
    }
    bot_by_handle: dict[str, int] = (
        dict(
            db.query(
                func.lower(BotMention.author_x_handle),
                func.coalesce(func.sum(BotMention.created_event_count), 0),
            )
            .filter(func.lower(BotMention.author_x_handle).in_(handles))
            .group_by(func.lower(BotMention.author_x_handle))
            .all()
        )
        if handles
        else {}
    )
    event_rows = (
        db.query(Event.owner_id, Event.status, func.count())
        .filter(
            Event.owner_id.in_(ids),
            Event.deleted_at.is_(None),
            Event.status.in_((STATUS_DETECTED, STATUS_GEOLOCATED)),
        )
        .group_by(Event.owner_id, Event.status)
        .all()
    )
    by_status: dict[tuple[uuid.UUID, str], int] = {
        (owner_id, status_value): count for owner_id, status_value, count in event_rows
    }
    logins: dict[uuid.UUID | None, datetime] = {
        user_id: latest
        for user_id, latest in db.query(AuditLog.actor_id, func.max(AuditLog.created_at))
        .filter(AuditLog.actor_id.in_(ids), AuditLog.action == ACTION_LOGIN)
        .group_by(AuditLog.actor_id)
        .all()
    }

    return {
        u.id: AdminInviteRedeemerRead(
            user_id=u.id,
            username=u.username,
            email=u.email,
            is_admin=u.is_admin,
            x_handle=u.x_handle,
            is_invite_minting_enabled=u.is_invite_minting_enabled,
            archives_imported=archives.get(u.id, 0),
            bot_detection_count=bot_by_handle.get(u.x_handle, 0) if u.x_handle else 0,
            detected_count=by_status.get((u.id, STATUS_DETECTED), 0),
            geolocated_count=by_status.get((u.id, STATUS_GEOLOCATED), 0),
            last_seen_at=u.last_seen_at or logins.get(u.id),
            deleted_at=u.deleted_at,
        )
        for u in users
    }


def serialize_invite_codes(db: Session, invites: list[InviteCode]) -> list[AdminInviteCodeRead]:
    redeemers = _redeemer_reads(db, [i.used_by_user for i in invites if i.used_by_user is not None])
    return [
        AdminInviteCodeRead(
            id=invite.id,
            code=invite.code,
            expires_at=invite.expires_at,
            created_at=invite.created_at,
            status=invite_code_status(invite),
            redeemer=redeemers.get(invite.used_by_id) if invite.used_by_id else None,
            used_at=invite.used_at,
            x_handle=invite.x_handle,
            sponsor=(
                AuthorRef.model_validate(invite.created_by_user)
                if invite.created_by_user is not None
                else None
            ),
        )
        for invite in invites
    ]


def serialize_invite_code(db: Session, invite: InviteCode) -> AdminInviteCodeRead:
    return serialize_invite_codes(db, [invite])[0]


def _assert_x_handle_free(
    db: Session, x_handle: str, *, exclude_user_id: uuid.UUID | None = None
) -> None:
    holder = x_handle_holder(db, x_handle, exclude_user_id=exclude_user_id)
    if holder == "analyst":
        raise XHandleConflictError("x_handle is already linked to another account")
    if holder == "organization":
        raise XHandleConflictError("x_handle is already linked to an organization")


def log_admin_event(
    db: Session,
    *,
    actor_id: uuid.UUID,
    action: str,
    target: dict[str, Any] | None = None,
) -> AuditLog:
    """No commit: the caller owns the transaction."""
    row = AuditLog(actor_id=actor_id, action=action, target=target)
    db.add(row)
    return row


def create_invite_code(
    db: Session,
    *,
    actor_id: uuid.UUID,
    expires_in_days: int | None,
    x_handle: str | None = None,
) -> InviteCode:
    if x_handle is not None:
        _assert_x_handle_free(db, x_handle)
    return mint_invite_code(
        db,
        actor_id=actor_id,
        action="invite_created",
        x_handle=x_handle,
        expires_at=(
            datetime.now(UTC) + timedelta(days=expires_in_days) if expires_in_days else None
        ),
    )


def mint_invite_code(
    db: Session,
    *,
    actor_id: uuid.UUID,
    action: str,
    x_handle: str | None,
    expires_at: datetime | None = None,
    created_by_id: uuid.UUID | None = None,
) -> InviteCode:
    """Add a single-use code with its audit row, and commit."""
    invite = InviteCode(
        code=generate_invite_code(),
        expires_at=expires_at,
        x_handle=x_handle,
        created_by_id=created_by_id,
    )
    db.add(invite)
    db.flush()
    target = {"invite_code_id": str(invite.id)}
    if x_handle is not None:
        target["x_handle"] = x_handle
    log_admin_event(db, actor_id=actor_id, action=action, target=target)
    db.commit()
    return invite


def list_invite_codes(
    db: Session,
    *,
    limit: int,
    cursor: tuple[datetime, uuid.UUID] | None = None,
) -> list[InviteCode]:
    """One window, over-fetched by one row for ``pagination.paged``. Keyset-paged, since only
    an unused code's row ever leaves the table."""
    query = (
        db.query(InviteCode)
        .options(joinedload(InviteCode.used_by_user), joinedload(InviteCode.created_by_user))
        .order_by(InviteCode.created_at.desc(), InviteCode.id.desc())
    )
    if cursor is not None:
        query = query.filter(keyset_before(InviteCode.created_at, InviteCode.id, cursor))
    return query.limit(limit + 1).all()


def revoke_invite_code(
    db: Session,
    *,
    actor_id: uuid.UUID,
    invite_code_id: uuid.UUID,
) -> InviteCode | None:
    invite = db.query(InviteCode).filter(InviteCode.id == invite_code_id).first()
    if invite is None:
        return None
    # Idempotent: keep the original ``revoked_at`` and skip the audit append.
    if invite.revoked_at is not None:
        return invite
    invite.revoked_at = datetime.now(UTC)
    log_admin_event(
        db,
        actor_id=actor_id,
        action="invite_revoked",
        target={"invite_code_id": str(invite.id)},
    )
    db.commit()
    return invite


def delete_invite_code(
    db: Session,
    *,
    actor_id: uuid.UUID,
    invite_code_id: uuid.UUID,
) -> bool:
    """False when the id is unknown. A redeemed code is the account's origin record."""
    invite = db.query(InviteCode).filter(InviteCode.id == invite_code_id).first()
    if invite is None:
        return False
    if invite.used_by_id is not None:
        raise InviteCodeUsedError("A redeemed invite code cannot be deleted")
    log_admin_event(
        db,
        actor_id=actor_id,
        action="invite_deleted",
        target={"invite_code_id": str(invite.id), "code": invite.code},
    )
    db.delete(invite)
    db.commit()
    return True


def search_users(db: Session, *, query: str, limit: int = 20) -> list[User]:
    """``ILIKE`` is fine at low-hundreds-of-users scale; past ~10k users, switch to pg_trgm +
    GIN."""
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
    """Apply the fields ``body`` sets, in one transaction, with one audit row per field."""
    user = db.query(User).filter(User.id == user_id).with_for_update().first()
    if user is None or user.deleted_at is not None:
        # A link on a tombstoned account would resurrect with the row.
        raise UserNotFoundError("User not found")

    if "x_handle" in body.model_fields_set:
        x_handle = body.x_handle
        if x_handle is not None:
            _assert_x_handle_free(db, x_handle, exclude_user_id=user_id)
            action = "x_handle_linked"
            target = {"user_id": str(user.id), "x_handle": x_handle}
        else:
            action = "x_handle_cleared"
            target = {"user_id": str(user.id)}
        user.x_handle = x_handle
        log_admin_event(db, actor_id=actor_id, action=action, target=target)

    enabled = body.invite_minting
    if enabled is not None and user.is_invite_minting_enabled != enabled:
        user.is_invite_minting_enabled = enabled
        log_admin_event(
            db,
            actor_id=actor_id,
            action="invite_minting_enabled" if enabled else "invite_minting_disabled",
            target={"user_id": str(user.id)},
        )

    try:
        db.commit()
    except IntegrityError as exc:
        # The pre-check races the UNIQUE (a concurrent link or invite redemption can land
        # before commit): surface the same typed 409 instead of a 500.
        db.rollback()
        raise XHandleConflictError("X handle already linked to another user") from exc
    db.refresh(user)
    return user


def soft_delete_event(
    db: Session,
    *,
    actor_id: uuid.UUID,
    event_id: uuid.UUID,
) -> AdminEventDeleteResponse:
    geo = db.query(Event).filter(Event.id == event_id).first()
    if geo is None:
        raise EventNotFoundError("Event not found")
    if geo.deleted_at is None:
        geo.deleted_at = datetime.now(UTC)
        log_admin_event(
            db,
            actor_id=actor_id,
            action="event_soft_deleted",
            target={"event_id": str(geo.id), "title": geo.title},
        )
        db.commit()
    return AdminEventDeleteResponse(
        event_id=geo.id, title=geo.title, mode="soft", deleted_at=geo.deleted_at
    )


def move_takedown(
    db: Session, *, row: Event | Case | Site, hidden: bool, actor_id: uuid.UUID
) -> bool:
    """Stamp or clear one row's ``hidden_at`` and file the ``<table>_hidden`` audit row, or
    ``event_unhidden`` / ``<table>_restored``. No commit. A row already in that state files
    nothing and returns ``False``."""
    if hidden == (row.hidden_at is not None):
        return False
    row.hidden_at = datetime.now(UTC) if hidden else None
    target: dict[str, str]
    if isinstance(row, Event):
        noun, restored, target = "event", "unhidden", {"event_id": str(row.id)}
    elif isinstance(row, Case):
        noun, restored = "case", "restored"
        target = {"case_id": str(row.id), "title": row.title}
    else:
        noun, restored, target = "site", "restored", {"site_id": str(row.id), "name": row.name}
    log_admin_event(
        db,
        actor_id=actor_id,
        action=f"{noun}_hidden" if hidden else f"{noun}_{restored}",
        target=target,
    )
    return True


_TAKEDOWN_NOT_FOUND: dict[type[Case | Site], tuple[type[CodedError], str]] = {
    Case: (CaseNotFoundError, "Case not found"),
    Site: (SiteNotFoundError, "Site not found"),
}


def set_takedown[T: (Case, Site)](
    db: Session, model: type[T], row_id: uuid.UUID, *, hidden: bool, actor_id: uuid.UUID
) -> T:
    """Move one row's takedown either way, by id. Locked like the event a report verdict
    mutates, so this door and the report queue serialize on the row."""
    row = db.query(model).filter(model.id == row_id).populate_existing().with_for_update().first()
    if row is None:
        error, message = _TAKEDOWN_NOT_FOUND[model]
        raise error(message)
    move_takedown(db, row=row, hidden=hidden, actor_id=actor_id)
    db.commit()
    return row


def hard_delete_event(
    db: Session,
    *,
    actor_id: uuid.UUID,
    event_id: uuid.UUID,
) -> AdminEventDeleteResponse:
    """Commit-then-sweep (:func:`services.evidence_intake.sweep_unreferenced`)."""
    geo = db.query(Event).filter(Event.id == event_id).first()
    if geo is None:
        raise EventNotFoundError("Event not found")

    # Read the files and source ids before the cascade fires: every media row, plus the source
    # files a correction dropped, which outlive their rows.
    objects = event_objects(db, geo)
    source_ids = [es.source_id for es in geo.event_sources]

    result = AdminEventDeleteResponse(
        event_id=geo.id, title=geo.title, mode="hard", media_count=len(objects)
    )
    target = {
        "event_id": str(geo.id),
        "title": geo.title,
        "media_count": len(objects),
    }
    db.delete(geo)
    db.flush()
    delete_orphan_sources(db, source_ids)
    log_admin_event(db, actor_id=actor_id, action="event_hard_deleted", target=target)
    db.commit()

    sweep_unreferenced(db, objects, context=f"event {event_id} hard-delete")
    return result


def redact_version(
    db: Session,
    *,
    actor_id: uuid.UUID,
    event_id: uuid.UUID,
    version_no: int,
) -> EventVersion:
    """Blank one filed version of an event in place, keeping its row and number.

    The one write outside an edit that can free evidence: a proof image no readable version and
    no current proof body points at, and a superseded source file this version alone named.
    Both run commit-then-sweep.
    """
    # Locked like a moderation verdict: the prune below reads this event's media and history,
    # so a concurrent edit must not interleave its own proof diff.
    event = (
        db.query(Event)
        .filter(Event.id == event_id, Event.deleted_at.is_(None))
        .populate_existing()
        .with_for_update()
        .first()
    )
    if event is None:
        raise EventNotFoundError("Event not found")
    row = versions.get_version(db, EventVersion, event.id, version_no)
    if row is None:
        raise VersionNotFoundError("Version not found")
    # Read what this version rendered before it is blanked; the flush puts the redaction ahead
    # of the queries below, so neither counts this row as holding a file alive.
    superseded_sources = versions.source_media_of(row.snapshot)
    if not versions.redact_version(db, version=row, actor_id=actor_id):
        return row
    db.flush()

    removed_proofs = prune_unreferenced_proof_media(db, event)
    db.flush()
    freed_sources = orphaned_source_media(db, event, dropped=superseded_sources)
    log_admin_event(
        db,
        actor_id=actor_id,
        action="event_version_redacted",
        target={
            "event_id": str(event.id),
            "version_no": version_no,
            "removed_media_count": len(removed_proofs) + len(freed_sources),
        },
    )
    db.commit()

    context = f"event {event.id} version {version_no} redaction"
    sweep_unreferenced(db, removed_proofs, context=context)
    sweep_snapshot_media(freed_sources, context=context)
    return row


def _hand_over_on_departure(
    db: Session, user: User, *, live_only: bool
) -> tuple[list[Event], set[uuid.UUID]]:
    """Lock the events ``user`` owns, pass each one another live analyst is credited on to the
    earliest of them, and pass the org manager roles ``user`` was the last live holder of.
    Returns the locked events and the ids handed over."""
    # The lock serializes with an invitation being accepted on the same event. Taken before
    # ``deleted_at`` is set, so the hand-over sees these as live.
    query = db.query(Event).filter(Event.owner_id == user.id)
    if live_only:
        query = query.filter(Event.deleted_at.is_(None))
    owned = query.with_for_update().all()
    handed_over = geolocator_credit.hand_over_owned_events(db, owner=user, events=owned)
    # The new owners must reach Postgres before the user row goes, or deleting it would null
    # ``owner_id`` on the rows it no longer owns.
    db.flush()
    organizations.hand_over_manager_roles(db, leaving_user_id=user.id)
    return owned, handed_over


def soft_delete_user(
    db: Session,
    *,
    actor_id: uuid.UUID,
    user_id: uuid.UUID,
) -> AdminUserDeleteResponse:
    """Idempotent on an already-deleted user: same timestamp, no audit row, counts zero."""
    user = db.query(User).filter(User.id == user_id).first()
    if user is None:
        raise UserNotFoundError("User not found")
    if user.deleted_at is not None:
        return AdminUserDeleteResponse(
            user_id=user.id, username=user.username, mode="soft", deleted_at=user.deleted_at
        )

    _, handed_over = _hand_over_on_departure(db, user, live_only=True)

    now = datetime.now(UTC)
    user.deleted_at = now
    # ``get_current_user`` already rejects soft-deleted accounts; bumping ``token_version``
    # also covers paths that fetched the user first, and stops a later un-soft-delete (the
    # column is recoverable) from reviving old sessions.
    bump_token_version(user)
    api_tokens.revoke_all(db, user_id=user.id)
    # Release the X handle: the UNIQUE constraint spans tombstoned rows, so a kept link would
    # 409 every future re-link while the PATCH endpoint refuses tombstoned targets. The audit
    # target records the freed value.
    freed_x_handle = user.x_handle
    user.x_handle = None

    # Cascade to every live event (located and requested). ``deleted_at IS NULL`` leaves earlier
    # timestamps untouched, so the count reflects only what this call flipped.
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
        action="user_soft_deleted",
        target={
            "user_id": str(user.id),
            "username": user.username,
            "cascaded_events": cascaded_events,
            "transferred_events": len(handed_over),
            "freed_x_handle": freed_x_handle,
        },
    )
    db.commit()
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
    """Undo a soft delete: clear ``users.deleted_at`` and restore the events it hid.

    An event the soft delete hid carries the user's own ``deleted_at``; an event soft-deleted
    on its own carries another stamp and stays deleted.
    """
    user = db.query(User).filter(User.id == user_id).with_for_update().first()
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
        db, actor_id=actor_id, action="user_restored", target=result.model_dump(mode="json")
    )
    db.commit()
    return result


def hard_delete_user(
    db: Session,
    *,
    actor_id: uuid.UUID,
    user_id: uuid.UUID,
) -> AdminUserDeleteResponse:
    """GDPR-grade erasure: drop the user, the events only they are credited on, and every S3
    object referenced by the cascade.

    Order matters:

    1. Hand the shared events and the last org manager roles over
       (:func:`_hand_over_on_departure`). A handed-over event keeps its media, versions and
       files, the erased user's uploads included.
    2. Capture S3 keys of the events left (media of all roles), of the source files of the
       account's sites, plus the account's avatar: the cascade would drop those rows before we
       could read them.
    3. Delete each event left manually: ``owner_id`` carries no ``ON DELETE CASCADE``. Each
       ``db.delete`` cascades to that row's media, contributor rows and tags.
    4. Delete the analyst's own approvals; those they placed for an organization stay the
       organization's, with ``reviewer_id`` set to NULL. Delete the user.
       ``password_reset_tokens``, ``api_tokens``, their cases (and memberships), their
       sites (with their sources, contours and links), their invitations and their contributor rows
       on other people's events cascade-drop; ``audit_log.actor_id``, ``invite_codes.used_by_id``
       and ``invite_codes.created_by_id`` flip to NULL, so invite-code rows outlive the user as
       audit trail.
    5. Commit, then sweep S3 (see :func:`services.storage.sweep_keys`).
    """
    user = db.query(User).filter(User.id == user_id).first()
    if user is None:
        raise UserNotFoundError("User not found")

    owned, handed_over = _hand_over_on_departure(db, user, live_only=False)
    deleted_events = [geo for geo in owned if geo.id not in handed_over]

    # 2. Capture every file the deleted events name, the account's staged uploads, the source
    # files of its sites (the owner cascade drops their rows), and its profile picture (personal
    # data on the same erasure request, referenced by nothing else once the row is gone).
    objects: list[StoredObject] = []
    source_ids: list[uuid.UUID] = []
    for geo in deleted_events:
        objects.extend(event_objects(db, geo))
        source_ids.extend(es.source_id for es in geo.event_sources)
    objects.extend(
        upload_object(upload) for upload in db.query(Upload).filter(Upload.uploader_id == user.id)
    )
    objects.extend(owned_site_objects(db, user.id))
    case_source_ids, case_source_objects = owned_case_source_cleanup_targets(db, user.id)
    source_ids.extend(case_source_ids)
    objects.extend(case_source_objects)
    avatar_key = avatar_key_of(user.avatar_url)

    result = AdminUserDeleteResponse(
        user_id=user.id,
        username=user.username,
        mode="hard",
        cascaded_events=len(deleted_events),
        transferred_events=len(handed_over),
        media_count=len(objects),
    )
    target = {
        "user_id": str(user.id),
        "username": user.username,
        "event_count": len(deleted_events),
        "transferred_count": len(handed_over),
        "media_count": len(objects),
    }

    # 3. Drop events manually so their cascades fire before the user row goes.
    for geo in deleted_events:
        db.delete(geo)
    db.flush()

    # 4. The approvals they placed for an organization stay.
    db.execute(
        delete(EventApproval).where(
            EventApproval.reviewer_id == user.id, EventApproval.organization_id.is_(None)
        )
    )
    db.delete(user)
    db.flush()
    delete_orphan_sources(db, source_ids)

    log_admin_event(db, actor_id=actor_id, action="user_hard_deleted", target=target)
    db.commit()

    # 5. Best-effort sweep, after the DB transaction is durable. A file a copy on another
    # event still names stays.
    sweep_unreferenced(db, objects, context=f"user {user_id} hard-delete")
    sweep_keys([avatar_key] if avatar_key else [], context=f"user {user_id} avatar")
    return result


def purge_detected_events(
    db: Session,
    *,
    actor_id: uuid.UUID,
    user_id: uuid.UUID,
) -> AdminPurgeDetectedResponse:
    """``closed`` rows that were once detected stay: the owner acted on them."""
    user = db.query(User).filter(User.id == user_id).first()
    if user is None:
        raise UserNotFoundError("User not found")

    detections = (
        db.query(Event)
        .options(
            selectinload(Event.media),
            selectinload(Event.event_sources)
            .joinedload(EventSource.source)
            .selectinload(Source.media),
        )
        .filter(Event.owner_id == user.id, Event.status == STATUS_DETECTED)
        .all()
    )
    objects: list[StoredObject] = []
    source_ids: list[uuid.UUID] = []
    for detection in detections:
        objects.extend(event_objects(db, detection))
        source_ids.extend(es.source_id for es in detection.event_sources)

    result = AdminPurgeDetectedResponse(
        user_id=user.id,
        username=user.username,
        deleted_events=len(detections),
        media_count=len(objects),
    )
    for detection in detections:
        db.delete(detection)
    db.flush()
    delete_orphan_sources(db, source_ids)
    log_admin_event(
        db,
        actor_id=actor_id,
        action="detected_events_purged",
        target=result.model_dump(mode="json"),
    )
    db.commit()

    sweep_unreferenced(db, objects, context=f"user {user_id} detected purge")
    return result


def detection_quality_stats(db: Session) -> AdminDetectionStatsRead:
    """Two grouped aggregates; :class:`AdminDetectionStatsRead` defines each count."""
    # A bot-opened request carries an ``event_detections`` row too, so the cohort is the
    # model's own predicate rather than a second spelling of it.
    machine = Event.is_machine_detection
    rejected = or_(
        and_(Event.status == STATUS_CLOSED, Event.before_closed_status == STATUS_DETECTED),
        and_(Event.deleted_at.isnot(None), Event.status == STATUS_DETECTED),
    )
    machine_total, machine_rejected = (
        db.query(
            func.count(),
            func.count().filter(rejected),
        )
        .filter(machine)
        .one()
    )

    pending = and_(Event.status == STATUS_DETECTED, Event.deleted_at.is_(None), machine)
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

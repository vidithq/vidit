"""Invite code status, redemption, minting, listing, revocation, and deletion."""

from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, update
from sqlalchemy.orm import Session, joinedload

from app.errors import CodedError
from app.models.archive_import_job import ArchiveImportJob
from app.models.assist_run import AssistRun
from app.models.audit_log import (
    ACTION_INVITE_CREATED,
    ACTION_INVITE_DELETED,
    ACTION_INVITE_REVOKED,
)
from app.models.bot_mention import BlueskyBotMention, BotMention
from app.models.event import STATUS_DRAFT, STATUS_GEOLOCATED, Event
from app.models.invite_code import InviteCode
from app.models.user import User
from app.schemas.admin import AdminInviteCodeRead, AdminInviteRedeemerRead, InviteCodeStatus
from app.schemas.user import AuthorRef
from app.services.assist_reads import user_assist_quota_reads
from app.services.audit import log_admin_event
from app.services.bluesky_api import resolve_handle_best_effort
from app.services.pagination import keyset_before
from app.services.row_locks import lock_row
from app.services.users import (
    assert_bluesky_did_free,
    assert_bluesky_handle_free,
    assert_x_handle_free,
)


class InviteCodeUsedError(CodedError):
    """The code names a redeemer, so its row belongs to the audit trail."""

    code = "invite_code_used"
    status_code = 409


class InviteCodeNotFoundError(CodedError):
    code = "invite_code_not_found"
    status_code = 404


def invite_code_status(invite: InviteCode) -> InviteCodeStatus:
    """``active``, or the reason the code is not. Revocation outranks expiry outranks
    exhaustion."""
    if invite.revoked_at is not None:
        return "revoked"
    if invite.expires_at is not None and invite.expires_at < datetime.now(UTC):
        return "expired"
    if invite.used_at is not None:
        return "exhausted"
    return "active"


def consume_invite_code(db: Session, invite: InviteCode, user_id: uuid.UUID) -> bool:
    """Stamp the code as redeemed; False when another path redeemed it since validation.

    The atomic ``UPDATE ... WHERE used_at IS NULL ... RETURNING`` is the race safety: a
    read-modify-write let two concurrent confirms create two users on one code under READ
    COMMITTED. Doesn't commit, so the user insert and the redemption land atomically.
    """
    stmt = (
        update(InviteCode)
        .where(
            InviteCode.id == invite.id,
            InviteCode.revoked_at.is_(None),
            InviteCode.used_at.is_(None),
        )
        .values(used_by_id=user_id, used_at=datetime.now(UTC))
        .returning(InviteCode.id)
    )
    if db.execute(stmt).scalar_one_or_none() is None:
        return False
    # Refresh so later reads in this transaction see the audit fields.
    db.refresh(invite)
    return True


def generate_invite_code() -> str:
    return secrets.token_urlsafe(16)


def _redeemer_reads(db: Session, users: list[User]) -> dict[uuid.UUID, AdminInviteRedeemerRead]:
    """One grouped aggregate per source, so the invite list stays O(1) queries."""
    if not users:
        return {}
    ids = [u.id for u in users]
    handles = [u.x_handle.lower() for u in users if u.x_handle]
    bsky_dids = [u.bluesky_did for u in users if u.bluesky_did]
    bsky_handles = [
        u.bluesky_handle.lower() for u in users if u.bluesky_handle and not u.bluesky_did
    ]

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
    bsky_by_did: dict[str, int] = (
        {
            did: count
            for did, count in db.query(
                BlueskyBotMention.author_did,
                func.coalesce(func.sum(BlueskyBotMention.created_event_count), 0),
            )
            .filter(BlueskyBotMention.author_did.in_(bsky_dids))
            .group_by(BlueskyBotMention.author_did)
            .all()
        }
        if bsky_dids
        else {}
    )
    bsky_by_handle: dict[str, int] = (
        {
            handle: count
            for handle, count in db.query(
                func.lower(BlueskyBotMention.author_handle),
                func.coalesce(func.sum(BlueskyBotMention.created_event_count), 0),
            )
            .filter(func.lower(BlueskyBotMention.author_handle).in_(bsky_handles))
            .group_by(func.lower(BlueskyBotMention.author_handle))
            .all()
        }
        if bsky_handles
        else {}
    )
    event_rows = (
        db.query(Event.owner_id, Event.status, func.count())
        .filter(
            Event.owner_id.in_(ids),
            Event.deleted_at.is_(None),
            Event.status.in_((STATUS_DRAFT, STATUS_GEOLOCATED)),
        )
        .group_by(Event.owner_id, Event.status)
        .all()
    )
    by_status: dict[tuple[uuid.UUID, str], int] = {
        (owner_id, status_value): count for owner_id, status_value, count in event_rows
    }
    assist_quotas = user_assist_quota_reads(db, users)
    assist_runs: dict[uuid.UUID, int] = {
        user_id: int(count)
        for user_id, count in db.query(AssistRun.user_id, func.count(AssistRun.id))
        .filter(AssistRun.user_id.in_(ids))
        .group_by(AssistRun.user_id)
        .all()
    }

    return {
        u.id: AdminInviteRedeemerRead(
            user_id=u.id,
            username=u.username,
            email=u.email,
            is_admin=u.is_admin,
            x_handle=u.x_handle,
            bluesky_handle=u.bluesky_handle,
            bluesky_did=u.bluesky_did,
            is_invite_minting_enabled=u.is_invite_minting_enabled,
            assist_quota=assist_quotas.get(u.id),
            archives_imported=archives.get(u.id, 0),
            bot_detection_count=(
                (bot_by_handle.get(u.x_handle.lower(), 0) if u.x_handle else 0)
                + (
                    bsky_by_did.get(u.bluesky_did, 0)
                    if u.bluesky_did
                    else (
                        bsky_by_handle.get(u.bluesky_handle.lower(), 0) if u.bluesky_handle else 0
                    )
                )
            ),
            draft_count=by_status.get((u.id, STATUS_DRAFT), 0),
            geolocated_count=by_status.get((u.id, STATUS_GEOLOCATED), 0),
            assist_run_count=assist_runs.get(u.id, 0),
            last_seen_at=u.last_seen_at,
            deleted_at=u.deleted_at,
        )
        for u in users
    }


def serialize_invite_codes(db: Session, invites: list[InviteCode]) -> list[AdminInviteCodeRead]:
    redeemers = _redeemer_reads(db, [i.used_by_user for i in invites if i.used_by_user is not None])
    result: list[AdminInviteCodeRead] = []
    for invite in invites:
        status = invite_code_status(invite)
        result.append(
            AdminInviteCodeRead(
                id=invite.id,
                code=invite.code,
                expires_at=invite.expires_at,
                created_at=invite.created_at,
                status=status,
                redeemer=redeemers.get(invite.used_by_id) if invite.used_by_id else None,
                used_at=invite.used_at,
                x_handle=invite.x_handle,
                bluesky_handle=invite.bluesky_handle,
                bluesky_did=invite.bluesky_did,
                sponsor=(
                    AuthorRef.model_validate(invite.created_by_user)
                    if invite.created_by_user is not None
                    else None
                ),
                can_revoke=status == "active",
                can_delete=invite.used_by_id is None,
            )
        )
    return result


def serialize_invite_code(db: Session, invite: InviteCode) -> AdminInviteCodeRead:
    return serialize_invite_codes(db, [invite])[0]


def mint_invite_code(
    db: Session,
    *,
    actor_id: uuid.UUID,
    action: str,
    x_handle: str | None,
    bluesky_handle: str | None = None,
    bluesky_did: str | None = None,
    expires_at: datetime | None = None,
    created_by_id: uuid.UUID | None = None,
) -> InviteCode:
    """Add a single-use code with its audit row, and commit."""
    invite = InviteCode(
        code=generate_invite_code(),
        expires_at=expires_at,
        x_handle=x_handle,
        bluesky_handle=bluesky_handle,
        bluesky_did=bluesky_did,
        created_by_id=created_by_id,
    )
    db.add(invite)
    db.flush()
    target = {"invite_code_id": str(invite.id)}
    if x_handle is not None:
        target["x_handle"] = x_handle
    if bluesky_handle is not None:
        target["bluesky_handle"] = bluesky_handle
    if bluesky_did is not None:
        target["bluesky_did"] = bluesky_did
    log_admin_event(db, actor_id=actor_id, action=action, target=target)
    db.commit()
    return invite


def create_invite_code(
    db: Session,
    *,
    actor_id: uuid.UUID,
    expires_in_days: int | None,
    x_handle: str | None = None,
    bluesky_handle: str | None = None,
    bluesky_did: str | None = None,
) -> InviteCode:
    if x_handle is not None:
        assert_x_handle_free(db, x_handle)
    resolved_did = bluesky_did
    if bluesky_handle is not None:
        assert_bluesky_handle_free(db, bluesky_handle)
        if resolved_did is None:
            resolved_did = resolve_handle_best_effort(bluesky_handle)
    if resolved_did is not None:
        assert_bluesky_did_free(db, resolved_did)
    return mint_invite_code(
        db,
        actor_id=actor_id,
        action=ACTION_INVITE_CREATED,
        x_handle=x_handle,
        bluesky_handle=bluesky_handle,
        bluesky_did=resolved_did,
        expires_at=(
            datetime.now(UTC) + timedelta(days=expires_in_days) if expires_in_days else None
        ),
    )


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
        query = query.filter(keyset_before((InviteCode.created_at, InviteCode.id), cursor))
    return query.limit(limit + 1).all()


def revoke_invite_code(
    db: Session,
    *,
    actor_id: uuid.UUID,
    invite_code_id: uuid.UUID | None = None,
    invite: InviteCode | None = None,
) -> InviteCode:
    if invite is None:
        assert invite_code_id is not None
        invite = lock_row(db, InviteCode, InviteCode.id == invite_code_id).first()
    if invite is None:
        raise InviteCodeNotFoundError("Invite code not found")
    # Idempotent: keep the original ``revoked_at`` and skip the audit append.
    if invite.revoked_at is not None:
        return invite
    invite.revoked_at = datetime.now(UTC)
    log_admin_event(
        db,
        actor_id=actor_id,
        action=ACTION_INVITE_REVOKED,
        target={"invite_code_id": str(invite.id)},
    )
    db.commit()
    return invite


def delete_invite_code(
    db: Session,
    *,
    actor_id: uuid.UUID,
    invite_code_id: uuid.UUID,
) -> None:
    """Drop an unused invite code; 404 when unknown, 409 once redeemed."""
    invite = lock_row(db, InviteCode, InviteCode.id == invite_code_id).first()
    if invite is None:
        raise InviteCodeNotFoundError("Invite code not found")
    if invite.used_by_id is not None:
        raise InviteCodeUsedError("A redeemed invite code cannot be deleted")
    log_admin_event(
        db,
        actor_id=actor_id,
        action=ACTION_INVITE_DELETED,
        target={"invite_code_id": str(invite.id), "code": invite.code},
    )
    db.delete(invite)
    db.commit()

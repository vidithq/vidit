"""Analyst profile writes and X handle uniqueness checks.

Setting an avatar is ordered: store the image, point the column at it, commit,
then sweep the old object (see :func:`app.services.storage.sweep_keys`).
"""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from app.errors import CodedError
from app.models.user import User
from app.schemas.user import UserUpdate
from app.services.row_locks import lock_row
from app.services.storage import (
    avatar_key_of,
    sweep_keys,
    upload_avatar_image,
)


class AvatarError(CodedError):
    code: str = "invalid_avatar"
    status_code = 422


class UserNotFoundError(CodedError):
    code = "user_not_found"
    status_code = 404


class XHandleConflictError(CodedError):
    code = "x_handle_conflict"
    status_code = 409


class BlueskyHandleConflictError(CodedError):
    code = "bluesky_handle_conflict"
    status_code = 409


def get_live_by_username(db: Session, username: str) -> User | None:
    return db.query(User).filter(User.username == username, User.is_live).first()


def is_x_handle_taken(
    db: Session, x_handle: str, *, exclude_user_id: uuid.UUID | None = None
) -> bool:
    """Whether an analyst already carries ``x_handle``. Soft-deleted users count because
    ``users.x_handle`` is UNIQUE across every row."""
    analyst = db.query(User.id).filter(User.x_handle == x_handle)
    if exclude_user_id is not None:
        analyst = analyst.filter(User.id != exclude_user_id)
    return analyst.first() is not None


def assert_x_handle_free(
    db: Session, x_handle: str, *, exclude_user_id: uuid.UUID | None = None
) -> None:
    if is_x_handle_taken(db, x_handle, exclude_user_id=exclude_user_id):
        raise XHandleConflictError("x_handle is already linked to another account")


def is_bluesky_handle_taken(
    db: Session, bluesky_handle: str, *, exclude_user_id: uuid.UUID | None = None
) -> bool:
    analyst = db.query(User.id).filter(User.bluesky_handle == bluesky_handle)
    if exclude_user_id is not None:
        analyst = analyst.filter(User.id != exclude_user_id)
    return analyst.first() is not None


def assert_bluesky_handle_free(
    db: Session, bluesky_handle: str, *, exclude_user_id: uuid.UUID | None = None
) -> None:
    if is_bluesky_handle_taken(db, bluesky_handle, exclude_user_id=exclude_user_id):
        raise BlueskyHandleConflictError("bluesky_handle is already linked to another account")


def is_bluesky_did_taken(
    db: Session, bluesky_did: str, *, exclude_user_id: uuid.UUID | None = None
) -> bool:
    analyst = db.query(User.id).filter(User.bluesky_did == bluesky_did)
    if exclude_user_id is not None:
        analyst = analyst.filter(User.id != exclude_user_id)
    return analyst.first() is not None


def assert_bluesky_did_free(
    db: Session, bluesky_did: str, *, exclude_user_id: uuid.UUID | None = None
) -> None:
    if is_bluesky_did_taken(db, bluesky_did, exclude_user_id=exclude_user_id):
        raise BlueskyHandleConflictError("bluesky_did is already linked to another account")


def apply_profile_update(owner: User, body: UserUpdate) -> None:
    """Apply the fields ``body`` sets. ``external_links`` replaces the whole
    object, and per-platform nulls are dropped so the JSONB stays sparse."""
    update_data = body.model_dump(exclude_unset=True)
    if "bio" in update_data:
        owner.bio = update_data["bio"]
    if "external_links" in update_data:
        links = update_data["external_links"] or {}
        owner.external_links = {k: v for k, v in links.items() if v is not None}


def update_profile(db: Session, *, user: User, body: UserUpdate) -> User:
    apply_profile_update(user, body)
    db.commit()
    db.refresh(user)
    return user


def _sweep_replaced_avatar(url: str | None) -> None:
    """Delete the object a replaced ``avatar_url`` pointed at, if we minted it."""
    key = avatar_key_of(url)
    if key is None:
        return
    sweep_keys([key], context="avatar replaced")


def _lock_owner(db: Session, owner: User) -> User:
    locked = lock_row(db, User, User.id == owner.id).first()
    if locked is None or not locked.is_live:
        raise UserNotFoundError("User not found")
    return locked


def set_avatar(db: Session, *, owner: User, data: bytes, content_type: str | None) -> User:
    try:
        result = upload_avatar_image(data, content_type, owner.id)
    except ValueError as exc:
        raise AvatarError(str(exc)) from exc

    try:
        locked = _lock_owner(db, owner)
        previous = locked.avatar_url
        locked.avatar_url = result.url
        db.commit()
    except Exception:
        # The object landed before the row did: sweep it so no orphan stays.
        db.rollback()
        sweep_keys([result.key], context="avatar commit failed")
        raise
    _sweep_replaced_avatar(previous)
    return locked


def clear_avatar(db: Session, *, owner: User) -> User:
    locked = _lock_owner(db, owner)
    previous = locked.avatar_url
    locked.avatar_url = None
    db.commit()
    _sweep_replaced_avatar(previous)
    return locked

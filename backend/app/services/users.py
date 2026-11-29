"""Profile writes shared by an analyst's own account and an organization, and the X handle
namespace they share.

Setting an avatar is ordered: store the image, point the column at it, commit,
then sweep the old object (see :func:`app.services.storage.sweep_keys`).
"""

from __future__ import annotations

import uuid
from typing import Any, Literal, Protocol

from sqlalchemy.orm import Session

from app.errors import CodedError, OrganizationNotFoundError
from app.models.organization import Organization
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


class ProfileOwner(Protocol):
    """A row with a public profile: ``users`` or ``organizations``."""

    id: uuid.UUID
    bio: str | None
    avatar_url: str | None
    external_links: dict[str, Any]


def get_live_by_username(db: Session, username: str) -> User | None:
    return db.query(User).filter(User.username == username, User.is_live).first()


def x_handle_holder(
    db: Session, x_handle: str, *, exclude_user_id: uuid.UUID | None = None
) -> Literal["analyst", "organization"] | None:
    """Who already carries ``x_handle``, if anyone. Analysts and organizations share one
    namespace, so the bot never credits a handle to two owners; no database constraint spans the
    two tables, so every write checks here. Soft-deleted users count: ``users.x_handle`` is
    UNIQUE across every row."""
    analyst = db.query(User.id).filter(User.x_handle == x_handle)
    if exclude_user_id is not None:
        analyst = analyst.filter(User.id != exclude_user_id)
    if analyst.first() is not None:
        return "analyst"
    if db.query(Organization.id).filter(Organization.x_handle == x_handle).first() is not None:
        return "organization"
    return None


def assert_x_handle_free(
    db: Session, x_handle: str, *, exclude_user_id: uuid.UUID | None = None
) -> None:
    holder = x_handle_holder(db, x_handle, exclude_user_id=exclude_user_id)
    if holder == "analyst":
        raise XHandleConflictError("x_handle is already linked to another account")
    if holder == "organization":
        raise XHandleConflictError("x_handle is already linked to an organization")


def apply_profile_update(owner: ProfileOwner, body: UserUpdate) -> None:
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


def _lock_owner[Owner: ProfileOwner](db: Session, owner: Owner) -> Owner:
    if isinstance(owner, User):
        locked: Any = lock_row(db, User, User.id == owner.id).first()
        if locked is None or not locked.is_live:
            raise UserNotFoundError("User not found")
        return locked
    if isinstance(owner, Organization):
        locked = lock_row(db, Organization, Organization.id == owner.id).first()
        if locked is None:
            raise OrganizationNotFoundError("Organization not found")
        return locked
    raise TypeError(f"Unsupported profile owner: {type(owner).__name__}")


def set_avatar[Owner: ProfileOwner](
    db: Session, *, owner: Owner, data: bytes, content_type: str | None
) -> Owner:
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


def clear_avatar[Owner: ProfileOwner](db: Session, *, owner: Owner) -> Owner:
    locked = _lock_owner(db, owner)
    previous = locked.avatar_url
    locked.avatar_url = None
    db.commit()
    _sweep_replaced_avatar(previous)
    return locked

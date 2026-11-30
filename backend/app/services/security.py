"""Stateless password hashing, token digest helpers, and session JWT primitives."""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import bcrypt
import jwt
from sqlalchemy.orm import Session

from app.config import settings
from app.models.user import User
from app.schemas.auth import BCRYPT_MAX_BYTES
from app.services.row_locks import lock_row

JWT_ALGORITHM = "HS256"


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, hashed: str) -> bool:
    # ``surrogatepass`` keeps a lone surrogate from raising; it matches no hash, so it ends as a
    # mismatch.
    encoded = password.encode("utf-8", "surrogatepass")
    # bcrypt raises past BCRYPT_MAX_BYTES and no password is that long, so it is a mismatch.
    # It still pays one bcrypt check, so it costs what a wrong password costs.
    matches = bcrypt.checkpw(encoded[:BCRYPT_MAX_BYTES], hashed.encode("utf-8"))
    return matches and len(encoded) <= BCRYPT_MAX_BYTES


def hash_token(token: str) -> str:
    """Tokens are high-entropy random secrets, so a fast hash is enough: a read-only DB leak
    hands over only digests, and there is no low-entropy password to slow down."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def mint_token() -> tuple[str, str]:
    """A fresh single-use token and its digest for storage. 32 bytes is 256 bits of entropy."""
    raw = secrets.token_urlsafe(32)
    return raw, hash_token(raw)


# Pre-computed at import so /login pays one bcrypt even when the email matched no live user;
# otherwise those branches return faster than a wrong password and leak account state via
# timing. Bumping ``gensalt()`` cost needs a re-hash-on-login migration, since legacy hashes
# verify faster at the old cost.
DUMMY_PASSWORD_HASH = hash_password("dummy-password-for-timing-equalisation")


def create_access_token(user: User) -> str:
    """``get_current_user`` 401s on a ``tv`` claim other than ``token_version``, so bumping it
    invalidates every outstanding session at once."""
    expire = datetime.now(UTC) + timedelta(minutes=settings.jwt_expire_minutes)
    payload = {"sub": str(user.id), "exp": expire, "tv": user.token_version}
    return jwt.encode(payload, settings.jwt_secret, algorithm=JWT_ALGORITHM)


def decode_session_token_with_reason(token: str) -> tuple[dict[str, Any] | None, str | None]:
    """The payload, or None and PyJWT's message for the failure. The reason is for a log line
    only: on the wire it would tell an attacker whether a leaked token is live or expired."""
    try:
        return jwt.decode(token, settings.jwt_secret, algorithms=[JWT_ALGORITHM]), None
    except jwt.InvalidTokenError as exc:
        return None, str(exc)


def decode_session_token(token: str) -> dict[str, Any] | None:
    """Claims are returned unchecked: the account behind ``sub`` may be soft-deleted,
    deactivated or carry a stale ``tv``, which ``dependencies.get_current_user`` enforces."""
    payload, _reason = decode_session_token_with_reason(token)
    return payload


def session_subject(payload: dict[str, Any]) -> uuid.UUID | None:
    """The account id in a decoded session's ``sub``, or None when it is not one."""
    sub = payload.get("sub")
    if not isinstance(sub, str):
        return None
    try:
        return uuid.UUID(sub)
    except ValueError:
        return None


def bump_token_version(db: Session, user: User) -> None:
    """Lock ``user`` and bump ``token_version`` to invalidate every outstanding session. Caller commits."""
    locked = lock_row(db, User, User.id == user.id).one()
    locked.token_version = locked.token_version + 1


def maybe_promote_admin(user: User) -> bool:
    """Flip ``is_admin`` on when the email is in ADMIN_EMAILS; True when that wrote."""
    if user.is_admin:
        return False
    if user.email.lower() not in settings.admin_emails_list:
        return False
    user.is_admin = True
    return True

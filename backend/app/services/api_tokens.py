"""Personal API tokens: mint, list, revoke, and authenticate a bearer request.

A token is ``vdt_`` plus 40 URL-safe random characters. Only its sha256 is stored
(``services/auth.hash_token``), so authentication looks the row up by digest: the lookup
compares digests, never the secret. A token acts as its account only on the routes listed in
``dependencies.API_TOKEN_ALLOWED_ROUTES`` (enforced by ``dependencies.enforce_api_token_allowlist``),
and it dies with the account and at a password change or reset (:func:`revoke_all`).
"""

from __future__ import annotations

import hmac
import logging
import secrets
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.database import SessionLocal
from app.errors import CodedError
from app.models.api_token import ApiToken
from app.models.audit_log import ACTION_API_TOKEN_CREATED, ACTION_API_TOKEN_REVOKED
from app.models.user import User
from app.services import audit
from app.services.row_locks import lock_row
from app.services.security import hash_token

logger = logging.getLogger(__name__)

TOKEN_PREFIX = "vdt_"
# ``token_urlsafe(30)`` encodes 30 random bytes as exactly 40 characters.
_SECRET_BYTES = 30
_TOKEN_LENGTH = len(TOKEN_PREFIX) + 40
# The characters ``ApiToken.prefix`` keeps for display.
_DISPLAY_LENGTH = len(TOKEN_PREFIX) + 8

MAX_ACTIVE_TOKENS_PER_USER = 10
# How stale ``last_used_at`` may get before a request rewrites it.
LAST_USED_THROTTLE = timedelta(minutes=1)


class ApiTokenError(CodedError):
    code: str


class TokenLimitError(ApiTokenError):
    code = "token_limit"
    status_code = 409


class TokenNotFoundError(ApiTokenError):
    code = "token_not_found"
    status_code = 404


def _new_secret() -> str:
    return TOKEN_PREFIX + secrets.token_urlsafe(_SECRET_BYTES)


def mint(db: Session, *, user: User, name: str) -> tuple[ApiToken, str]:
    """Create a token for ``user``; returns the row and the secret, which nothing stores.

    The account row is locked so two concurrent mints cannot both pass the cap. Raises
    :class:`TokenLimitError` past :data:`MAX_ACTIVE_TOKENS_PER_USER`. Commits.
    """
    lock_row(db, User, User.id == user.id).one()
    held = db.scalar(select(func.count(ApiToken.id)).where(ApiToken.user_id == user.id)) or 0
    if held >= MAX_ACTIVE_TOKENS_PER_USER:
        db.rollback()
        raise TokenLimitError(
            f"An account holds at most {MAX_ACTIVE_TOKENS_PER_USER} API tokens; revoke one first."
        )
    secret = _new_secret()
    row = ApiToken(
        user_id=user.id,
        name=name,
        token_hash=hash_token(secret),
        prefix=secret[:_DISPLAY_LENGTH],
    )
    db.add(row)
    audit.log_auth_event(db, action=ACTION_API_TOKEN_CREATED, user_id=user.id)
    db.commit()
    db.refresh(row)
    return row, secret


def list_tokens(db: Session, *, user: User) -> list[ApiToken]:
    return list(
        db.scalars(
            select(ApiToken)
            .where(ApiToken.user_id == user.id)
            .order_by(ApiToken.created_at.desc(), ApiToken.id)
        )
    )


def revoke(db: Session, *, user: User, token_id: uuid.UUID) -> None:
    """Delete one of ``user``'s tokens; the next request that sends it gets a 401. Commits.

    Raises :class:`TokenNotFoundError` for an id that is unknown or another account's.
    """
    row = db.get(ApiToken, token_id)
    if row is None or row.user_id != user.id:
        raise TokenNotFoundError("No such API token")
    db.delete(row)
    audit.log_auth_event(db, action=ACTION_API_TOKEN_REVOKED, user_id=user.id)
    db.commit()


def revoke_all(db: Session, *, user_id: uuid.UUID) -> None:
    """Delete every token of the account. Staged, not committed: the caller's credential
    change and this land together."""
    db.query(ApiToken).filter(ApiToken.user_id == user_id).delete(synchronize_session=False)


def _digest(raw: str) -> str | None:
    """The stored digest of a well-formed token, or ``None`` for a value that cannot be one."""
    if len(raw) != _TOKEN_LENGTH or not raw.startswith(TOKEN_PREFIX):
        return None
    return hash_token(raw)


def authenticate(db: Session, raw: str) -> ApiToken | None:
    """The live token ``raw`` names, with its account loaded, or ``None``.

    ``None`` covers a malformed value, an unknown or revoked token and an account that can no
    longer sign in, so the caller answers one opaque 401. ``last_used_at`` moves at most once
    per :data:`LAST_USED_THROTTLE`, best-effort.
    """
    digest = _digest(raw)
    if digest is None:
        return None
    row = db.scalar(
        select(ApiToken).options(joinedload(ApiToken.user)).where(ApiToken.token_hash == digest)
    )
    if row is None or not hmac.compare_digest(row.token_hash, digest):
        return None
    user = row.user
    if not user.is_active or user.deleted_at is not None:
        return None
    now = datetime.now(UTC)
    if row.last_used_at is None or now - row.last_used_at >= LAST_USED_THROTTLE:
        try:
            row.last_used_at = now
            db.commit()
        except Exception as exc:  # noqa: BLE001 (a missed stamp must not fail the request)
            logger.warning("api token touch failed: token_id=%s err=%s", row.id, exc)
            db.rollback()
    return row


def user_id_of(raw: str) -> str | None:
    """The account id a token names, for a rate-limit bucket; ``None`` when it names none.

    Opens its own session: the limiter keys a request before any route dependency runs.
    """
    digest = _digest(raw)
    if digest is None:
        return None
    with SessionLocal() as db:
        user_id = db.scalar(select(ApiToken.user_id).where(ApiToken.token_hash == digest))
    return str(user_id) if user_id is not None else None

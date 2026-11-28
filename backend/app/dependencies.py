import logging
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import Cookie, Depends, HTTPException, Query, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from psycopg2.errors import LockNotAvailable
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.errors import CodedError
from app.models.user import User
from app.services import api_tokens
from app.services.auth import decode_session_token, session_subject
from app.services.auth_cookies import SESSION_COOKIE

logger = logging.getLogger(__name__)

# How stale ``users.last_seen_at`` may get before a request rewrites it, so the
# hot path doesn't pay an UPDATE + commit per request.
LAST_SEEN_THROTTLE = timedelta(minutes=15)


class LockTimeoutError(CodedError):
    code = "lock_timeout"
    status_code = 409


def get_db() -> Generator[Session]:
    db = SessionLocal()
    try:
        yield db
    except OperationalError as exc:
        # A statement outwaited ``database.LOCK_TIMEOUT_MS`` behind another
        # transaction: retryable, not a server fault.
        if not isinstance(exc.orig, LockNotAvailable):
            raise
        logger.warning("Lock wait timed out: %s", exc.orig.diag.context)
        raise LockTimeoutError(
            "Another request is changing this record. Try again in a moment."
        ) from exc
    finally:
        db.close()


DB = Annotated[Session, Depends(get_db)]


def _touch_last_seen(db: Session, user: User) -> None:
    """Stamp ``users.last_seen_at``, at most once per ``LAST_SEEN_THROTTLE``.

    Best-effort and never raises: a failed stamp is a blind spot, while raising
    would 500 a legitimate request. Rolls back instead of using a savepoint (as
    ``services/audit.log_auth_event`` does) because no route transaction is open.
    """
    now = datetime.now(UTC)
    seen = user.last_seen_at
    if seen is not None and now - seen < LAST_SEEN_THROTTLE:
        return
    try:
        user.last_seen_at = now
        db.commit()
    except Exception as exc:  # noqa: BLE001 (see the docstring)
        logger.warning("last_seen touch failed: user_id=%s err=%s", user.id, exc)
        db.rollback()


# A personal API token (``services/api_tokens``). ``auto_error=False``: a request without one
# falls back to the session cookie.
bearer_scheme = HTTPBearer(
    auto_error=False,
    scheme_name="ApiToken",
    description="A personal API token from `POST /auth/tokens`, sent as `Bearer vdt_...`.",
)


def _token_user(db: Session, raw: str) -> User:
    token = api_tokens.authenticate(db, raw)
    if token is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "invalid_token", "message": "The API token is invalid or revoked."},
            headers={"WWW-Authenticate": "Bearer"},
        )
    user: User = token.user
    _touch_last_seen(db, user)
    return user


def get_current_user(
    db: DB,
    session_cookie: str | None = Cookie(default=None, alias=SESSION_COOKIE),
    bearer: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> User:
    # ``CSRFMiddleware`` refuses a request that carries both, so at most one is set here.
    if bearer is not None:
        return _token_user(db, bearer.credentials)
    if not session_cookie:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )
    # One opaque 401 for every decode failure so a probe can't tell whether a
    # leaked token is live.
    payload = decode_session_token(session_cookie)
    if payload is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
    user_id = session_subject(payload)
    token_version = payload.get("tv")
    if user_id is None or not isinstance(token_version, int):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")

    user = db.query(User).filter(User.id == user_id).first()
    # Soft-deleted accounts are rejected like deactivated ones, at the next request.
    if user is None or not user.is_live:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")
    # A JWT minted before the last invalidation event (logout / password change
    # / reset / soft-delete) has a stale ``tv``; opaque 401 as above.
    if token_version != user.token_version:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
    # Stamped here, not at login: a session lasts ``jwt_expire_minutes`` and
    # register-confirm opens one without a login row.
    _touch_last_seen(db, user)
    return user


def get_current_user_optional(
    db: DB,
    session_cookie: str | None = Cookie(default=None, alias=SESSION_COOKIE),
    bearer: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> User | None:
    """For public reads that personalize, such as ``is_following``.

    A bad API token still 401s: a client that sent one must not read as anonymous unawares.
    """
    if bearer is not None:
        return _token_user(db, bearer.credentials)
    try:
        return get_current_user(db, session_cookie, None)
    except HTTPException:
        return None


CurrentUser = Annotated[User, Depends(get_current_user)]
OptionalUser = Annotated[User | None, Depends(get_current_user_optional)]


class TokenCannotManageTokensError(CodedError):
    code = "token_cannot_manage_tokens"
    status_code = 403


class TokenNotAllowedError(CodedError):
    code = "token_not_allowed"
    status_code = 403


def _refuse_token(error_cls: type[CodedError], message: str):
    def dependency(bearer: HTTPAuthorizationCredentials | None = Depends(bearer_scheme)) -> None:
        if bearer is not None:
            raise error_cls(message)

    return dependency


# A token cannot mint or revoke tokens, so a leaked one cannot entrench itself.
refuse_token_management = _refuse_token(
    TokenCannotManageTokensError, "Manage API tokens from a signed-in session."
)
# Mounted on the whole ``/admin`` router.
refuse_token_on_admin = _refuse_token(
    TokenNotAllowedError, "Admin routes take a signed-in session, not an API token."
)


def require_admin(current_user: CurrentUser) -> User:
    """403, not 404, for non-admins: the route exists."""
    if not current_user.is_admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin access required")
    return current_user


AdminUser = Annotated[User, Depends(require_admin)]
Cursor = Annotated[str | None, Query(description="Opaque cursor from a Link: rel=next header")]

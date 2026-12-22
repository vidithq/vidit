import logging
import uuid
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import Cookie, Depends, HTTPException, Query, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from psycopg2.errors import LockNotAvailable
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.errors import CodedError, NotAuthenticatedError, TermsNotAcceptedError
from app.models.user import User
from app.services import api_tokens
from app.services.auth_cookies import SESSION_COOKIE, TOKEN_USER_ID_ATTR, extract_bearer_token
from app.services.security import decode_session_token, session_subject

logger = logging.getLogger(__name__)

# How stale ``users.last_seen_at`` may get before a request rewrites it, so the
# hot path doesn't pay an UPDATE + commit per request.
LAST_SEEN_THROTTLE = timedelta(minutes=15)

# Token management routes reject Bearer tokens with ``token_cannot_manage_tokens`` so a leaked
# token cannot mint its own successor or revoke its owner's other tokens.
API_TOKEN_MANAGEMENT_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("POST", "/api/v1/auth/tokens"),
        ("GET", "/api/v1/auth/tokens"),
        ("DELETE", "/api/v1/auth/tokens/{token_id}"),
    }
)

# Explicit allowlist of routes that accept personal API tokens. Every other route rejects
# ``Authorization: Bearer`` with 403 ``token_not_allowed``. No DELETE route is permitted.
API_TOKEN_ALLOWED_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        # Identity
        ("GET", "/api/v1/auth/me"),
        # Events and media staging
        ("GET", "/api/v1/events"),
        ("GET", "/api/v1/events/points"),
        ("GET", "/api/v1/events/points/columns"),
        ("GET", "/api/v1/events/points/ids"),
        ("GET", "/api/v1/events/{event_id}"),
        ("GET", "/api/v1/events/{event_id}/versions"),
        ("GET", "/api/v1/events/{event_id}/versions/{version_no}"),
        ("POST", "/api/v1/events"),
        ("POST", "/api/v1/events/{event_id}/versions"),
        ("POST", "/api/v1/uploads"),
        # Cases
        ("GET", "/api/v1/cases/{case_id}"),
        ("GET", "/api/v1/cases/{case_id}/events"),
        ("GET", "/api/v1/users/{username}/cases"),
        ("POST", "/api/v1/cases"),
        ("PATCH", "/api/v1/cases/{case_id}"),
        ("POST", "/api/v1/cases/{case_id}/events"),
        ("PUT", "/api/v1/cases/{case_id}/events/{event_id}"),
        # Sources
        ("GET", "/api/v1/sources"),
        ("GET", "/api/v1/sources/{source_id}"),
        ("GET", "/api/v1/users/{username}/sources"),
        ("POST", "/api/v1/sources"),
        ("PATCH", "/api/v1/sources/{source_id}"),
        ("POST", "/api/v1/sources/probe"),
        # OSA exchange
        ("GET", "/api/v1/events/osa"),
        ("GET", "/api/v1/events/{event_id}/osa"),
        ("GET", "/api/v1/cases/{case_id}/osa"),
        ("GET", "/api/v1/sources/{source_id}/osa"),
        ("POST", "/api/v1/osa/import"),
        # Read-only taxonomy and search
        ("GET", "/api/v1/conflicts"),
        ("GET", "/api/v1/conflicts/suggested"),
        ("GET", "/api/v1/tags"),
        ("GET", "/api/v1/tags/suggested"),
        ("GET", "/api/v1/search"),
        ("GET", "/api/v1/search/sections"),
        ("GET", "/api/v1/search/dates"),
        ("GET", "/api/v1/search/authors"),
    }
)


# State-changing routes open to an account that has not accepted the Terms of Service in force:
# accept them, secure the account, and quiet its notifications.
TERMS_EXEMPT_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("POST", "/api/v1/terms/acceptance"),
        ("POST", "/api/v1/auth/change-password"),
        ("DELETE", "/api/v1/auth/tokens/{token_id}"),
        ("PATCH", "/api/v1/users/me/preferences"),
        ("POST", "/api/v1/notifications/read"),
        ("DELETE", "/api/v1/notifications/{notification_id}"),
    }
)
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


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
    except Exception as exc:
        logger.warning("last_seen touch failed: user_id=%s err=%s", user.id, exc)
        db.rollback()


# A personal API token (``services/api_tokens``). ``auto_error=False``: a request without one
# falls back to the session cookie.
bearer_scheme = HTTPBearer(
    auto_error=False,
    scheme_name="ApiToken",
    description="A personal API token from `POST /auth/tokens`, sent as `Bearer vdt_...`.",
)


INVALID_TOKEN_CODE = "invalid_token"


class InvalidSessionError(CodedError):
    code = "invalid_session"
    status_code = 401


class AdminRequiredError(CodedError):
    code = "admin_required"
    status_code = 403


def _token_user(db: Session, raw: str) -> User:
    token = api_tokens.authenticate(db, raw)
    if token is None:
        # Framework HTTPException kept to attach the RFC 6750 ``WWW-Authenticate: Bearer`` header.
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": INVALID_TOKEN_CODE, "message": "The API token is invalid or revoked."},
            headers={"WWW-Authenticate": "Bearer"},
        )
    user: User = token.user
    _touch_last_seen(db, user)
    return user


def _resolve_bearer_user(request: Request, db: Session, raw: str) -> User:
    cached_id: uuid.UUID | None = getattr(request.state, TOKEN_USER_ID_ATTR, None)
    if cached_id is not None:
        user = db.get(User, cached_id)
        if user is not None and user.is_live:
            return user
    return _token_user(db, raw)


def _route_key(request: Request) -> tuple[str, str]:
    return request.method.upper(), getattr(request.scope.get("route"), "path", "")


def _require_terms(user: User) -> None:
    if user.needs_terms_acceptance:
        raise TermsNotAcceptedError("Accept the Terms of Service on the site to keep contributing.")


def _authenticate(
    request: Request,
    db: Session,
    session_cookie: str | None,
    bearer: HTTPAuthorizationCredentials | None,
) -> User:
    # ``CSRFMiddleware`` refuses a request that carries both, so at most one is set here.
    if bearer is not None:
        return _resolve_bearer_user(request, db, bearer.credentials)
    if not session_cookie:
        raise NotAuthenticatedError("Not authenticated")
    # One opaque 401 for every decode failure so a probe can't tell whether a
    # leaked token is live.
    payload = decode_session_token(session_cookie)
    if payload is None:
        raise InvalidSessionError("Invalid token")
    user_id = session_subject(payload)
    token_version = payload.get("tv")
    if user_id is None or not isinstance(token_version, int):
        raise InvalidSessionError("Invalid token")

    user = db.query(User).filter(User.id == user_id).first()
    # Soft-deleted accounts are rejected like deactivated ones, at the next request.
    if user is None or not user.is_live:
        raise InvalidSessionError("User not found")
    # A JWT minted before the last invalidation event (logout / password change
    # / reset / soft-delete) has a stale ``tv``; opaque 401 as above.
    if token_version != user.token_version:
        raise InvalidSessionError("Invalid token")
    # Stamped here, not at login: a session lasts ``jwt_expire_minutes`` and
    # register-confirm opens one without a login row.
    _touch_last_seen(db, user)
    return user


def get_current_user(
    request: Request,
    db: DB,
    session_cookie: str | None = Cookie(default=None, alias=SESSION_COOKIE),
    bearer: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> User:
    user = _authenticate(request, db, session_cookie, bearer)
    key = _route_key(request)
    if key[0] not in _SAFE_METHODS and key not in TERMS_EXEMPT_ROUTES:
        _require_terms(user)
    return user


def get_current_user_optional(
    request: Request,
    db: DB,
    session_cookie: str | None = Cookie(default=None, alias=SESSION_COOKIE),
    bearer: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> User | None:
    """For public reads that personalize, such as ``is_following``.

    A bad API token still 401s: a client that sent one must not read as anonymous unawares.
    """
    if bearer is not None:
        return _resolve_bearer_user(request, db, bearer.credentials)
    try:
        return _authenticate(request, db, session_cookie, None)
    except (NotAuthenticatedError, InvalidSessionError):
        return None


CurrentUser = Annotated[User, Depends(get_current_user)]
OptionalUser = Annotated[User | None, Depends(get_current_user_optional)]


class TokenCannotManageTokensError(CodedError):
    code = "token_cannot_manage_tokens"
    status_code = 403


class TokenNotAllowedError(CodedError):
    code = "token_not_allowed"
    status_code = 403


def enforce_api_token_allowlist(request: Request) -> None:
    """Enforce the API token allowlist on every route.

    Mounted as an app-level dependency without ``Depends(get_db)`` so async
    routes stay off the database and every route (including public reads and
    unauthenticated endpoints) applies the same rule:
    token management routes return 403 ``token_cannot_manage_tokens``, any
    other route outside :data:`API_TOKEN_ALLOWED_ROUTES` returns 403
    ``token_not_allowed``, and allowlisted routes authenticate the token right
    away so a bad token returns 401 ``invalid_token`` even on public reads. A token whose
    account has not accepted the Terms of Service in force reads only ``GET /auth/me``.
    """
    credentials = extract_bearer_token(request.headers.get("Authorization"))
    if credentials is None:
        return

    key = _route_key(request)

    if key in API_TOKEN_MANAGEMENT_ROUTES:
        raise TokenCannotManageTokensError("Manage API tokens from a signed-in session.")
    if key not in API_TOKEN_ALLOWED_ROUTES:
        raise TokenNotAllowedError("This endpoint does not accept API tokens.")

    with SessionLocal() as db:
        user = _token_user(db, credentials)
        setattr(request.state, TOKEN_USER_ID_ATTR, user.id)
        if key != ("GET", "/api/v1/auth/me"):
            _require_terms(user)


def require_admin(current_user: CurrentUser) -> User:
    """403, not 404, for non-admins: the route exists."""
    if not current_user.is_admin:
        raise AdminRequiredError("Admin access required")
    return current_user


AdminUser = Annotated[User, Depends(require_admin)]
Cursor = Annotated[str | None, Query(description="Opaque cursor from a Link: rel=next header")]

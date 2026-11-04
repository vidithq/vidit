import hashlib
import logging
import uuid
from datetime import UTC, datetime
from urllib.parse import urlencode

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Request,
    Response,
    status,
)
from sqlalchemy.orm import Session

from app.config import settings
from app.dependencies import DB, CurrentUser, refuse_token_management
from app.models.audit_log import (
    ACTION_FAILED_LOGIN,
    ACTION_LOGIN,
    ACTION_LOGOUT,
    ACTION_PASSWORD_CHANGED,
    ACTION_PASSWORD_RESET_COMPLETED,
    ACTION_PASSWORD_RESET_REQUESTED,
    ACTION_REGISTER_CONFIRMED,
    ACTION_REGISTER_PENDING,
    ACTION_REGISTER_RESENT,
)
from app.models.user import User
from app.ratelimit import limiter
from app.schemas.auth import (
    ApiTokenCreate,
    ApiTokenCreated,
    ApiTokenList,
    ApiTokenRead,
    LoginRequest,
    RegisterRequest,
    RegisterResponse,
)
from app.schemas.recovery import (
    ChangePasswordRequest,
    ConfirmRegistrationRequest,
    ForgotPasswordRequest,
    ResendConfirmationRequest,
    ResetPasswordRequest,
)
from app.schemas.user import UserRead
from app.services import api_tokens, audit, email, password_reset_tokens, registration
from app.services.audit import rate_limit_key
from app.services.auth import (
    DUMMY_PASSWORD_HASH,
    bump_token_version,
    create_access_token,
    decode_session_token_with_reason,
    hash_password,
    maybe_promote_admin,
    session_subject,
    verify_password,
)
from app.services.auth_cookies import (
    SESSION_COOKIE,
    clear_session_cookies,
    issue_session_cookies,
)
from app.services.email_layout import app_url

logger = logging.getLogger(__name__)


router = APIRouter()


def _session_or_ip_key(request: Request) -> str:
    """Keys on the hashed session (never the raw JWT) so analysts behind one NAT don't collide."""
    cookie = request.cookies.get(SESSION_COOKIE)
    if cookie:
        return f"session:{hashlib.sha256(cookie.encode('utf-8')).hexdigest()[:16]}"
    return rate_limit_key(request)


def _token_link(path: str, token: str) -> str:
    return app_url(f"{path}?{urlencode({'token': token})}")


def _send_registration_confirmation_best_effort(*, to: str, raw_token: str) -> None:
    link = _token_link("/confirm-registration", raw_token)
    email.send_best_effort(
        email.registration_confirmation_email(to=to, link=link), what="registration confirmation"
    )


def _sign_in(db: Session, response: Response, user: User, *, action: str) -> User:
    # Sign-in is activity; the ``_touch_last_seen`` throttle would otherwise leave the row stale.
    user.last_seen_at = datetime.now(UTC)
    audit.log_auth_event(db, action=action, user_id=user.id)
    db.commit()
    issue_session_cookies(response, create_access_token(user))
    return user


def _set_password(db: Session, user: User, password: str, *, action: str) -> None:
    user.password_hash = hash_password(password)
    # Every JWT minted before now 401s at ``get_current_user``, and every API token goes too.
    bump_token_version(user)
    api_tokens.revoke_all(db, user_id=user.id)
    audit.log_auth_event(db, action=action, user_id=user.id)
    db.commit()


# ── Registration: pre-creation flow ──────────────────────────────────────


@router.post(
    "/register",
    response_model=RegisterResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
@limiter.limit("10/hour")
def register(
    request: Request, body: RegisterRequest, background_tasks: BackgroundTasks, db: DB
) -> RegisterResponse:
    """Stage a registration. No ``users`` row is created and no cookie is set."""
    mint = registration.create_pending_registration(
        db,
        email=body.email,
        username=body.username,
        password=body.password,
        invite_code=body.invite_code,
    )

    audit.log_auth_event(db, action=ACTION_REGISTER_PENDING)
    db.commit()

    # Sent off-thread like /forgot-password: an inline Resend round-trip would
    # make this branch slower than the already-registered ones and leak state.
    background_tasks.add_task(
        _send_registration_confirmation_best_effort,
        to=mint.email,
        raw_token=mint.raw_token,
    )
    return RegisterResponse(email=mint.email)


@router.post("/confirm-registration", response_model=UserRead)
@limiter.limit("30/hour")
def confirm_registration(
    request: Request, response: Response, body: ConfirmRegistrationRequest, db: DB
) -> User:
    """Consume the confirmation token, create the user, sign them in."""
    user = registration.confirm_pending_registration(db, body.token)
    return _sign_in(db, response, user, action=ACTION_REGISTER_CONFIRMED)


@router.post("/resend-confirmation", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit("5/hour")
def resend_confirmation(
    request: Request, body: ResendConfirmationRequest, background_tasks: BackgroundTasks, db: DB
) -> None:
    """Re-mint + re-send the confirmation email for an outstanding pending row.

    Always 204, like ``/forgot-password``, so it cannot enumerate pending addresses.
    """
    mint = registration.resend_pending_registration(db, email=body.email)

    # Audit on both branches like ``/forgot-password``. ``user_id`` stays NULL
    # so the row leaks nothing about which addresses have a pending row.
    audit.log_auth_event(db, action=ACTION_REGISTER_RESENT, user_id=None)
    db.commit()
    if mint is None:
        return

    background_tasks.add_task(
        _send_registration_confirmation_best_effort,
        to=mint.email,
        raw_token=mint.raw_token,
    )


# ── Login / logout / me ───────────────────────────────────────────────────


@router.post("/login", response_model=UserRead)
@limiter.limit("5/minute;30/hour")
def login(request: Request, response: Response, body: LoginRequest, db: DB):
    user = db.query(User).filter(User.email == body.email).first()
    # Always run bcrypt (dummy hash for unknown or soft-deleted users) so every
    # failure branch takes the same time; otherwise response time is an oracle
    # for known-but-deleted emails.
    password_hash = (
        user.password_hash if user is not None and user.deleted_at is None else DUMMY_PASSWORD_HASH
    )
    password_ok = verify_password(body.password, password_hash)
    # The dummy hash's plaintext is public, so a match there must not sign in.
    if user is None or not user.is_live or not password_ok:
        # Log the matched user_id when there is one, NULL otherwise, so
        # existence is not leaked. A deactivated account is treated like a
        # soft-deleted one.
        audit.log_auth_event(
            db,
            action=ACTION_FAILED_LOGIN,
            user_id=user.id if user is not None and user.is_live else None,
        )
        db.commit()
        raise HTTPException(status_code=401, detail="Invalid email or password")

    # Re-check ADMIN_EMAILS each login (the env var may be added after registration).
    maybe_promote_admin(user)
    return _sign_in(db, response, user, action=ACTION_LOGIN)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(request: Request, response: Response, db: DB) -> None:
    # Idempotent, with or without a session cookie. Mutating the injected
    # ``response`` is what makes FastAPI send the Set-Cookie clear headers.
    # The cookie is decoded best-effort to attach a user_id to the audit row;
    # a bad cookie still gets a row (user_id NULL).
    cookie = request.cookies.get(SESSION_COOKIE)
    user_id: uuid.UUID | None = None
    if cookie:
        payload, reason = decode_session_token_with_reason(cookie)
        if payload is None:
            # WARN so a forged cookie is greppable (a missing cookie is silent).
            logger.warning("logout: rejected session cookie: %s", reason)
        else:
            user_id = session_subject(payload)

    # Bump `token_version` so every outstanding session 401s at
    # `get_current_user`. Skipped for a bad or unknown cookie so a guessed sub
    # can't bump arbitrary users' counters.
    if user_id is not None:
        user = db.query(User).filter(User.id == user_id).first()
        if user is not None and user.deleted_at is None:
            bump_token_version(user)

    audit.log_auth_event(db, action=ACTION_LOGOUT, user_id=user_id)
    db.commit()
    clear_session_cookies(response)


@router.get("/me", response_model=UserRead)
def me(current_user: CurrentUser):
    return current_user


# ── Personal API tokens ──────────────────────────────────────────────────
# Managed from a session only (``refuse_token_management``), so a leaked token cannot mint
# its own successor or revoke its owner's other tokens.


@router.post(
    "/tokens",
    response_model=ApiTokenCreated,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(refuse_token_management)],
)
@limiter.limit("30/hour", key_func=_session_or_ip_key)
def create_api_token(
    request: Request,
    body: ApiTokenCreate,
    db: DB,
    current_user: CurrentUser,
) -> ApiTokenCreated:
    """Mint a personal API token. The response is the only one that carries ``token``."""
    row, secret = api_tokens.mint(db, user=current_user, name=body.name)
    return ApiTokenCreated(**ApiTokenRead.model_validate(row).model_dump(), token=secret)


@router.get("/tokens", response_model=ApiTokenList, dependencies=[Depends(refuse_token_management)])
@limiter.limit("120/minute")
def list_api_tokens(
    request: Request,
    db: DB,
    current_user: CurrentUser,
) -> ApiTokenList:
    """Your API tokens, newest first, without their secrets."""
    return ApiTokenList(
        items=[
            ApiTokenRead.model_validate(row)
            for row in api_tokens.list_tokens(db, user=current_user)
        ]
    )


@router.delete(
    "/tokens/{token_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(refuse_token_management)],
)
@limiter.limit("60/minute")
def revoke_api_token(
    request: Request,
    token_id: uuid.UUID,
    db: DB,
    current_user: CurrentUser,
) -> None:
    """Revoke one of your API tokens; the next request that sends it gets a 401."""
    api_tokens.revoke(db, user=current_user, token_id=token_id)


# ── Recovery: forgot password / reset password ───────────────────────────


def _process_forgot_password(user_id, email_address: str) -> None:
    """Mint + send the reset email out-of-band.

    Runs as a background task after the 204 ships so the no-user and live-user
    branches return at the same time (the slow work would leak existence via
    response time). Owns its DB session because the request-scoped one is closed.
    """
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        # Re-fetch: the user may have been soft-deleted since the handler returned.
        user = db.query(User).filter(User.id == user_id).first()
        if user is None or user.deleted_at is not None:
            return

        password_reset_tokens.revoke_all_live_for_user(db, user_id=user.id)
        raw_token = password_reset_tokens.mint(
            db,
            user_id=user.id,
            ttl_minutes=settings.password_reset_token_minutes,
        )
        db.commit()

        link = _token_link("/reset-password", raw_token)
        email.send_best_effort(
            email.password_reset_email(to=email_address, link=link),
            what=f"password reset for user_id={user.id}",
        )
    finally:
        db.close()


@router.post("/forgot-password", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit("5/hour")
def forgot_password(
    request: Request, body: ForgotPasswordRequest, background_tasks: BackgroundTasks, db: DB
) -> None:
    """Always 204, and at the same time on every branch.

    Any difference in status, body or response time leaks user existence. The
    lookup and audit commit run synchronously on both branches; token work and
    the Resend round-trip go to a background task.
    """

    user = db.query(User).filter(User.email == body.email).first()
    # Audit on both branches; user_id is NULL on the no-op branch so it leaks nothing.
    audit.log_auth_event(
        db,
        action=ACTION_PASSWORD_RESET_REQUESTED,
        user_id=user.id if (user is not None and user.deleted_at is None) else None,
    )
    db.commit()

    if user is None or user.deleted_at is not None:
        # No-op branch: the live-user branch only schedules a task before returning.
        return

    background_tasks.add_task(_process_forgot_password, user.id, user.email)


@router.post("/reset-password", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit("10/hour")
def reset_password(request: Request, body: ResetPasswordRequest, db: DB) -> None:
    row = password_reset_tokens.consume(db, body.token)
    if row is None:
        # One opaque error for every failure mode, so a probe can't tell
        # whether a leaked token is still live.
        raise HTTPException(status_code=400, detail="Invalid or expired reset token")

    user = db.query(User).filter(User.id == row.user_id).first()
    # Mirror the mint-side guards (live + active): deactivation has no FK
    # cascade, so a token captured before it would otherwise still rotate the
    # password.
    if user is None or not user.is_live:
        # ``consume`` already burned the token; roll back so it isn't persisted
        # without a password change.
        db.rollback()
        raise HTTPException(status_code=400, detail="Invalid or expired reset token")

    # A reset may mean the user never controlled the logged-in devices.
    _set_password(db, user, body.new_password, action=ACTION_PASSWORD_RESET_COMPLETED)


@router.post("/change-password", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit("10/hour", key_func=_session_or_ip_key)
def change_password(
    request: Request,
    response: Response,
    body: ChangePasswordRequest,
    background_tasks: BackgroundTasks,
    db: DB,
    current_user: CurrentUser,
) -> None:
    """Authenticated password change. Requires the current password.

    Cookie-only auth means a stolen session can act as the user, so
    re-asserting the current password keeps a thief from locking the owner out.
    """
    if not verify_password(body.current_password, current_user.password_hash):
        raise HTTPException(status_code=400, detail="Current password is incorrect")

    # Built before the commit: ``expire_on_commit`` would make a later read lazy-reload, and
    # this keeps the task free of ORM state.
    notice = email.password_changed_email(to=current_user.email)
    what = f"password changed notification for user_id={current_user.id}"

    _set_password(db, current_user, body.new_password, action=ACTION_PASSWORD_CHANGED)
    # The bump voided this request's JWT too; the fresh cookie keeps this device logged in.
    db.refresh(current_user)
    issue_session_cookies(response, create_access_token(current_user))

    # The credential is already written, so a provider outage must not fail the rotation.
    background_tasks.add_task(email.send_best_effort, notice, what=what)

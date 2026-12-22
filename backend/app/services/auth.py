"""Authentication and account recovery workflows."""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from urllib.parse import urlencode

from fastapi import BackgroundTasks
from sqlalchemy.orm import Session

from app.config import settings
from app.database import SessionLocal
from app.errors import CodedError, NotAuthenticatedError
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
from app.services import api_tokens, audit, email, password_reset_tokens, registration, terms
from app.services.email_layout import app_url
from app.services.row_locks import lock_row
from app.services.security import (
    DUMMY_PASSWORD_HASH,
    bump_token_version,
    create_access_token,
    decode_session_token_with_reason,
    hash_password,
    maybe_promote_admin,
    session_subject,
    verify_password,
)

logger = logging.getLogger(__name__)


class InvalidCredentialsError(CodedError):
    code = "invalid_credentials"
    status_code = 401


class InvalidResetTokenError(CodedError):
    code = "invalid_reset_token"
    status_code = 400


class IncorrectPasswordError(CodedError):
    code = "incorrect_password"
    status_code = 400


def _token_link(path: str, token: str) -> str:
    return app_url(f"{path}?{urlencode({'token': token})}")


def send_registration_confirmation_best_effort(*, to: str, raw_token: str) -> None:
    link = _token_link("/confirm-registration", raw_token)
    email.send_best_effort(
        email.registration_confirmation_email(to=to, link=link), what="registration confirmation"
    )


def sign_in(db: Session, user: User, *, action: str) -> str:
    """Record login activity and return a fresh session JWT."""
    # Sign-in is activity; the ``_touch_last_seen`` throttle would otherwise leave the row stale.
    user.last_seen_at = datetime.now(UTC)
    audit.log_auth_event(db, action=action, user_id=user.id)
    db.commit()
    return create_access_token(user)


def set_password(db: Session, user: User, password: str, *, action: str) -> None:
    user = lock_row(db, User, User.id == user.id).one()
    # Every JWT minted before now 401s at ``get_current_user``, and every API token goes too.
    bump_token_version(db, user)
    user.password_hash = hash_password(password)
    api_tokens.revoke_all(db, user_id=user.id)
    audit.log_auth_event(db, action=action, user_id=user.id)
    db.commit()


def register(
    db: Session,
    *,
    email_address: str,
    username: str,
    password: str,
    invite_code: str,
    terms_version: str | None,
    background_tasks: BackgroundTasks,
) -> str:
    terms.check_version(terms_version)
    mint = registration.create_pending_registration(
        db,
        email=email_address,
        username=username,
        password=password,
        invite_code=invite_code,
        terms_version=terms_version if settings.terms else None,
    )
    audit.log_auth_event(db, action=ACTION_REGISTER_PENDING)
    db.commit()
    background_tasks.add_task(
        send_registration_confirmation_best_effort,
        to=mint.email,
        raw_token=mint.raw_token,
    )
    return mint.email


def confirm_registration(db: Session, *, token: str) -> tuple[User, str]:
    user = registration.confirm_pending_registration(db, token)
    jwt_token = sign_in(db, user, action=ACTION_REGISTER_CONFIRMED)
    return user, jwt_token


def resend_confirmation(
    db: Session, *, email_address: str, background_tasks: BackgroundTasks
) -> None:
    mint = registration.resend_pending_registration(db, email=email_address)
    audit.log_auth_event(db, action=ACTION_REGISTER_RESENT, user_id=None)
    db.commit()
    if mint is None:
        return
    background_tasks.add_task(
        send_registration_confirmation_best_effort,
        to=mint.email,
        raw_token=mint.raw_token,
    )


def login(db: Session, *, email_address: str, password: str) -> tuple[User, str]:
    user = db.query(User).filter(User.email == email_address).first()
    # Always run bcrypt (dummy hash for unknown or non-live users) so every failure branch
    # takes the same time; otherwise response time is an oracle for known-but-disabled emails.
    password_hash = user.password_hash if user is not None and user.is_live else DUMMY_PASSWORD_HASH
    password_ok = verify_password(password, password_hash)
    if user is None or not user.is_live or not password_ok:
        audit.log_auth_event(
            db,
            action=ACTION_FAILED_LOGIN,
            user_id=user.id if user is not None and user.is_live else None,
        )
        db.commit()
        raise InvalidCredentialsError("Invalid email or password")

    maybe_promote_admin(user)
    jwt_token = sign_in(db, user, action=ACTION_LOGIN)
    return user, jwt_token


def logout(db: Session, *, session_cookie: str | None) -> None:
    user_id: uuid.UUID | None = None
    if session_cookie:
        payload, reason = decode_session_token_with_reason(session_cookie)
        if payload is None:
            logger.warning("logout: rejected session cookie: %s", reason)
        else:
            user_id = session_subject(payload)

    if user_id is not None:
        user = lock_row(db, User, User.id == user_id).first()
        if user is not None and user.deleted_at is None:
            bump_token_version(db, user)

    audit.log_auth_event(db, action=ACTION_LOGOUT, user_id=user_id)
    db.commit()


def process_forgot_password(user_id: uuid.UUID, email_address: str) -> None:
    """Mint and email a reset token out-of-band in its own DB session."""
    db = SessionLocal()
    try:
        user = lock_row(db, User, User.id == user_id).first()
        if user is None or not user.is_live:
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


def forgot_password(db: Session, *, email_address: str, background_tasks: BackgroundTasks) -> None:
    user = db.query(User).filter(User.email == email_address).first()
    audit.log_auth_event(
        db,
        action=ACTION_PASSWORD_RESET_REQUESTED,
        user_id=user.id if (user is not None and user.is_live) else None,
    )
    db.commit()

    if user is None or not user.is_live:
        return

    background_tasks.add_task(process_forgot_password, user.id, user.email)


def reset_password(db: Session, *, raw_token: str, new_password: str) -> None:
    row = password_reset_tokens.consume(db, raw_token)
    if row is None:
        raise InvalidResetTokenError("Invalid or expired reset token")

    user = lock_row(db, User, User.id == row.user_id).first()
    if user is None or not user.is_live:
        # ``consume`` already burned the token; roll back so it isn't persisted without rotating.
        db.rollback()
        raise InvalidResetTokenError("Invalid or expired reset token")

    set_password(db, user, new_password, action=ACTION_PASSWORD_RESET_COMPLETED)


def change_password(
    db: Session,
    *,
    user: User,
    current_password: str,
    new_password: str,
    background_tasks: BackgroundTasks,
) -> str:
    locked = lock_row(db, User, User.id == user.id).first()
    if locked is None or not locked.is_live:
        raise NotAuthenticatedError("Not authenticated")
    if not verify_password(current_password, locked.password_hash):
        raise IncorrectPasswordError("Current password is incorrect")

    notice = email.password_changed_email(to=locked.email)
    what = f"password changed notification for user_id={locked.id}"

    set_password(db, locked, new_password, action=ACTION_PASSWORD_CHANGED)
    db.refresh(locked)
    jwt_token = create_access_token(locked)

    background_tasks.add_task(email.send_best_effort, notice, what=what)
    return jwt_token

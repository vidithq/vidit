import uuid

from fastapi import APIRouter, BackgroundTasks, Request, Response, status

from app.dependencies import DB, CurrentUser
from app.models.user import User
from app.ratelimit import limiter, session_or_ip_key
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
from app.services import api_tokens
from app.services import auth as auth_service
from app.services.auth_cookies import (
    SESSION_COOKIE,
    clear_session_cookies,
    issue_session_cookies,
)

router = APIRouter()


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
    email_address = auth_service.register(
        db,
        email_address=body.email,
        username=body.username,
        password=body.password,
        invite_code=body.invite_code,
        terms_version=body.terms_version,
        background_tasks=background_tasks,
    )
    return RegisterResponse(email=email_address)


@router.post("/confirm-registration", response_model=UserRead)
@limiter.limit("30/hour")
def confirm_registration(
    request: Request, response: Response, body: ConfirmRegistrationRequest, db: DB
) -> User:
    """Consume the confirmation token, create the user, sign them in."""
    user, jwt_token = auth_service.confirm_registration(db, token=body.token)
    issue_session_cookies(response, jwt_token)
    return user


@router.post("/resend-confirmation", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit("5/hour")
def resend_confirmation(
    request: Request, body: ResendConfirmationRequest, background_tasks: BackgroundTasks, db: DB
) -> None:
    """Re-mint + re-send the confirmation email for an outstanding pending row."""
    auth_service.resend_confirmation(
        db, email_address=body.email, background_tasks=background_tasks
    )


# ── Login / logout / me ───────────────────────────────────────────────────


@router.post("/login", response_model=UserRead)
@limiter.limit("5/minute;30/hour")
def login(request: Request, response: Response, body: LoginRequest, db: DB) -> User:
    user, jwt_token = auth_service.login(db, email_address=body.email, password=body.password)
    issue_session_cookies(response, jwt_token)
    return user


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(request: Request, response: Response, db: DB) -> None:
    auth_service.logout(db, session_cookie=request.cookies.get(SESSION_COOKIE))
    clear_session_cookies(response)


@router.get("/me", response_model=UserRead)
def me(current_user: CurrentUser) -> User:
    return current_user


# ── Personal API tokens ──────────────────────────────────────────────────


@router.post(
    "/tokens",
    response_model=ApiTokenCreated,
    status_code=status.HTTP_201_CREATED,
)
@limiter.limit("30/hour", key_func=session_or_ip_key)
def create_api_token(
    request: Request,
    body: ApiTokenCreate,
    db: DB,
    current_user: CurrentUser,
) -> ApiTokenCreated:
    """Mint a personal API token. The response is the only one that carries ``token``."""
    row, secret = api_tokens.mint(db, user=current_user, name=body.name)
    return ApiTokenCreated(**ApiTokenRead.model_validate(row).model_dump(), token=secret)


@router.get("/tokens", response_model=ApiTokenList)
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


@router.post("/forgot-password", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit("5/hour")
def forgot_password(
    request: Request, body: ForgotPasswordRequest, background_tasks: BackgroundTasks, db: DB
) -> None:
    """Always 204, and at the same time on every branch."""
    auth_service.forgot_password(db, email_address=body.email, background_tasks=background_tasks)


@router.post("/reset-password", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit("10/hour")
def reset_password(request: Request, body: ResetPasswordRequest, db: DB) -> None:
    auth_service.reset_password(db, raw_token=body.token, new_password=body.new_password)


@router.post("/change-password", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit("10/hour", key_func=session_or_ip_key)
def change_password(
    request: Request,
    response: Response,
    body: ChangePasswordRequest,
    background_tasks: BackgroundTasks,
    db: DB,
    current_user: CurrentUser,
) -> None:
    """Authenticated password change. Requires the current password."""
    jwt_token = auth_service.change_password(
        db,
        user=current_user,
        current_password=body.current_password,
        new_password=body.new_password,
        background_tasks=background_tasks,
    )
    issue_session_cookies(response, jwt_token)

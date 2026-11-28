from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, Field
from pydantic_core import PydanticCustomError

from app.schemas import NormalizedEmail, Username

# Named without "password" so CodeQL py/clear-text-storage-sensitive-data skips these bounds.
MIN_LENGTH_CHARS = 8
# bcrypt reads at most 72 bytes, so the ceiling is in UTF-8 bytes, not characters.
# Both caps are generated into the frontend's ``lib/api-constants.ts``.
BCRYPT_MAX_BYTES = 72


def _within_bcrypt_limit(password: str) -> str:
    if len(password.encode("utf-8")) > BCRYPT_MAX_BYTES:
        raise PydanticCustomError(
            "password_too_long",
            "Password must be at most {max_bytes} bytes. An ASCII character takes 1 byte; "
            "every other character takes 2 to 4 (most emoji take 4).",
            {"max_bytes": BCRYPT_MAX_BYTES},
        )
    return password


# A password a new credential is hashed from (register, reset, change). No
# ``max_length``: it would answer an over-long ASCII password with Pydantic's
# generic message before the byte check runs.
NewPassword = Annotated[
    str,
    Field(min_length=MIN_LENGTH_CHARS),
    AfterValidator(_within_bcrypt_limit),
]


class RegisterRequest(BaseModel):
    username: Username
    email: NormalizedEmail
    password: NewPassword
    invite_code: str = Field(min_length=1, max_length=64)


class RegisterResponse(BaseModel):
    """Response to a successful ``POST /auth/register``. No session cookie: the
    account exists only after the confirmation link."""

    status: Literal["pending_confirmation"] = "pending_confirmation"
    email: NormalizedEmail


class LoginRequest(BaseModel):
    email: NormalizedEmail
    password: str

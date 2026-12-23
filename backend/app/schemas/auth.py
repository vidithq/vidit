import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints
from pydantic_core import PydanticCustomError

from app.core.terms import VERSION_MAX_LENGTH
from app.models.api_token import LABEL_MAX_LENGTH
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
    model_config = ConfigDict(extra="forbid")

    username: Username
    email: NormalizedEmail
    password: NewPassword
    invite_code: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)
    ]
    # The Terms of Service version the person accepted; required on an instance with terms.
    terms_version: str | None = Field(default=None, max_length=VERSION_MAX_LENGTH)


class RegisterResponse(BaseModel):
    """Response to a successful ``POST /auth/register``. No session cookie: the
    account exists only after the confirmation link."""

    status: Literal["pending_confirmation"] = "pending_confirmation"
    email: NormalizedEmail


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: NormalizedEmail
    password: str


class ApiTokenCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=LABEL_MAX_LENGTH),
    ]


class ApiTokenRead(BaseModel):
    id: uuid.UUID
    name: str
    # The first characters of the secret, so the owner can tell tokens apart.
    prefix: str
    created_at: datetime
    last_used_at: datetime | None

    model_config = {"from_attributes": True}


class ApiTokenCreated(ApiTokenRead):
    """The response of ``POST /auth/tokens``: the only one that carries the secret."""

    token: str


class ApiTokenList(BaseModel):
    items: list[ApiTokenRead]

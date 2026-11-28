"""Shared OSA 0.3.0 Pydantic types and validators."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, StringConstraints, field_validator

from app.models.case import (
    CASE_LICENSE_MAX_LENGTH,
    CASE_ORIGIN_TOOL_MAX_LENGTH,
    CASE_TOPIC_MAX_LENGTH,
)
from app.models.source import SOURCE_URL_MAX_LENGTH
from app.services.sanitize import safe_link_href

OSA_TOOL_PATTERN = r"^[a-z][a-z0-9_]{0,63}$"
OSA_TOPIC_PATTERN = r"^Q[1-9][0-9]*$"
OSA_LICENSE_PATTERN = re.compile(r"^([A-Za-z0-9.+-]+|https?://[^\s/?#]+[^\s]*)$")
OSA_WITHDRAWN_REASON_MAX_LENGTH = 2000


def as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def blank_is_none(value: str | None) -> str | None:
    return (value or "").strip() or None


def http_url_or_none(value: str | None) -> str | None:
    cleaned = blank_is_none(value)
    if cleaned is None:
        return None
    if safe_link_href(cleaned) is None:
        raise ValueError("URL must be an http(s) link")
    return cleaned


def osa_license_or_none(value: str | None) -> str | None:
    cleaned = blank_is_none(value)
    if cleaned is None:
        return None
    if len(cleaned) > CASE_LICENSE_MAX_LENGTH:
        raise ValueError(f"license must be at most {CASE_LICENSE_MAX_LENGTH} characters")
    if not OSA_LICENSE_PATTERN.fullmatch(cleaned):
        raise ValueError("license must be an SPDX identifier or an http(s) URL")
    if cleaned.startswith(("http://", "https://")) and safe_link_href(cleaned) is None:
        raise ValueError("license URL must be a valid http(s) link")
    return cleaned


# An instant without an offset reads as UTC, as the forms send it.
UtcDatetime = Annotated[datetime, AfterValidator(as_utc)]
OsaUrl = Annotated[str, StringConstraints(max_length=SOURCE_URL_MAX_LENGTH)]
OsaTopic = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=2,
        max_length=CASE_TOPIC_MAX_LENGTH,
        pattern=OSA_TOPIC_PATTERN,
    ),
]
OsaLicense = Annotated[str | None, AfterValidator(osa_license_or_none)]


class OsaOrigin(BaseModel):
    """Where a record was created (OSA origin)."""

    model_config = ConfigDict(extra="forbid")

    tool: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True,
            max_length=CASE_ORIGIN_TOOL_MAX_LENGTH,
            pattern=OSA_TOOL_PATTERN,
        ),
    ]
    url: OsaUrl | None = None

    _clean_url = field_validator("url")(http_url_or_none)


class OsaWithdrawn(BaseModel):
    """When and why the authors withdrew a record (OSA withdrawn)."""

    model_config = ConfigDict(extra="forbid")

    at: UtcDatetime
    reason: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True,
            min_length=1,
            max_length=OSA_WITHDRAWN_REASON_MAX_LENGTH,
        ),
    ]

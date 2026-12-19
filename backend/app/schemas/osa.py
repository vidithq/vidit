"""Shared OSA 0.5.0 Pydantic types, schema patterns, vocab constants, and time helpers."""

from __future__ import annotations

import json
import re
import uuid
from datetime import UTC, date, datetime, time
from importlib.resources import files
from typing import Annotated, Any, get_args

import osa
from pydantic import AfterValidator, BaseModel, Field, StringConstraints

from app.models.source import SOURCE_URL_MAX_LENGTH, ArchiveProvider, SourceRole


def _load_osa_schema(name: str) -> dict[str, Any]:
    return json.loads((files("osa") / "schemas" / name).read_text(encoding="utf-8"))


_COMMON_DEFS: dict[str, Any] = _load_osa_schema("common.schema.json")["$defs"]
_EVENT_DEFS: dict[str, Any] = _load_osa_schema("event.schema.json")["$defs"]
_MEDIA_PROPS: dict[str, Any] = _load_osa_schema("media.schema.json")["properties"]
_EXT_KEY_PATTERN_STR: str = next(
    iter(_load_osa_schema("document.schema.json")["patternProperties"])
)

OSA_TOOL_PATTERN: str = _COMMON_DEFS["tool"]["pattern"]
OSA_TOPIC_PATTERN: str = _COMMON_DEFS["topics"]["items"]["pattern"]
OSA_LICENSE_PATTERN = re.compile(_COMMON_DEFS["license"]["pattern"])
OSA_URL_PATTERN = re.compile(_COMMON_DEFS["url"]["pattern"])
OSA_SHA256_PATTERN = re.compile(_COMMON_DEFS["sha256"]["pattern"])
OSA_TOOL_RE = re.compile(OSA_TOOL_PATTERN)
OSA_TOPIC_RE = re.compile(OSA_TOPIC_PATTERN)
OSA_MIME_PATTERN = re.compile(_MEDIA_PROPS["mime"]["pattern"])
OSA_EXT_KEY_PATTERN = re.compile(_EXT_KEY_PATTERN_STR)

SOURCE_ROLES: tuple[SourceRole, ...] = get_args(SourceRole)
ARCHIVE_PROVIDERS: tuple[ArchiveProvider, ...] = get_args(ArchiveProvider)
OSA_CONFIDENCES: tuple[str, ...] = tuple(_COMMON_DEFS["confidence"]["enum"])
TIME_ROLES: tuple[str, ...] = tuple(_EVENT_DEFS["time"]["properties"]["role"]["enum"])
PROOF_POINT_ROLES: tuple[str, ...] = tuple(_EVENT_DEFS["point"]["properties"]["role"]["enum"])


def as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


# An instant without an offset reads as UTC, as the forms send it.
UtcDatetime = Annotated[datetime, AfterValidator(as_utc)]
OsaUrl = Annotated[str, StringConstraints(max_length=SOURCE_URL_MAX_LENGTH)]


def time_value_from_occurred(occurred_date: date | None, occurred_time: time | None) -> str | None:
    """Format an event's date and optional UTC time as an OSA 0.5.0 time value."""
    if occurred_date is None:
        return None
    if occurred_time is None:
        return occurred_date.isoformat()
    return f"{occurred_date.isoformat()}T{occurred_time.strftime('%H:%M:%S')}Z"


def extract_occurred_date_time(value: str) -> tuple[date | None, time | None]:
    """Extract a full calendar date and optional naive UTC time from an OSA time value."""
    if not osa.is_time_value(value):
        return None, None
    bound = next((part for part in value.split("/") if part != ".."), None)
    if bound is None:
        return None, None
    if "T" in bound:
        instant = datetime.fromisoformat(bound).astimezone(UTC)
        return instant.date(), instant.time().replace(tzinfo=None, microsecond=0)
    raw = bound.rstrip("~?%")
    if len(raw) == 10:
        return date.fromisoformat(raw), None
    return None, None


def instant_from_time_value(value: str) -> datetime | None:
    """The UTC instant an OSA time value states, or ``None`` for a date or an interval."""
    if "T" not in value or "/" in value or not osa.is_time_value(value):
        return None
    return datetime.fromisoformat(value).astimezone(UTC)


class OsaImportCounts(BaseModel):
    """Per-entity counters returned by ``POST /osa/import``."""

    created: int = 0
    updated: int = 0
    skipped: int = 0


class OsaSourceImportCounts(BaseModel):
    """Source counters returned by ``POST /osa/import``."""

    created: int = 0
    reused: int = 0


class OsaImportResult(BaseModel):
    """Summary of one ``POST /osa/import`` run."""

    events: OsaImportCounts = Field(default_factory=OsaImportCounts)
    cases: OsaImportCounts = Field(default_factory=OsaImportCounts)
    sources: OsaSourceImportCounts = Field(default_factory=OsaSourceImportCounts)
    warnings: list[str] = Field(default_factory=list)
    created_event_ids: list[uuid.UUID] = Field(default_factory=list)
    draft_event_ids: list[uuid.UUID] = Field(default_factory=list)
    created_case_ids: list[uuid.UUID] = Field(default_factory=list)
    created_source_ids: list[uuid.UUID] = Field(default_factory=list)

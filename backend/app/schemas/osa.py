"""Shared OSA 0.3.0 Pydantic types, validators, and time-grammar helpers."""

from __future__ import annotations

import math
import re
import uuid
from datetime import UTC, date, datetime, time
from typing import Annotated, Any, Literal, get_args

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.models.case import (
    CASE_LICENSE_MAX_LENGTH,
    CASE_ORIGIN_TOOL_MAX_LENGTH,
    CASE_TOPIC_MAX_LENGTH,
)
from app.models.event import (
    LAT_MAX,
    LAT_MIN,
    LNG_MAX,
    LNG_MIN,
    OsaConfidence,
    ProofPointRole,
    TimeRole,
)
from app.models.source import (
    CAPTURE_DEVICES,
    SOURCE_URL_MAX_LENGTH,
    ArchiveProvider,
    SourceRole,
)
from app.services.sanitize import safe_link_href

OSA_TOOL_PATTERN = r"^[a-z][a-z0-9_]{0,63}$"
OSA_TOPIC_PATTERN = r"^Q[1-9][0-9]*$"
OSA_LICENSE_PATTERN = re.compile(r"^([A-Za-z0-9.+-]+|https?://[^\s/?#]+[^\s]*)$")
OSA_WITHDRAWN_REASON_MAX_LENGTH = 2000

OSA_CONFIDENCES: tuple[OsaConfidence, ...] = get_args(OsaConfidence)
LOCATION_CONFIDENCES: tuple[OsaConfidence, ...] = OSA_CONFIDENCES
TIME_ROLES: tuple[TimeRole, ...] = get_args(TimeRole)
PROOF_POINT_ROLES: tuple[ProofPointRole, ...] = get_args(ProofPointRole)
SOURCE_ROLES: tuple[SourceRole, ...] = get_args(SourceRole)
ARCHIVE_PROVIDERS: tuple[ArchiveProvider, ...] = get_args(ArchiveProvider)
OSA_CAPTURE_DEVICES = CAPTURE_DEVICES
EVENT_TIME_VALUE_MAX_LENGTH = 128
PROOF_POINT_LABEL_MAX_LENGTH = 500
MAX_FOOTPRINT_VERTICES = 10_000

_OSA_DATE_RE = re.compile(r"([0-9]{4}(-[0-9]{2}(-[0-9]{2})?)?)[~?%]?")
_OSA_INSTANT_RE = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T([01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]"
    r"(\.[0-9]+)?(Z|[+-]([01][0-9]|2[0-3]):[0-5][0-9])"
)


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


def _osa_bound_kind(bound: str) -> Literal["date", "instant"] | None:
    """Return 'date', 'instant', or None for one OSA time bound."""
    try:
        if match := _OSA_DATE_RE.fullmatch(bound):
            date.fromisoformat((match[1] + "-01-01")[:10])
            return "date"
        if _OSA_INSTANT_RE.fullmatch(bound):
            datetime.fromisoformat(bound)
            return "instant"
    except ValueError:
        return None
    return None


def is_osa_time_value(value: str) -> bool:
    """Return whether ``value`` matches the OSA 0.3.0 time-statement grammar."""
    bounds = value.split("/")
    if len(bounds) == 1:
        return _osa_bound_kind(value) is not None
    if len(bounds) != 2:
        return False
    kinds = {_osa_bound_kind(bound) for bound in bounds if bound != ".."}
    return len(kinds) == 1 and None not in kinds


def time_value_from_occurred(occurred_date: date | None, occurred_time: time | None) -> str | None:
    """Format an event's date and optional UTC time as an OSA 0.3.0 time value."""
    if occurred_date is None:
        return None
    if occurred_time is None:
        return occurred_date.isoformat()
    return f"{occurred_date.isoformat()}T{occurred_time.strftime('%H:%M:%S')}Z"


def extract_occurred_date_time(value: str) -> tuple[date | None, time | None]:
    """Extract a full calendar date and optional naive UTC time from an OSA time value."""
    bounds = [bound for bound in value.split("/") if bound != ".."]
    if not bounds:
        return None, None
    bound = bounds[0]
    if _OSA_INSTANT_RE.fullmatch(bound):
        instant = datetime.fromisoformat(bound).astimezone(UTC)
        return instant.date(), instant.time().replace(tzinfo=None, microsecond=0)
    if match := _OSA_DATE_RE.fullmatch(bound):
        raw = match[1]
        if len(raw) == 10:
            return date.fromisoformat(raw), None
    return None, None


def _validate_position(lng: float, lat: float) -> None:
    if not (math.isfinite(lng) and math.isfinite(lat)):
        raise ValueError("coordinates must be finite numbers")
    if not LNG_MIN <= lng <= LNG_MAX:
        raise ValueError(f"longitude must be between {LNG_MIN:g} and {LNG_MAX:g}")
    if not LAT_MIN <= lat <= LAT_MAX:
        raise ValueError(f"latitude must be between {LAT_MIN:g} and {LAT_MAX:g}")


def _validate_rings(rings: list[list[tuple[float, float]]]) -> int:
    total_vertices = 0
    for ring in rings:
        if len(ring) < 4:
            raise ValueError("a ring needs at least 4 positions")
        if ring[0] != ring[-1]:
            raise ValueError("a ring must end on its first position")
        for lng, lat in ring:
            _validate_position(lng, lat)
        total_vertices += len(ring)
    return total_vertices


class FootprintPolygon(BaseModel):
    """A GeoJSON Polygon (RFC 7946) in WGS84 ``[lng, lat]`` positions."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["Polygon"]
    coordinates: list[list[tuple[float, float]]] = Field(min_length=1)

    @field_validator("coordinates")
    @classmethod
    def _check_rings(
        cls, rings: list[list[tuple[float, float]]]
    ) -> list[list[tuple[float, float]]]:
        if _validate_rings(rings) > MAX_FOOTPRINT_VERTICES:
            raise ValueError(f"a footprint holds at most {MAX_FOOTPRINT_VERTICES} vertices")
        return rings


class FootprintMultiPolygon(BaseModel):
    """A GeoJSON MultiPolygon (RFC 7946) in WGS84 ``[lng, lat]`` positions."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["MultiPolygon"]
    coordinates: list[list[list[tuple[float, float]]]] = Field(min_length=1)

    @field_validator("coordinates")
    @classmethod
    def _check_polygons(
        cls, polygons: list[list[list[tuple[float, float]]]]
    ) -> list[list[list[tuple[float, float]]]]:
        total_vertices = 0
        for polygon in polygons:
            if not polygon:
                raise ValueError("each polygon needs at least one ring")
            total_vertices += _validate_rings(polygon)
            if total_vertices > MAX_FOOTPRINT_VERTICES:
                raise ValueError(f"a footprint holds at most {MAX_FOOTPRINT_VERTICES} vertices")
        return polygons


LocationFootprint = Annotated[FootprintPolygon | FootprintMultiPolygon, Field(discriminator="type")]


class EventTimeCreate(BaseModel):
    """One dated statement about an event (OSA time)."""

    model_config = ConfigDict(extra="forbid")

    value: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=EVENT_TIME_VALUE_MAX_LENGTH
        ),
    ]
    role: TimeRole = "occurred"
    source_id: uuid.UUID | None = None
    source_index: int | None = Field(default=None, ge=0)
    confidence: OsaConfidence | None = None

    @field_validator("value")
    @classmethod
    def _valid_time_value(cls, value: str) -> str:
        if not is_osa_time_value(value):
            raise ValueError(
                "time value must be an OSA date, RFC 3339 instant with offset, "
                "or interval of two dates or two instants"
            )
        return value

    @model_validator(mode="after")
    def _source_consistency(self) -> EventTimeCreate:
        if self.source_id is not None and self.source_index is not None:
            raise ValueError("send source_id or source_index, not both")
        if self.role == "observed" and self.source_id is None and self.source_index is None:
            raise ValueError("an observed time statement requires source_id or source_index")
        return self


class EventTimeRead(BaseModel):
    """One dated statement stored on an event."""

    id: uuid.UUID
    value: str
    role: TimeRole
    source_id: uuid.UUID | None
    confidence: OsaConfidence | None

    model_config = ConfigDict(from_attributes=True)


class EventProofPointCreate(BaseModel):
    """One place shown in an event's proof besides the concluded location (OSA proof.points)."""

    model_config = ConfigDict(extra="forbid")

    lat: float = Field(allow_inf_nan=False)
    lng: float = Field(allow_inf_nan=False)
    role: ProofPointRole
    label: Annotated[
        str | None,
        StringConstraints(strip_whitespace=True, max_length=PROOF_POINT_LABEL_MAX_LENGTH),
        AfterValidator(blank_is_none),
    ] = None
    source_id: uuid.UUID | None = None
    source_index: int | None = Field(default=None, ge=0)
    confidence: OsaConfidence | None = None

    @model_validator(mode="after")
    def _check_point_and_source(self) -> EventProofPointCreate:
        _validate_position(self.lng, self.lat)
        if self.source_id is not None and self.source_index is not None:
            raise ValueError("send source_id or source_index, not both")
        if self.role == "camera" and self.source_id is None and self.source_index is None:
            raise ValueError("a camera proof point requires source_id or source_index")
        return self


class EventProofPointRead(BaseModel):
    """One proof point stored on an event."""

    id: uuid.UUID
    lat: float
    lng: float
    role: ProofPointRole
    label: str | None
    source_id: uuid.UUID | None
    confidence: OsaConfidence | None


def coords_as_lists(obj: Any) -> Any:
    """Recursively convert nested coordinate tuples into plain lists for JSON comparison."""
    if isinstance(obj, tuple):
        return [coords_as_lists(item) for item in obj]
    if isinstance(obj, list):
        return [coords_as_lists(item) for item in obj]
    return obj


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

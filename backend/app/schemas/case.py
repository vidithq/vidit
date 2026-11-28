import uuid
from datetime import date, datetime
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.event import TITLE_MAX_LENGTH
from app.models.media import MediaKind, MediaRole
from app.schemas.conflict import ConflictRead
from app.schemas.osa import OsaLicense, OsaOrigin, OsaTopic, OsaWithdrawn
from app.schemas.source import LIST_PARSE_CEILING, SourceCreate, SourceRead
from app.schemas.tag import TagRead
from app.schemas.user import AuthorRef
from app.services.event_filters import EventFilters

# Measured on the plain-text projection (``services/sanitize.html_text``), not the markup.
# Generated into the frontend's ``lib/api-constants.ts``.
DESCRIPTION_MAX_LENGTH = 500

# Events one create or one bulk add may shelve: a ceiling on the body so a
# runaway request can't open one transaction over the whole catalogue.
# Generated into the frontend's ``lib/api-constants.ts``.
MAX_CREATE_EVENTS = 500


class CaseWrite(BaseModel):
    """The fields a case carries, as a create or an update sends them. What
    ``description`` may carry is judged in ``services/cases``, beside the write."""

    title: str = Field(min_length=1, max_length=TITLE_MAX_LENGTH)
    description: str
    topics: list[OsaTopic] = Field(default_factory=list, max_length=LIST_PARSE_CEILING)
    tag_ids: list[uuid.UUID] = Field(default_factory=list, max_length=LIST_PARSE_CEILING)
    conflict_ids: list[uuid.UUID] = Field(default_factory=list, max_length=LIST_PARSE_CEILING)
    source_ids: list[uuid.UUID] = Field(default_factory=list, max_length=LIST_PARSE_CEILING)
    license: OsaLicense = None
    origin: OsaOrigin | None = None
    withdrawn: OsaWithdrawn | None = None
    osa_id: uuid.UUID | None = None

    @field_validator("title")
    @classmethod
    def _required_text(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("must not be empty")
        return cleaned

    @field_validator("topics")
    @classmethod
    def _distinct_topics(cls, values: list[str]) -> list[str]:
        if len(set(values)) != len(values):
            raise ValueError("topics must not contain duplicates")
        return values

    @field_validator("tag_ids", "conflict_ids", "source_ids")
    @classmethod
    def _unique_uuids(cls, values: list[uuid.UUID]) -> list[uuid.UUID]:
        return list(dict.fromkeys(values))


class CaseCreate(CaseWrite):
    """Body of ``POST /cases``: title, description, optional OSA metadata, and opening events."""

    event_ids: list[uuid.UUID] = Field(default_factory=list, max_length=MAX_CREATE_EVENTS)

    @field_validator("event_ids")
    @classmethod
    def _unique(cls, v: list[uuid.UUID]) -> list[uuid.UUID]:
        return list(dict.fromkeys(v))


class CaseUpdate(CaseWrite):
    """Body of ``PATCH /cases/{id}``: title and description together, plus optional OSA fields.
    Omitted optional fields keep their stored values."""


class CaseSourceAdd(BaseModel):
    """Body of ``POST /cases/{id}/sources``: attach an existing source by ``source_id``
    or create a new collected source via ``source``."""

    model_config = ConfigDict(extra="forbid")

    source_id: uuid.UUID | None = None
    source: SourceCreate | None = None
    position: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _exactly_one(self) -> Self:
        if (self.source_id is None) == (self.source is None):
            raise ValueError("send exactly one of source_id or source")
        if self.source is not None and self.source.id is not None:
            raise ValueError("new case source must not carry an id; use source_id to attach")
        return self


class CaseCoverTile(BaseModel):
    """One tile of a case's mosaic. ``role`` says whether the picture has display
    derivatives: a ``proof`` image has no ``_hero`` or ``_thumb`` sibling."""

    url: str
    kind: MediaKind
    role: MediaRole


class CaseRead(BaseModel):
    """One case as every list and card surface renders it. The counts, dates, cover and derived
    tags are computed at read time over the events the case may show."""

    id: uuid.UUID
    osa_id: uuid.UUID | None = None
    owner: AuthorRef
    title: str
    description: str
    description_text: str
    cover: list[CaseCoverTile]
    topics: list[str] = Field(default_factory=list)
    tags: list[TagRead]
    conflicts: list[ConflictRead] = Field(default_factory=list)
    license: str | None = None
    origin: OsaOrigin | None = None
    withdrawn: OsaWithdrawn | None = None
    event_count: int
    source_count: int = 0
    first_date: date | None
    last_date: date | None
    created_at: datetime
    updated_at: datetime | None = None
    # Set only on a withheld case, which only an admin reads.
    hidden_at: datetime | None


class CaseDetail(CaseRead):
    """Full case read including collected sources in position order."""

    sources: list[SourceRead] = Field(default_factory=list)


class CaseMembershipRead(BaseModel):
    """One of the caller's cases, and whether one event is already in it."""

    id: uuid.UUID
    title: str
    cover: list[CaseCoverTile]
    event_count: int
    in_case: bool


class SearchMatch(BaseModel):
    """What one search names: ``q`` and the event filters of ``GET /search``, as a JSON body,
    under the query parameters' names."""

    q: str = ""
    filters: EventFilters = Field(default_factory=EventFilters)


class CollectableCount(BaseModel):
    """How many of the caller's events a :class:`SearchMatch` lists in the search
    Geolocations group that a case can hold."""

    total: int


class CaseBulkAdd(BaseModel):
    """Body of ``POST /cases/{id}/events``: exactly one of ``event_ids`` or ``match``.

    The service, not the schema, caps the events and the exclusions, so every mode answers
    with the same ``too_many_events`` code.
    """

    event_ids: list[uuid.UUID] | None = None
    match: SearchMatch | None = None
    exclude_event_ids: list[uuid.UUID] = Field(default_factory=list)

    @field_validator("event_ids", "exclude_event_ids")
    @classmethod
    def _unique(cls, v: list[uuid.UUID] | None) -> list[uuid.UUID] | None:
        return None if v is None else list(dict.fromkeys(v))

    @model_validator(mode="after")
    def _exactly_one(self) -> Self:
        if (self.event_ids is None) == (self.match is None):
            raise ValueError("send exactly one of event_ids or match")
        if self.exclude_event_ids and self.match is None:
            raise ValueError("exclude_event_ids narrows a match only")
        return self


class CaseBulkAddSkipped(BaseModel):
    """Events a bulk add left out, by reason. Neither is an error."""

    already_in_case: int
    not_collectable: int


class CaseBulkAddResult(BaseModel):
    """What one bulk add wrote: ``added`` new memberships and the events it skipped."""

    added: int
    skipped: CaseBulkAddSkipped

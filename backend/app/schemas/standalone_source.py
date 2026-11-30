import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.models.source import SOURCE_TITLE_MAX_LENGTH, CaptureDevice
from app.schemas.case import CaseRead
from app.schemas.event import EventList
from app.schemas.media import MediaRead
from app.schemas.osa import UtcDatetime
from app.schemas.source import (
    LIST_PARSE_CEILING,
    CoordsCreate,
    SourceLinkCreate,
    SourceLinkRead,
    SourceRead,
    SourceUrl,
)
from app.schemas.user import AuthorRef


class StandaloneSourceCreate(BaseModel):
    """Body for ``POST /sources``: publish a standalone source with at least one link or upload."""

    model_config = ConfigDict(extra="forbid")

    title: Annotated[
        str, StringConstraints(strip_whitespace=True, max_length=SOURCE_TITLE_MAX_LENGTH)
    ] = ""
    capture_device: CaptureDevice | None = None
    captured_at: UtcDatetime | None = None
    capture_position: CoordsCreate | None = None
    is_graphic: bool = False
    links: list[SourceLinkCreate] = Field(default_factory=list, max_length=LIST_PARSE_CEILING)
    tag_ids: list[uuid.UUID] = Field(default_factory=list, max_length=LIST_PARSE_CEILING)
    upload_id: uuid.UUID | None = None


class StandaloneSourceUpdate(BaseModel):
    """Body for ``PATCH /sources/{source_id}``: update a source you own."""

    model_config = ConfigDict(extra="forbid")

    title: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=SOURCE_TITLE_MAX_LENGTH)]
        | None
    ) = None
    capture_device: CaptureDevice | None = None
    captured_at: UtcDatetime | None = None
    capture_position: CoordsCreate | None = None
    # Ratchets on a stored source: a posted false keeps a flagged source flagged.
    is_graphic: bool | None = None
    links: list[SourceLinkCreate] | None = Field(default=None, max_length=LIST_PARSE_CEILING)
    tag_ids: list[uuid.UUID] | None = Field(default=None, max_length=LIST_PARSE_CEILING)
    upload_id: uuid.UUID | None = None
    remove_media: bool = False

    @model_validator(mode="after")
    def _media_mutation_exclusive(self) -> "StandaloneSourceUpdate":
        if self.upload_id is not None and self.remove_media:
            raise ValueError("Send upload_id or remove_media, not both")
        return self


class MatchingSourceCopyRead(BaseModel):
    """Another visible source that shares the same media hash or normalized URL."""

    id: uuid.UUID
    title: str
    owner: AuthorRef
    host: str | None
    links: list[SourceLinkRead]
    capture_device: CaptureDevice | None = None
    is_graphic: bool = False
    media: MediaRead | None = None
    created_at: datetime
    match_reason: str
    event_citation_count: int
    case_citation_count: int


class StandaloneSourceListItem(SourceRead):
    """One non-site source in a catalogue, profile, or search listing."""

    owner: AuthorRef
    is_standalone: bool
    copied_from_source_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
    event_citation_count: int
    case_citation_count: int
    hidden_at: datetime | None = None


class StandaloneSourceListResponse(BaseModel):
    """One page of ``GET /sources`` with the total matching count."""

    items: list[StandaloneSourceListItem]
    total: int


class StandaloneSourceDetail(StandaloneSourceListItem):
    """Full source page payload for ``GET /sources/{source_id}``."""

    can_edit: bool
    can_delete: bool
    cited_events: list[EventList]
    cited_cases: list[CaseRead]
    matching_copies: list[MatchingSourceCopyRead]


class SourceProbeRequest(BaseModel):
    """Body for ``POST /sources/probe``: non-blocking check for existing matching sources."""

    model_config = ConfigDict(extra="forbid")

    urls: list[SourceUrl] = Field(default_factory=list, max_length=LIST_PARSE_CEILING)
    upload_id: uuid.UUID | None = None
    sha256: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=64, max_length=64)]
        | None
    ) = None
    exclude_source_id: uuid.UUID | None = None


class SourceProbeRead(BaseModel):
    """Matches returned by ``POST /sources/probe``."""

    matches: list[MatchingSourceCopyRead]

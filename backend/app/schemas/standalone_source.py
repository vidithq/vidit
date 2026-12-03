import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.models.source import SOURCE_TITLE_MAX_LENGTH, CaptureDevice
from app.schemas import blank_is_none
from app.schemas.case import CaseRead
from app.schemas.event import VERSION_NOTE_MAX_LENGTH, EventList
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
    # Published events of yours that cite an earlier version of this source once the write is
    # applied: each gets the current version and files an event version with ``version_note``,
    # which is then required. ``version_note`` is also the note of the source version the write
    # creates, and is stored only when it creates one.
    publish_event_ids: list[uuid.UUID] = Field(default_factory=list, max_length=LIST_PARSE_CEILING)
    version_note: str | None = Field(None, max_length=VERSION_NOTE_MAX_LENGTH)

    _blank_note_is_none = field_validator("version_note")(blank_is_none)

    @model_validator(mode="after")
    def _media_mutation_exclusive(self) -> "StandaloneSourceUpdate":
        if self.upload_id is not None and self.remove_media:
            raise ValueError("Send upload_id or remove_media, not both")
        return self


class SourceMatchRead(BaseModel):
    """One of the caller's sources that shares a media hash or a normalized URL with the probe."""

    id: uuid.UUID
    title: str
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
    duplicated_from_source_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
    event_citation_count: int
    case_citation_count: int
    hidden_at: datetime | None = None


class StandaloneSourceListResponse(BaseModel):
    """One page of ``GET /sources`` with the total matching count."""

    items: list[StandaloneSourceListItem]
    total: int


SourceVersionField = Literal[
    "file",
    "title",
    "capture_device",
    "links",
    "captured_at",
    "capture_position",
    "tags",
]


class SourceVersionRead(BaseModel):
    """One version of a source: its head or an earlier version."""

    id: uuid.UUID
    version_no: int
    # When this version's content was saved.
    updated_at: datetime
    # The owner's note on the write that produced this version.
    note: str | None
    # Events citing this version that the reader can see.
    event_citation_count: int
    changed_fields: list[SourceVersionField] | None = None


class CitedEventRead(EventList):
    """An event that cites a version of the source."""

    # The version of the source the event cites.
    cited_version_no: int


class CitingEventRead(CitedEventRead):
    """A published event of the source's owner that cites the source, which a source edit can
    publish a new version of (``StandaloneSourceUpdate.publish_event_ids``)."""

    # Approvals of the event's live version.
    approval_count: int


class StandaloneSourceDetail(StandaloneSourceListItem):
    """Full source page payload for ``GET /sources/{source_id}``."""

    can_edit: bool
    can_delete: bool
    cited_events: list[CitedEventRead]
    cited_cases: list[CaseRead]
    # Every version of the source, newest first.
    versions: list[SourceVersionRead]
    # The version a write to the content creates: ``version_no`` + 1 while the source is
    # standalone, an event with a public status cites one of its versions, or a published event
    # cites the head, else ``version_no``.
    next_version_no: int
    # Empty unless the reader can edit the source.
    citing_events: list[CitingEventRead]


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

    matches: list[SourceMatchRead]

import uuid
from datetime import UTC, datetime
from typing import Annotated

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.models.media import MediaKind, MediaRole
from app.models.source import (
    SOURCE_ORIGIN_TOOL_MAX_LENGTH,
    SOURCE_PUBLISHER_NAME_MAX_LENGTH,
    SOURCE_PUBLISHER_PLATFORM_MAX_LENGTH,
    SOURCE_TITLE_MAX_LENGTH,
    SOURCE_URL_MAX_LENGTH,
    ArchiveProvider,
    CaptureDevice,
    PostedAtPrecision,
    SourceRole,
)
from app.schemas.media import MediaCredit, MediaLicense, MediaRead
from app.schemas.tag import TagRead
from app.services.imagery import ImageryKind, ProviderGroup, SourceWarningCode
from app.services.sanitize import safe_link_href

SourceUrl = Annotated[str, StringConstraints(max_length=SOURCE_URL_MAX_LENGTH)]
OSA_TOOL_PATTERN = r"^[a-z][a-z0-9_]{0,63}$"


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def _blank_is_none(value: str | None) -> str | None:
    return (value or "").strip() or None


def _http_url_or_none(value: str | None) -> str | None:
    cleaned = _blank_is_none(value)
    if cleaned is None:
        return None
    if safe_link_href(cleaned) is None:
        raise ValueError("URL must be an http(s) link")
    return cleaned


# An instant without an offset reads as UTC, as the forms send it.
UtcDatetime = Annotated[datetime, AfterValidator(_as_utc)]

# Bound on the lists a request may carry before the service counts them. The service owns the
# product caps (``models/source.MAX_SOURCES_PER_EVENT``, ``MAX_LINKS_PER_SOURCE``) and answers
# past them with a typed 400; this ceiling only stops an oversized payload at the parser.
LIST_PARSE_CEILING = 100


class CoordsRead(BaseModel):
    """One WGS84 point on the wire, nested so a payload can carry several points."""

    lat: float
    lng: float


class CoordsCreate(BaseModel):
    """One WGS84 point as a write takes it; the service checks the ranges."""

    lat: float
    lng: float


class SourcePublisher(BaseModel):
    """The account, channel, outlet or agency that published a source."""

    model_config = ConfigDict(extra="forbid")

    name: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=SOURCE_PUBLISHER_NAME_MAX_LENGTH
        ),
    ]
    platform: (
        Annotated[
            str,
            StringConstraints(
                strip_whitespace=True, max_length=SOURCE_PUBLISHER_PLATFORM_MAX_LENGTH
            ),
        ]
        | None
    ) = None
    url: SourceUrl | None = None

    _blank_platform_is_none = field_validator("platform")(_blank_is_none)
    _clean_url = field_validator("url")(_http_url_or_none)


class SourceOrigin(BaseModel):
    """Where a source was created (OSA origin)."""

    model_config = ConfigDict(extra="forbid")

    tool: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True,
            max_length=SOURCE_ORIGIN_TOOL_MAX_LENGTH,
            pattern=OSA_TOOL_PATTERN,
        ),
    ]
    url: SourceUrl | None = None

    _clean_url = field_validator("url")(_http_url_or_none)


class SourceLinkCreate(BaseModel):
    """One URL of a source as the event form posts it."""

    model_config = ConfigDict(extra="forbid")

    url: SourceUrl
    # When the media was posted at this URL (UTC).
    posted_at: UtcDatetime | None = None
    posted_at_precision: PostedAtPrecision = "instant"
    # The archived copy (``services/source_archive.validate_snapshot``). A paste equal to the
    # stored copy keeps its ``archived_at``.
    snapshot_url: SourceUrl | None = None
    archive_provider: ArchiveProvider | None = None
    archived_at: UtcDatetime | None = None

    @model_validator(mode="after")
    def _archive_consistency(self) -> "SourceLinkCreate":
        snapshot = (self.snapshot_url or "").strip() or None
        if snapshot is None and self.archive_provider is not None:
            raise ValueError("archive_provider requires snapshot_url")
        if snapshot is None and self.archived_at is not None:
            raise ValueError("archived_at requires snapshot_url")
        return self


class SourceCreate(BaseModel):
    """One source block of an event form.

    A write posts the event's whole list and the stored sources follow it. ``id`` names a
    stored source of this event to update in place; a source without one is created, and a
    stored source the list leaves out is detached (and deleted if no other event cites it).

    The file is one of ``upload_id`` (a staged file from ``POST /uploads``) and ``media_id``
    (a stored file of this event: this source's own keeps it, another source's is copied onto
    this one as a new media row on the same stored object). Neither means no file.
    """

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID | None = None
    osa_id: uuid.UUID | None = None
    title: Annotated[
        str, StringConstraints(strip_whitespace=True, max_length=SOURCE_TITLE_MAX_LENGTH)
    ] = ""
    role: SourceRole | None = None
    capture_device: CaptureDevice | None = None
    captured_at: UtcDatetime | None = None
    capture_position: CoordsCreate | None = None
    # Ratchets on a stored source: a posted false keeps a flagged source flagged.
    is_graphic: bool = False
    publisher: SourcePublisher | None = None
    license: MediaLicense | None = None
    origin: SourceOrigin | None = None
    links: list[SourceLinkCreate] = Field(default_factory=list, max_length=LIST_PARSE_CEILING)
    tag_ids: list[uuid.UUID] = Field(default_factory=list, max_length=LIST_PARSE_CEILING)
    upload_id: uuid.UUID | None = None
    media_id: uuid.UUID | None = None
    media_credit: MediaCredit | None = None
    media_license: MediaLicense | None = None

    @model_validator(mode="after")
    def _one_file(self) -> "SourceCreate":
        if self.upload_id is not None and self.media_id is not None:
            raise ValueError("A source carries one file: send upload_id or media_id, not both")
        return self


class ArchivedLinkRead(BaseModel):
    """One link's archived copy."""

    url: str
    provider: ArchiveProvider
    archived_at: datetime | None


class SourceLinkRead(BaseModel):
    url: str
    posted_at: datetime | None
    posted_at_precision: PostedAtPrecision
    # NULL until an analyst records a copy.
    archived: ArchivedLinkRead | None


class SourceWarning(BaseModel):
    """What keeps a reader from reopening a satellite or aircraft image (``services/imagery``).
    Never blocks a write."""

    model_config = ConfigDict(from_attributes=True)

    code: SourceWarningCode
    message: str
    # The link it is about; NULL for the whole source.
    url: str | None


class SourceRead(BaseModel):
    """One source of an event, in the event's source order."""

    id: uuid.UUID
    osa_id: uuid.UUID | None = None
    title: str
    role: SourceRole | None
    capture_device: CaptureDevice | None
    captured_at: datetime | None
    capture_position: CoordsRead | None
    is_graphic: bool
    publisher: SourcePublisher | None = None
    license: str | None = None
    origin: SourceOrigin | None = None
    # Ordered by ``posted_at``.
    links: list[SourceLinkRead]
    tags: list[TagRead]
    # NULL for a URL-only source.
    media: MediaRead | None
    # Empty unless ``capture_device`` is ``satellite`` or ``aircraft``.
    warnings: list[SourceWarning]


class UploadRead(BaseModel):
    """A staged file, referenced by a source's ``upload_id`` or an event's proof body until
    ``expires_at``."""

    id: uuid.UUID
    kind: MediaKind
    purpose: MediaRole
    sha256: str
    original_sha256: str | None = None
    mime: str | None = None
    original_filename: str | None
    # Where the stored file renders, so the form can preview it.
    storage_url: str
    expires_at: datetime


class UploadFromLink(BaseModel):
    """A post link to stage a file from, for ``POST /uploads/from-link``."""

    model_config = ConfigDict(extra="forbid")

    url: SourceUrl
    # Which of the post's files, in post order.
    index: int = Field(default=0, ge=0)


class UploadFromProof(BaseModel):
    """A proof image to stage a copy of as a source file, for ``POST /uploads/from-proof``."""

    model_config = ConfigDict(extra="forbid")

    event_id: uuid.UUID
    # The image's ``src`` in the event's proof body: its stored URL.
    url: SourceUrl


class LinkUploadRead(UploadRead):
    """A file staged from a post link."""

    # The kind of every file the post holds, in post order; ``index`` picks one.
    post_media: list[MediaKind]


class SourceCheckLink(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: SourceUrl
    snapshot_url: SourceUrl | None = None


class SourceCheck(BaseModel):
    """A source as the form holds it, for ``POST /sources/check``."""

    model_config = ConfigDict(extra="forbid")

    # The check covers these capture devices alone.
    capture_device: ImageryKind
    captured_at: UtcDatetime | None = None
    links: list[SourceCheckLink] = Field(default_factory=list, max_length=LIST_PARSE_CEILING)


class ImageryProviderRef(BaseModel):
    """An imagery provider of ``services/imagery.PROVIDERS``, by id and name."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str


class ImageryProviderRead(ImageryProviderRef):
    """One imagery provider of ``services/imagery.PROVIDERS``."""

    group: ProviderGroup
    # ``""`` for a provider that cannot be reopened.
    credit: str
    # How a reader reopens the image, or why no reader can.
    help: str


class SourceLinkCheckRead(BaseModel):
    url: str
    # NULL for an unlisted link.
    provider: ImageryProviderRead | None


class SourceCheckRead(BaseModel):
    """The provider each link opens and the warnings the source would carry."""

    links: list[SourceLinkCheckRead]
    warnings: list[SourceWarning]

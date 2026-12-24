import math
import uuid
from datetime import datetime
from typing import Annotated, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationInfo,
    field_validator,
    model_validator,
)

from app.core.constants import ImageryKind, ProviderGroup, SourceWarningCode
from app.models.media import MediaKind, MediaRole
from app.models.source import (
    MAX_CLIPS_PER_SOURCE,
    SOURCE_TITLE_MAX_LENGTH,
    ArchiveProvider,
    CaptureDevice,
    PostedAtPrecision,
    SourceRole,
)
from app.schemas.media import MediaRead
from app.schemas.osa import OsaUrl, UtcDatetime
from app.schemas.tag import TagRead
from app.schemas.user import AuthorRef

SourceUrl = OsaUrl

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

    model_config = ConfigDict(extra="forbid")

    lat: float
    lng: float


class ClipRange(BaseModel):
    """One time range inside a video or audio source, in seconds from the start."""

    model_config = ConfigDict(extra="forbid")

    start_s: float = Field(ge=0)
    end_s: float = Field(gt=0)

    @field_validator("start_s", "end_s")
    @classmethod
    def _finite(cls, value: float, info: ValidationInfo) -> float:
        if not math.isfinite(value):
            raise ValueError(f"{info.field_name} must be finite")
        return value

    @model_validator(mode="after")
    def _ordered_bounds(self) -> Self:
        if self.end_s <= self.start_s:
            raise ValueError("end_s must be greater than start_s")
        return self


def validate_ordered_clips(ranges: list[ClipRange] | None) -> list[ClipRange] | None:
    """Validate that a list of clips is ordered and non-overlapping."""
    if ranges is None:
        return None
    prev_end: float | None = None
    for item in ranges:
        if prev_end is not None and item.start_s < prev_end - 1e-3:
            raise ValueError("clips must be ordered and non-overlapping")
        prev_end = item.end_s
    return ranges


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
    stored source of this event; ``source_id`` cites an existing visible source, whoever owns
    it. A block that changes the content of a source the event owner owns writes that source,
    and one that changes a source another analyst owns is refused. A source without either is
    created, and a stored source the list leaves out is detached (remaining in the owner's
    sources), except a withheld source when the caller is not an admin, which stays cited.

    The file is one of ``upload_id`` (a staged file from ``POST /uploads``) and ``media_id``
    (a stored file of this event or of the source named by ``source_id``). Neither means no file
    unless omitted on a minimal ``source_id`` payload.
    """

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID | None = None
    source_id: uuid.UUID | None = None
    title: Annotated[
        str, StringConstraints(strip_whitespace=True, max_length=SOURCE_TITLE_MAX_LENGTH)
    ] = ""
    role: SourceRole | None = None
    clips: list[ClipRange] | None = Field(
        default=None, min_length=1, max_length=MAX_CLIPS_PER_SOURCE
    )
    capture_device: CaptureDevice | None = None
    captured_at: UtcDatetime | None = None
    capture_position: CoordsCreate | None = None
    # Ratchets on a stored source: a posted false keeps a flagged source flagged.
    is_graphic: bool = False
    links: list[SourceLinkCreate] = Field(default_factory=list, max_length=LIST_PARSE_CEILING)
    tag_ids: list[uuid.UUID] = Field(default_factory=list, max_length=LIST_PARSE_CEILING)
    upload_id: uuid.UUID | None = None
    media_id: uuid.UUID | None = None
    # Published events of the owner that cite an earlier version of this source once the write is
    # applied: each gets the current version and files an event version with the request's
    # ``note``, which is then required. Ignored unless this block edits an owned source.
    publish_event_ids: list[uuid.UUID] = Field(default_factory=list, max_length=LIST_PARSE_CEILING)
    # Owner-owned ``v0`` draft source on this event that this citation replaces. Detached and
    # deleted only when it stays at ``version_no == 0`` and nothing else cites it.
    replaces_draft_source_id: uuid.UUID | None = None

    @field_validator("clips")
    @classmethod
    def _ordered_clips(cls, ranges: list[ClipRange] | None) -> list[ClipRange] | None:
        return validate_ordered_clips(ranges)

    @model_validator(mode="after")
    def _one_file(self) -> "SourceCreate":
        if self.id is not None and self.source_id is not None:
            raise ValueError("Send id or source_id, not both")
        if self.replaces_draft_source_id is not None and self.source_id is None:
            raise ValueError("replaces_draft_source_id requires source_id")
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
    title: str
    role: SourceRole | None
    clips: list[ClipRange] | None = None
    capture_device: CaptureDevice | None
    captured_at: datetime | None
    capture_position: CoordsRead | None
    is_graphic: bool
    # Ordered by ``posted_at``.
    links: list[SourceLinkRead]
    tags: list[TagRead]
    # NULL for a URL-only source.
    media: MediaRead | None
    # Empty unless ``capture_device`` is ``satellite`` or ``aircraft``.
    warnings: list[SourceWarning]
    # 0 for a machine-created draft source; counts up from 1 once validated or human-created.
    version_no: int
    # Server-computed flag: true while ``version_no == 0``.
    is_draft: bool
    # NULL on a head, which holds the latest version. Set on a superseded version, which no
    # write changes.
    head_id: uuid.UUID | None
    # The head's ``version_no``, set with ``head_id``.
    current_version_no: int | None
    # The analyst who owns the source and alone edits it; NULL once their account is gone.
    owner: AuthorRef | None = None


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
    # Also read the posts the post quotes and links, and append their text to ``post_text``.
    named_posts: bool = False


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
    # UTC publication timestamp read from the post, when available.
    posted_at: datetime | None
    # Text read from the post, then from the posts it names when the request asks for them.
    post_text: str | None = None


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

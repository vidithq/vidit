import uuid
from datetime import date, datetime, time
from typing import Annotated, Any, Literal, get_args

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_serializer,
    model_validator,
)

from app.core.constants import MAX_EVENT_GEOLOCATORS
from app.models.archive_import_job import ArchiveImportJobStatus
from app.models.event import (
    TITLE_MAX_LENGTH,
    BeforeClosedStatus,
    EventOrigin,
    EventStatus,
    VersionZero,
)
from app.models.media import MediaKind, MediaRole
from app.models.source import (
    CAPTURE_DEVICES,
    ArchiveProvider,
    CaptureDevice,
    PostedAtPrecision,
    SourceRole,
)
from app.schemas import UsernameRef, blank_is_none
from app.schemas.conflict import ConflictRead
from app.schemas.media import MediaRead
from app.schemas.source import LIST_PARSE_CEILING, CoordsRead, SourceCreate, SourceRead
from app.schemas.tag import TagRead
from app.schemas.user import AuthorRef

# ``GET /events?sort=``: ``created_at`` then ``id``, descending or ascending.
EventListSort = Literal["newest", "oldest", "occurred"]

# Compact map marker tuple returned by ``GET /events/points``:
# ``[id, lat, lng, occurred_date, added_date, detected_flag]``.
MapPointItem = tuple[uuid.UUID, float, float, date | None, date, Literal[0, 1]]

_SOURCE_ROLES = frozenset(get_args(SourceRole))


class PresignedUploadRead(BaseModel):
    """One browser direct-to-storage upload: POST a multipart form to ``url``
    with every ``fields`` entry ahead of the file part (S3 ignores fields
    after the file)."""

    url: str
    fields: dict[str, str]


class ArchiveImportPresignRead(BaseModel):
    """Response of ``POST /events/import-archive/presign``."""

    upload_key: str
    upload: PresignedUploadRead


class ArchiveImportEnqueue(BaseModel):
    """Body of the JSON enqueue. ``estimated_post_count`` is a cosmetic volume hint
    (the worker stamps the exact ``detection_count``)."""

    model_config = ConfigDict(extra="forbid")

    upload_key: str = Field(min_length=1, max_length=512)
    # Bounded so an oversized int is a 422, not a 500 at the Integer column.
    estimated_post_count: int | None = Field(default=None, ge=1, le=10_000_000)


class ArchiveImportJobRead(BaseModel):
    """One archive-import job as the owner polls it.

    ``status`` walks ``queued`` → ``running`` → ``done`` | ``failed``. The
    counts are final once ``done`` (zero until then): ``created`` is new
    ``draft`` rows; ``updated`` an open detection overwritten by a newer
    parse; ``skipped`` a detection left alone (the matched row is not one to
    touch, or already up to date); ``failed`` a detection that raised
    mid-persist and was rolled back (the others still land).
    """

    id: uuid.UUID
    status: ArchiveImportJobStatus
    # ``estimated_post_count`` is a display hint stamped at enqueue; ``progress_*`` is
    # the worker's live scan position once the detection count is exact.
    estimated_post_count: int | None
    processed_detection_count: int
    detection_count: int | None
    created: int = Field(validation_alias="created_count")
    updated: int = Field(validation_alias="updated_count")
    skipped: int = Field(validation_alias="skipped_count")
    failed: int = Field(validation_alias="failed_count")
    error: str | None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


# Boundary cap on the note attached to a version (the column is unbounded
# ``Text``), so an over-long note is a 422. Both caps are generated into the frontend's
# ``lib/api-constants.ts``.
VERSION_NOTE_MAX_LENGTH = 280
CLOSE_REASON_MAX_LENGTH = 2000


class EventSnapshotMediaRead(BaseModel):
    """Stored media metadata inside a version snapshot."""

    id: uuid.UUID
    storage_url: str
    role: MediaRole | None = None
    kind: MediaKind | None = None
    sha256: str | None = None
    original_sha256: str | None = None
    mime: str | None = None
    original_filename: str | None = None


class EventSnapshotConflictRead(BaseModel):
    """Stored conflict reference inside a version snapshot."""

    id: uuid.UUID
    name: str


class EventSnapshotSourceLinkRead(BaseModel):
    """One link of a snapshotted source (``services/versions.source_entry``)."""

    url: str
    posted_at: datetime | None = None
    posted_at_precision: PostedAtPrecision | None = None
    snapshot_url: str | None = None
    archive_provider: ArchiveProvider | None = None
    archived_at: datetime | None = None


class EventSnapshotSourceRead(BaseModel):
    """One snapshotted source (``services/versions.source_entry``).

    Historical rows filed before the shared-source migration may store ``level``
    and ``kind`` instead of ``role`` and ``capture_device``; the pre-validator
    promotes valid values into the current fields.
    """

    title: str | None = None
    role: SourceRole | None = None
    capture_device: CaptureDevice | None = None
    captured_at: datetime | None = None
    capture_position: CoordsRead | None = None
    is_graphic: bool | None = None
    links: list[EventSnapshotSourceLinkRead] = Field(default_factory=list)
    tags: list[TagRead] = Field(default_factory=list)
    media: EventSnapshotMediaRead | None = None
    osa_extensions: dict[str, Any] | None = None

    @model_validator(mode="before")
    @classmethod
    def _promote_legacy_fields(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        data = dict(value)
        if data.get("role") is None and data.get("level") in _SOURCE_ROLES:
            data["role"] = data["level"]
        if data.get("capture_device") is None and data.get("kind") in CAPTURE_DEVICES:
            data["capture_device"] = data["kind"]
        return data


class EventSnapshotRead(BaseModel):
    """Superseded event state stored on ``EventVersion.snapshot``.

    Tolerant defaults accept historical snapshots and empty ``{}`` redacted
    snapshots cleanly.
    """

    title: str | None = None
    coords: CoordsRead | None = None
    occurred_date: date | None = None
    occurred_time: time | None = None
    sources: list[EventSnapshotSourceRead] = Field(default_factory=list)
    tags: list[TagRead] = Field(default_factory=list)
    conflicts: list[EventSnapshotConflictRead] = Field(default_factory=list)
    proof: str | None = None
    proof_media: list[EventSnapshotMediaRead] = Field(default_factory=list)
    osa_extensions: dict[str, Any] | None = None


class EventVersionRead(BaseModel):
    """One superseded version of an event.

    ``version_no`` is the version this row holds: an event at version 3
    answers with snapshots 2 and 1. ``snapshot`` carries the editable fields as
    they stood (``services/versions.build_snapshot``), including each source
    with its links, tags and file as the shape ``SourceRead`` serves, since a
    source an edit drops is gone with its row.
    """

    id: uuid.UUID
    version_no: int
    # NULL once that account is erased or soft-deleted.
    edited_by: AuthorRef | None
    # NULL when none was left, and on a redacted version.
    note: str | None
    created_at: datetime
    # ``{}`` on a redacted version.
    snapshot: EventSnapshotRead
    # Whether an admin blanked this version; the row and number stay.
    redacted: bool

    model_config = ConfigDict(from_attributes=True)

    @model_serializer(mode="wrap")
    def _serialize_snapshot(self, handler):
        data = handler(self)
        data["snapshot"] = (
            {} if self.redacted else self.snapshot.model_dump(exclude_unset=True, mode="json")
        )
        return data


class EventVersionList(BaseModel):
    """An event's history: the superseded versions, newest first.

    Paged like every other list; ``total`` is the whole history.
    """

    items: list[EventVersionRead]
    total: int


class EventCloseUnusedSourceRead(BaseModel):
    """One owner source cited only by this event, eligible for deletion on close."""

    source_id: uuid.UUID
    title: str
    first_url: str | None
    is_draft: bool


class EventCloseCitationRef(BaseModel):
    """A visible event or case that cites a source on the event being closed."""

    id: uuid.UUID
    title: str
    status: EventStatus | None = None


class EventCloseKeptSourceRead(BaseModel):
    """One source kept on event close, with the visible reasons it stays."""

    source_id: uuid.UUID
    title: str
    first_url: str | None
    is_draft: bool
    is_foreign: bool
    owner: AuthorRef | None
    citing_events: list[EventCloseCitationRef]
    citing_cases: list[EventCloseCitationRef]
    # Non-visible citing events or cases that still keep this source from deletion.
    hidden_event_count: int
    hidden_case_count: int


class EventClosePreviewRead(BaseModel):
    """Preview of the source impact of closing an event."""

    unused_sources: list[EventCloseUnusedSourceRead]
    kept_sources: list[EventCloseKeptSourceRead]


class EventCloseRequest(BaseModel):
    """Body for ``POST /events/{id}/close``. The reason is required because a
    closed event stays public."""

    model_config = ConfigDict(extra="forbid")

    close_reason: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=CLOSE_REASON_MAX_LENGTH),
    ]
    delete_source_ids: list[uuid.UUID] = Field(default_factory=list, max_length=LIST_PARSE_CEILING)


class EventRead(BaseModel):
    id: uuid.UUID
    title: str
    # Required-nullable: ``build_event_read`` always passes it, so the key is always serialised.
    # Present for every ``geolocated`` row.
    coords: CoordsRead | None
    # In the order the author set (``models/source.event_source_order``).
    sources: list[SourceRead]
    # Sanitised HTML (``services/sanitize.sanitize_html``).
    proof: str | None
    occurred_date: date | None
    # UTC; NULL when the hour is unknown.
    occurred_time: time | None
    created_at: datetime
    # When the row became ``geolocated``: the date credited to version 1 on the
    # version pages. NULL until publication.
    geolocated_at: datetime | None
    # NULL until the event is closed.
    closed_at: datetime | None
    # Set only on a withheld event, which only an admin reads.
    hidden_at: datetime | None
    # Whether any source is graphic (``Source.is_graphic``); derived, never stored.
    is_graphic: bool
    status: EventStatus
    # Version this payload is: 0 while a detection, 1 once published, then one
    # higher per edit (``publish_version``).
    version_no: int
    # NULL while open.
    close_reason: str | None
    # Drives the badge for closed rows. NULL while open.
    before_closed_status: BeforeClosedStatus | None
    # How the event entered Vidit. Read-only, never moved after creation.
    origin: EventOrigin
    # The post a machine import was read from (not a source). NULL when none.
    origin_url: str | None
    owner: AuthorRef
    # Durable geolocation credit, oldest first. Empty until ``geolocated``.
    geolocators: list[AuthorRef]
    # Card / preview thumbnail (``services.thumbnails`` owns the pick rule), so
    # a preview needn't re-derive it client-side.
    thumbnail: MediaRead | None
    tags: list[TagRead]
    conflicts: list[ConflictRead]
    # True on ``GET /events/{id}`` when the signed-in reader holds a pending invitation to share
    # the credit; false for anyone else and on write responses, which only the owner reads.
    viewer_invite_pending: bool = False
    # On ``GET /events/{id}`` and the write responses: what version 0 is, the detection the event
    # was published from (or still is). NULL when the history has no version 0, and on list reads.
    version_zero: VersionZero | None = None

    model_config = {"from_attributes": True}


class EventList(BaseModel):
    id: uuid.UUID
    title: str
    # Required-nullable like ``EventRead.coords``.
    coords: CoordsRead | None
    occurred_date: date | None
    is_graphic: bool
    status: EventStatus
    # Tells a rejected detection and a retracted geolocation apart.
    before_closed_status: BeforeClosedStatus | None
    owner: AuthorRef
    geolocators: list[AuthorRef]
    # Card thumbnail (``services.thumbnails``), None when neither exists. One
    # media keeps the list light; ``EventRead.sources`` has the full set. No
    # default so a constructor can't silently ship a false "no media".
    media: MediaRead | None
    tags: list[TagRead]
    conflicts: list[ConflictRead]

    model_config = {"from_attributes": True}


class GeolocatorInviteCreate(BaseModel):
    """Who to invite: the body of ``POST /events/{id}/geolocator-invites``, and one entry of the
    ``geolocator_invites`` field of the two publishing writes."""

    model_config = ConfigDict(extra="forbid")

    username: UsernameRef


EventTitle = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=TITLE_MAX_LENGTH)
]


def _naive_time(value: time) -> time:
    """The column stores a naive UTC time of day; an offset cannot be normalised without a date."""
    if value.tzinfo is not None:
        raise ValueError("occurred_time must be a UTC time of day with no offset (HH:MM)")
    return value


NaiveTime = Annotated[time, AfterValidator(_naive_time)]


_INVITES_DESCRIPTION = (
    "Analysts invited to share the credit once the event is published, in the same transaction."
)


class EventWriteBase(BaseModel):
    """Fields every event write carries."""

    model_config = ConfigDict(extra="forbid")

    title: EventTitle
    occurred_date: date | None = None
    occurred_time: NaiveTime | None = None
    proof: str | None = None
    # The editor's note, stored on the version this edit supersedes and on any source version or
    # citing event version the write creates.
    note: str | None = Field(default=None, max_length=VERSION_NOTE_MAX_LENGTH)
    tag_ids: list[uuid.UUID] = Field(default_factory=list, max_length=LIST_PARSE_CEILING)
    conflict_ids: list[uuid.UUID] = Field(default_factory=list, max_length=LIST_PARSE_CEILING)
    sources: list[SourceCreate] = Field(max_length=LIST_PARSE_CEILING)

    _blank_note_is_none = field_validator("note")(blank_is_none)


class EventCreate(EventWriteBase):
    """Body of ``POST /events``: direct geolocate."""

    lat: float
    lng: float
    geolocator_invites: list[GeolocatorInviteCreate] = Field(
        default_factory=list,
        max_length=MAX_EVENT_GEOLOCATORS,
        description=_INVITES_DESCRIPTION,
    )


class EventVersionCreate(EventWriteBase):
    """Body of ``POST /events/{id}/versions``: publish a detection or edit a published event."""

    lat: float
    lng: float
    version_no: int | None = Field(
        None,
        ge=0,
        description="The version the form was loaded at; a row that moved past it answers 409.",
    )
    geolocator_invites: list[GeolocatorInviteCreate] = Field(
        default_factory=list,
        max_length=MAX_EVENT_GEOLOCATORS,
        description=_INVITES_DESCRIPTION,
    )


class GeolocatorInviteRead(BaseModel):
    """One pending invitation to share an event's geolocation credit."""

    user: AuthorRef
    invited_at: datetime

    model_config = {"from_attributes": True}


class FeedItemRead(EventList):
    """One feed row: an event card plus when it entered the feed.

    ``status`` tells ``geolocated`` and ``draft`` apart; ``owner`` is the analyst credited
    (``services.social.get_feed``).
    """

    # ``detected_at`` for a detection, ``geolocated_at`` for a geolocation: the sort key.
    feed_at: datetime


class DayCount(BaseModel):
    date: date
    count: int


class DateHistogram(BaseModel):
    """Events per day on each date axis, ascending, days without a row left out, and the events
    in all (``services.event_filters.date_histogram``)."""

    occurred_date: list[DayCount]
    # The UTC day of ``created_at``.
    submitted: list[DayCount]
    # The events under every filter, both date windows included.
    total: int


class PaginatedEventDetails(BaseModel):
    """Full-detail paginated events: the owner Detections-queue payload.

    Carries ``EventRead`` items so the queue can judge media and name missing
    tags and conflicts without a per-row round-trip. ``total`` counts the set
    the ``readiness`` filter selected; ``ready_total`` and ``incomplete_total``
    split the whole queue regardless of that filter.
    """

    items: list[EventRead]
    total: int
    page: int
    per_page: int
    ready_total: int
    incomplete_total: int


class PossibleDuplicateRead(BaseModel):
    """Soft-warning hit on the submit form's possible-duplicate probe."""

    id: uuid.UUID
    title: str
    # Always located: the query filters ``status IN (geolocated, draft)`` and
    # skips NULL-coordinate rows.
    coords: CoordsRead
    # Nullable but always serialised (``duplicates.list_possible_duplicates``).
    occurred_date: date | None
    # Every link of the candidate's sources, in source order; a ``draft``
    # candidate may carry none.
    source_urls: list[str]
    # Geodesic distance in metres from the caller-supplied (lat, lng); float so
    # small distances don't round.
    distance_m: float
    owner: AuthorRef

    model_config = {"from_attributes": True}

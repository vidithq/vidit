import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.models.assist_run import AssistMode
from app.models.content_report import ContentReportReason, ContentReportResolution
from app.schemas.user import AuthorRef

# Ceiling on the reporter's free text (the column is unbounded ``Text``).
# Generated into the frontend's ``lib/api-constants.ts``.
DETAILS_MAX_LENGTH = 2000


ReportKind = Literal["event", "case", "site", "source", "assist_run"]


class ContentReportCreate(BaseModel):
    """Body for ``POST /reports``: ``kind`` and ``target_id`` name what is reported."""

    model_config = ConfigDict(extra="forbid")

    kind: ReportKind
    target_id: uuid.UUID
    reason: ContentReportReason
    details: (
        Annotated[
            str,
            StringConstraints(strip_whitespace=True, min_length=1, max_length=DETAILS_MAX_LENGTH),
        ]
        | None
    ) = None


class ReportedEvent(BaseModel):
    """The reported event as the admin queue names it, read live so an edited
    title shows its current wording."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    owner: AuthorRef


class ReportedCase(BaseModel):
    """The reported case as the admin queue names it, read live so a
    renamed case shows its current name."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    owner: AuthorRef
    # Set once the owner deleted it under an open report: withheld from every
    # read but an admin's, and erased when its last open report is resolved.
    deleted_at: datetime | None


class ReportedSite(BaseModel):
    """The reported site as the admin queue names it, read live."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    owner: AuthorRef


class ReportedSource(BaseModel):
    """The reported source as the admin queue names it, read live."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    owner: AuthorRef | None = None


class ReportedAssistRun(BaseModel):
    """The reported assist run as the admin queue names it, read live."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str | None
    mode: AssistMode
    source_url: str | None
    author: AuthorRef = Field(validation_alias="user")


class ContentReportRead(BaseModel):
    """One report as the admin queue reads it. A row names one target: ``event`` (with its
    ``event_id``), ``case``, ``site``, ``source`` or ``assist_run``, all NULL once the target is
    destroyed."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    # NULL once the event is hard-deleted; the report outlives it.
    event_id: uuid.UUID | None
    # NULL for any other report, and once the event is hard-deleted.
    event: ReportedEvent | None = None
    # NULL for an event report, and once the case is gone.
    case: ReportedCase | None = None
    # NULL for any other report, and once the site is gone.
    site: ReportedSite | None = None
    # NULL for any other report, and once the source is gone.
    source: ReportedSource | None = None
    # NULL for any other report, and once the assist run is gone.
    assist_run: ReportedAssistRun | None = None
    reason: ContentReportReason
    details: str | None
    # NULL for an anonymous report and after the reporter's erasure.
    reporter_id: uuid.UUID | None
    created_at: datetime
    resolved_at: datetime | None
    resolution: ContentReportResolution | None


class ContentReportUpdate(BaseModel):
    """Body for ``POST /admin/reports/{id}/resolve``."""

    model_config = ConfigDict(extra="forbid")

    resolution: ContentReportResolution


class ContentReportList(BaseModel):
    """One page of the admin report queue. Offset-paged: the leading open or resolved group flag
    is not a column a keyset cursor can walk."""

    items: list[ContentReportRead]
    total: int
    page: int
    per_page: int

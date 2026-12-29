import uuid
from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.models.assist_run import AssistMode
from app.models.content_report import (
    REPORTER_EMAIL_MAX_LENGTH,
    REPORTER_NAME_MAX_LENGTH,
    ContentReportReason,
    ContentReportResolution,
)
from app.schemas import NormalizedEmail
from app.schemas.user import AuthorRef

# Bounds generated into the frontend's ``lib/api-constants.ts``.
DETAILS_MIN_LENGTH = 10
DETAILS_MAX_LENGTH = 2000
REPORTER_NAME_MIN_LENGTH = 2
RESOLUTION_NOTE_MAX_LENGTH = 1000

TAKEDOWN_REASONS: frozenset[ContentReportReason] = frozenset(
    {"illegal_content", "copyright", "privacy", "other"}
)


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
    reporter_name: (
        Annotated[
            str,
            StringConstraints(
                strip_whitespace=True,
                min_length=REPORTER_NAME_MIN_LENGTH,
                max_length=REPORTER_NAME_MAX_LENGTH,
            ),
        ]
        | None
    ) = None
    reporter_email: NormalizedEmail | None = None
    good_faith_confirmed: bool = False
    # Directive 2011/93/EU (DSA art. 16(2)(c)): child sexual abuse reports may omit contact details.
    anonymous_csam: bool = False

    @model_validator(mode="after")
    def _validate_dsa_requirements(self) -> Self:
        if self.reporter_email is not None and len(self.reporter_email) > REPORTER_EMAIL_MAX_LENGTH:
            raise ValueError(
                f"Email address must be at most {REPORTER_EMAIL_MAX_LENGTH} characters."
            )
        if self.anonymous_csam and self.reason != "illegal_content":
            raise ValueError("Anonymous CSAM reporting applies only to illegal content reports.")
        if self.reason in TAKEDOWN_REASONS:
            if self.details is None or len(self.details) < DETAILS_MIN_LENGTH:
                raise ValueError(
                    f"Explain why this content should be removed in at least "
                    f"{DETAILS_MIN_LENGTH} characters."
                )
            if not self.good_faith_confirmed:
                raise ValueError("Good-faith confirmation is required for takedown requests.")
            if self.anonymous_csam:
                self.reporter_name = None
                self.reporter_email = None
            else:
                if self.reporter_name is None:
                    raise ValueError("Full name or organization is required.")
                if self.reporter_email is None:
                    raise ValueError("Email address is required.")
        return self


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
    reporter_name: str | None = None
    reporter_email: str | None = None
    good_faith_confirmed: bool = False
    created_at: datetime
    resolved_at: datetime | None
    resolution: ContentReportResolution | None
    resolution_note: str | None = None


class ContentReportUpdate(BaseModel):
    """Body for ``POST /admin/reports/{id}/resolve``."""

    model_config = ConfigDict(extra="forbid")

    resolution: ContentReportResolution
    resolution_note: (
        Annotated[
            str,
            StringConstraints(
                strip_whitespace=True,
                min_length=1,
                max_length=RESOLUTION_NOTE_MAX_LENGTH,
            ),
        ]
        | None
    ) = None


class ContentReportList(BaseModel):
    """One page of the admin report queue. Offset-paged: the leading open or resolved group flag
    is not a column a keyset cursor can walk."""

    items: list[ContentReportRead]
    total: int
    page: int
    per_page: int

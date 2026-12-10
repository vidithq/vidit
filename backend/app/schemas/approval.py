import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.user import AuthorRef


class ApprovalCreate(BaseModel):
    """Body of ``POST /events/{id}/approvals``: the version you read."""

    model_config = ConfigDict(extra="forbid")

    version_no: int = Field(ge=1)


class ApprovalRead(BaseModel):
    """One review of one version of an event.

    ``current`` is true while the review covers the live version of a published
    event.
    """

    id: uuid.UUID
    version_no: int
    reviewer: AuthorRef
    created_at: datetime
    current: bool


class ApprovalList(BaseModel):
    """``GET /events/{id}/approvals``: the reviews and viewer capabilities.

    ``viewer_can_approve`` is false for an anonymous caller, an event that is
    not published, and an analyst who holds or held credit on it.
    ``viewer_can_request_approval`` is true for an active geolocator of a
    published event.
    """

    items: list[ApprovalRead]
    viewer_can_approve: bool
    viewer_can_request_approval: bool

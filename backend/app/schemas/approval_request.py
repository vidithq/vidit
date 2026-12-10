import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.approval_request import ApprovalRequestStatus
from app.schemas import UsernameRef
from app.schemas.user import AuthorRef


class ApprovalRequestCreate(BaseModel):
    """Body of ``POST /events/{id}/approval-requests``: the analyst (``username``) you ask to
    approve the event."""

    model_config = ConfigDict(extra="forbid")

    username: UsernameRef


class ApprovalRequestRead(BaseModel):
    """One request that ``target`` review an event. ``version_no`` is the live version when it
    was sent; approving any version resolves it."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    event_id: uuid.UUID
    version_no: int
    requester: AuthorRef
    target: AuthorRef = Field(validation_alias="target_user")
    status: ApprovalRequestStatus
    created_at: datetime
    resolved_at: datetime | None


class ApprovalRequestTargetList(BaseModel):
    """``GET /events/{id}/approval-request-targets``: the analysts you can ask to approve the
    event now, and ``refusal``, why the analyst whose username is ``q`` is left out."""

    analysts: list[AuthorRef]
    refusal: str | None

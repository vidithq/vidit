import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.schemas.user import ExternalLinksRead


class UserProfile(BaseModel):
    """Public profile payload for ``GET /users/{username}``.

    Excludes ``email`` and ``is_admin``.
    """

    id: uuid.UUID
    username: str
    bio: str | None
    avatar_url: str | None
    external_links: ExternalLinksRead
    created_at: datetime
    followers_count: int
    following_count: int
    is_following: bool = False

    model_config = ConfigDict(from_attributes=True)

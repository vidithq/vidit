import uuid
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, StringConstraints

from app.models.media import MEDIA_LICENSE_MAX_LENGTH, MediaKind, MediaRole

MEDIA_CREDIT_MAX_LENGTH = 500


def _blank_is_none(value: str | None) -> str | None:
    return (value or "").strip() or None


MediaCredit = Annotated[
    str,
    StringConstraints(strip_whitespace=True, max_length=MEDIA_CREDIT_MAX_LENGTH),
    AfterValidator(_blank_is_none),
]
MediaLicense = Annotated[
    str,
    StringConstraints(strip_whitespace=True, max_length=MEDIA_LICENSE_MAX_LENGTH),
    AfterValidator(_blank_is_none),
]


class ProofMediaCreate(BaseModel):
    """Optional attribution metadata attached to one proof image URL during an event write."""

    model_config = ConfigDict(extra="forbid")

    storage_url: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
    ]
    credit: MediaCredit | None = None
    license: MediaLicense | None = None


class MediaRead(BaseModel):
    id: uuid.UUID
    role: MediaRole
    storage_url: str
    kind: MediaKind
    sha256: str
    original_sha256: str | None = None
    mime: str | None = None
    credit: str | None = None
    license: str | None = None
    original_filename: str | None = None

    model_config = {"from_attributes": True}

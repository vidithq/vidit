"""Dependency-free constants and literal types shared across layers."""

from __future__ import annotations

from typing import Literal

# Geolocators plus pending invitations, per event, the owner included.
# Generated into the frontend's ``lib/api-constants.ts``.
MAX_EVENT_GEOLOCATORS = 10

# Ceiling for cursor-paged endpoints. Generated into ``lib/api-constants.ts``.
MAX_PAGE_SIZE = 100

# Ceiling for referential lists (``GET /tags``, ``GET /conflicts``).
REFERENTIAL_MAX_ROWS = 2000

# Capture devices an imagery provider check applies to.
ImageryKind = Literal["satellite", "aircraft"]
IMAGERY_KINDS: tuple[ImageryKind, ...] = ("satellite", "aircraft")

ProviderGroup = Literal["accepted", "other", "aircraft_archive", "not_reopenable"]

SourceWarningCode = Literal[
    "provider_unknown",
    "provider_not_reopenable",
    "short_link",
    "permalink_shape",
    "capture_date_missing",
]

# Allowed MIME types and GIF frame cap. Generated into ``lib/api-constants.ts``.
ALLOWED_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp"}
ALLOWED_VIDEO_TYPES = {"video/mp4", "video/webm"}
GIF_CONTENT_TYPE = "image/gif"
GIF_FRAME_CONTENT_TYPE = "image/png"
MAX_GIF_FRAMES = 6

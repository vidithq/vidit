"""Shared router-boundary upload helpers."""

from __future__ import annotations

from fastapi import UploadFile

from app.config import settings


def read_avatar_bytes(file: UploadFile) -> tuple[bytes, str | None]:
    """Read an uploaded avatar up to one byte past ``max_image_size`` for service validation."""
    file.file.seek(0)
    return file.file.read(settings.max_image_size + 1), file.content_type

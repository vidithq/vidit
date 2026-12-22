import uuid
from datetime import datetime, timedelta

from sqlalchemy import ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base, CreatedAt, literal_check
from app.models.media import MediaKind, MediaRole

UPLOAD_TTL = timedelta(hours=24)


class Upload(Base):
    __tablename__ = "uploads"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    uploader_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    storage_key: Mapped[str] = mapped_column(Text)
    kind: Mapped[MediaKind] = mapped_column(String(10))
    purpose: Mapped[MediaRole] = mapped_column(
        String(10), default="source", server_default="source"
    )
    sha256: Mapped[str] = mapped_column(String(64))
    # Hex SHA-256 of the file as received, set only when intake re-encoded it to other bytes.
    original_sha256: Mapped[str | None] = mapped_column(String(64))
    mime: Mapped[str | None] = mapped_column(String(100))
    original_filename: Mapped[str | None] = mapped_column(Text)
    # The post the file was imported from, null for a picked file.
    source_url: Mapped[str | None] = mapped_column(Text)
    source_posted_at: Mapped[datetime | None]
    created_at: Mapped[CreatedAt]
    expires_at: Mapped[datetime]

    __table_args__ = (
        literal_check("kind", MediaKind, "ck_uploads_kind_valid"),
        literal_check("purpose", MediaRole, "ck_uploads_purpose_valid"),
        Index("ix_uploads_expires_at", "expires_at"),
    )

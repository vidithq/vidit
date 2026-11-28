import uuid
from typing import Literal

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base, CreatedAt, literal_check

MediaKind = Literal["image", "video"]

MediaRole = Literal["source", "proof"]

MEDIA_LICENSE_MAX_LENGTH = 255


class Media(Base):
    __tablename__ = "media"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    source_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("sources.id", ondelete="CASCADE")
    )
    event_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("events.id", ondelete="CASCADE"), index=True
    )
    storage_url: Mapped[str] = mapped_column(Text)
    kind: Mapped[MediaKind] = mapped_column(String(10))
    sha256: Mapped[str] = mapped_column(String(64))
    # Hex SHA-256 of the file as received, set only when intake re-encoded it to other bytes.
    original_sha256: Mapped[str | None] = mapped_column(String(64))
    mime: Mapped[str | None] = mapped_column(String(100))
    credit: Mapped[str | None] = mapped_column(Text)
    license: Mapped[str | None] = mapped_column(String(MEDIA_LICENSE_MAX_LENGTH))
    original_filename: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[CreatedAt]

    event = relationship("Event", back_populates="media")
    source = relationship("Source", back_populates="media")

    @property
    def role(self) -> MediaRole:
        return "source" if self.source_id is not None or self.source is not None else "proof"

    __table_args__ = (
        literal_check("kind", MediaKind, "ck_media_kind_valid"),
        UniqueConstraint("source_id", name="uq_media_source_id"),
        CheckConstraint("num_nonnulls(source_id, event_id) = 1", name="ck_media_one_parent"),
        Index("ix_media_sha256", "sha256"),
        Index("ix_media_original_sha256", "original_sha256"),
        Index("ix_media_storage_url", "storage_url"),
    )

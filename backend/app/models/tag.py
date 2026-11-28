import uuid

from sqlalchemy import Column, ForeignKey, String, Table
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base, CreatedAt

# Generated into the frontend's ``lib/api-constants.ts``.
NAME_MAX_LENGTH = 100

event_tags = Table(
    "event_tags",
    Base.metadata,
    Column(
        "event_id",
        ForeignKey("events.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("tag_id", ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True),
)


class Tag(Base):
    __tablename__ = "tags"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(NAME_MAX_LENGTH), unique=True)
    created_at: Mapped[CreatedAt]

    events = relationship("Event", secondary=event_tags, back_populates="tags")
    sources = relationship("Source", secondary="source_tags", back_populates="tags")
    cases = relationship("Case", secondary="case_tags", back_populates="tags")

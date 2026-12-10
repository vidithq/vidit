import uuid

from sqlalchemy import (
    ForeignKey,
    Index,
    Integer,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base, CreatedAt


class EventApproval(Base):
    __tablename__ = "event_approvals"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    event_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"))
    version_no: Mapped[int] = mapped_column(Integer)
    reviewer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    created_at: Mapped[CreatedAt]

    reviewer = relationship("User", foreign_keys=[reviewer_id])
    event = relationship("Event")

    __table_args__ = (
        Index(
            "uq_event_approvals_analyst",
            "event_id",
            "version_no",
            "reviewer_id",
            unique=True,
        ),
        Index("ix_event_approvals_reviewer_id", "reviewer_id"),
    )

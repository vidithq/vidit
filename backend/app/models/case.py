import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base, CreatedAt, UpdatedAt
from app.models.event import TITLE_MAX_LENGTH


class Case(Base):
    __tablename__ = "cases"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(TITLE_MAX_LENGTH))
    description: Mapped[str] = mapped_column(Text, default="")
    description_text: Mapped[str] = mapped_column(Text)
    osa_id: Mapped[uuid.UUID | None]
    osa_extensions: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    hidden_at: Mapped[datetime | None]
    deleted_at: Mapped[datetime | None]
    created_at: Mapped[CreatedAt]
    updated_at: Mapped[UpdatedAt]

    owner = relationship("User")
    items = relationship(
        "CaseEvent",
        back_populates="case",
        cascade="all, delete-orphan",
    )
    case_sources = relationship(
        "CaseSource",
        back_populates="case",
        cascade="all, delete-orphan",
        order_by=lambda: case_source_order(),
    )
    sources = relationship(
        "Source",
        secondary="case_sources",
        back_populates="cases",
        viewonly=True,
        order_by=lambda: (CaseSource.position, CaseSource.source_id),
    )

    __table_args__ = (
        Index("ix_cases_owner_created_at", "owner_id", "created_at"),
        Index("ix_cases_osa_id", "osa_id"),
        Index(
            "uq_cases_owner_osa_id",
            "owner_id",
            "osa_id",
            unique=True,
            postgresql_where=text("osa_id IS NOT NULL"),
        ),
        Index(
            "ix_cases_search_fts",
            text(
                "to_tsvector('simple_unaccent'::regconfig, (COALESCE(title, ''::character"
                " varying)::text || ' '::text) || COALESCE(description_text, ''::text))"
            ),
            postgresql_using="gin",
        ),
    )


class CaseEvent(Base):
    __tablename__ = "case_events"

    case_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cases.id", ondelete="CASCADE"), primary_key=True
    )
    event_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("events.id", ondelete="CASCADE"), primary_key=True
    )
    added_at: Mapped[CreatedAt]

    case = relationship("Case", back_populates="items")

    __table_args__ = (Index("ix_case_events_event_id", "event_id"),)


class CaseSource(Base):
    __tablename__ = "case_sources"

    case_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cases.id", ondelete="CASCADE"), primary_key=True
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sources.id", ondelete="CASCADE"), primary_key=True
    )
    position: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    added_at: Mapped[datetime] = mapped_column(
        default=lambda: datetime.now(UTC), server_default=func.now()
    )
    osa_extensions: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )

    case = relationship("Case", back_populates="case_sources")
    source = relationship("Source", back_populates="case_sources")

    __table_args__ = (Index("ix_case_sources_source_id", "source_id"),)


def case_source_order():
    return (CaseSource.position, CaseSource.source_id)

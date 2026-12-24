import uuid
from datetime import datetime
from typing import Any, Literal, get_args

from geoalchemy2 import Geometry
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Table,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base, CreatedAt, UpdatedAt, literal_check

SourceRole = Literal["direct", "indirect", "context"]
# The roles that support a publication (``services/events/sources.check_publish_floor``).
# Generated into the frontend's ``lib/api-constants.ts``.
EVIDENCE_ROLES: tuple[SourceRole, ...] = ("direct", "indirect")

CaptureDevice = Literal[
    "smartphone",
    "camera",
    "static_camera",
    "drone",
    "aircraft",
    "satellite",
    "dashcam",
    "body_cam",
]
CAPTURE_DEVICES: tuple[CaptureDevice, ...] = get_args(CaptureDevice)

PostedAtPrecision = Literal["instant", "day"]
ArchiveProvider = Literal["wayback", "archive_today", "ghostarchive", "other"]

# Ceilings per event and per source. A write past either is rejected, not truncated; an
# import truncates instead (no one to report to). These and the two input caps below are
# generated into the frontend's ``lib/api-constants.ts``.
MAX_SOURCES_PER_EVENT = 10
MAX_LINKS_PER_SOURCE = 10
MAX_CLIPS_PER_SOURCE = 20
# Input caps: the columns are unbounded ``Text``.
SOURCE_URL_MAX_LENGTH = 2000
SOURCE_TITLE_MAX_LENGTH = 255

source_tags = Table(
    "source_tags",
    Base.metadata,
    Column("source_id", ForeignKey("sources.id", ondelete="CASCADE"), primary_key=True),
    Column("tag_id", ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True),
    Index("ix_source_tags_tag_id", "tag_id"),
)


class EventSource(Base):
    __tablename__ = "event_sources"

    event_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("events.id", ondelete="CASCADE"), primary_key=True
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sources.id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[SourceRole | None] = mapped_column(String(10))
    clips: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    position: Mapped[int] = mapped_column(SmallInteger, default=0, server_default=text("0"))

    event = relationship("Event", back_populates="event_sources")
    source = relationship("Source", back_populates="event_sources")

    __table_args__ = (
        literal_check("role", SourceRole, "ck_event_sources_role_valid", nullable=True),
        Index("ix_event_sources_source_id", "source_id"),
    )


class Source(Base):
    __tablename__ = "sources"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    osa_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    site_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("sites.id", ondelete="CASCADE"), index=True
    )
    owner_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    duplicated_from_source_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("sources.id", ondelete="SET NULL")
    )
    # NULL on a head, the row that holds the latest content. Set on a superseded version, which
    # holds an earlier content and lives as long as its head. Machine-created draft sources start
    # at 0; human-created and validated sources start at 1 and increment on every content change
    # (``services/events/sources.keep_cited_version``).
    head_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"))
    version_no: Mapped[int] = mapped_column(Integer, default=1, server_default=text("1"))
    # The owner's words about the write that produced this version; NULL when they left none or
    # the version came from an event form or an OSA import.
    version_note: Mapped[str | None] = mapped_column(Text)
    author_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    note: Mapped[str | None] = mapped_column(Text)
    removed_at: Mapped[datetime | None]
    deleted_at: Mapped[datetime | None]
    hidden_at: Mapped[datetime | None]
    title: Mapped[str] = mapped_column(
        String(SOURCE_TITLE_MAX_LENGTH), default="", server_default=text("''")
    )
    capture_device: Mapped[CaptureDevice | None] = mapped_column(String(20))
    captured_at: Mapped[datetime | None]
    capture_position = mapped_column(
        Geometry("POINT", srid=4326, spatial_index=False), nullable=True
    )
    is_graphic: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    osa_extensions: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[CreatedAt]
    updated_at: Mapped[UpdatedAt]

    event_sources = relationship(
        "EventSource", back_populates="source", cascade="all, delete-orphan"
    )
    events = relationship(
        "Event", secondary="event_sources", back_populates="sources", viewonly=True
    )
    case_sources = relationship("CaseSource", back_populates="source", cascade="all, delete-orphan")
    cases = relationship("Case", secondary="case_sources", back_populates="sources", viewonly=True)
    author = relationship("User", foreign_keys=[author_id])
    owner = relationship("User", foreign_keys=[owner_id])
    head = relationship("Source", remote_side=[id], foreign_keys=[head_id], viewonly=True)
    links = relationship(
        "SourceLink",
        back_populates="source",
        cascade="all, delete-orphan",
        order_by=lambda: (
            SourceLink.posted_at.asc().nulls_last(),
            SourceLink.created_at,
            SourceLink.id,
        ),
    )
    tags = relationship("Tag", secondary=source_tags, back_populates="sources", order_by="Tag.name")
    media = relationship(
        "Media", uselist=False, back_populates="source", cascade="all, delete-orphan"
    )

    __table_args__ = (
        literal_check(
            "capture_device", CaptureDevice, "ck_sources_capture_device_valid", nullable=True
        ),
        CheckConstraint(
            "site_id IS NULL OR (capture_device = 'satellite' AND captured_at IS NOT NULL)",
            name="ck_sources_site_capture",
        ),
        CheckConstraint(
            "site_id IS NOT NULL OR (author_id IS NULL AND note IS NULL AND removed_at IS NULL)",
            name="ck_sources_site_fields",
        ),
        CheckConstraint(
            "version_no >= 0",
            name="ck_sources_version_no_nonnegative",
        ),
        CheckConstraint(
            "head_id IS NULL OR (site_id IS NULL AND osa_id IS NULL)",
            name="ck_sources_head_fields",
        ),
        Index("ix_sources_author_id", "author_id", postgresql_where=text("author_id IS NOT NULL")),
        Index("ix_sources_owner_id", "owner_id", postgresql_where=text("owner_id IS NOT NULL")),
        Index(
            "ix_sources_duplicated_from_source_id",
            "duplicated_from_source_id",
            postgresql_where=text("duplicated_from_source_id IS NOT NULL"),
        ),
        Index("ix_sources_head_id", "head_id", postgresql_where=text("head_id IS NOT NULL")),
        Index(
            "ix_sources_public_created",
            "created_at",
            "id",
            postgresql_where=text(
                "site_id IS NULL AND head_id IS NULL AND deleted_at IS NULL AND hidden_at IS NULL"
            ),
        ),
        Index(
            "ix_sources_search_fts",
            text(
                "to_tsvector('simple_unaccent'::regconfig,"
                " COALESCE(title, ''::character varying)::text)"
            ),
            postgresql_using="gin",
        ),
    )


class SourceLink(Base):
    __tablename__ = "source_links"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"))
    url: Mapped[str] = mapped_column(Text)
    posted_at: Mapped[datetime | None]
    posted_at_precision: Mapped[PostedAtPrecision] = mapped_column(
        String(10), default="instant", server_default=text("'instant'")
    )
    snapshot_url: Mapped[str | None] = mapped_column(Text)
    archive_provider: Mapped[ArchiveProvider | None] = mapped_column(String(20))
    archived_at: Mapped[datetime | None]
    created_at: Mapped[CreatedAt]

    source = relationship("Source", back_populates="links")

    __table_args__ = (
        UniqueConstraint("source_id", "url", name="uq_source_links_source_url"),
        literal_check(
            "posted_at_precision",
            PostedAtPrecision,
            "ck_source_links_posted_at_precision_valid",
        ),
        literal_check(
            "archive_provider",
            ArchiveProvider,
            "ck_source_links_archive_provider_valid",
            nullable=True,
        ),
        CheckConstraint(
            "(snapshot_url IS NULL) = (archive_provider IS NULL)"
            " AND (archived_at IS NULL OR snapshot_url IS NOT NULL)",
            name="ck_source_links_archive_stamp",
        ),
    )


def event_source_order():
    return (EventSource.position, EventSource.source_id)

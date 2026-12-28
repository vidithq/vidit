import uuid
from datetime import datetime
from typing import Any, Literal

from sqlalchemy import Float, ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base, CreatedAt, literal_check

AssistMode = Literal["geolocate", "prove"]
AssistStatus = Literal["queued", "running", "succeeded", "failed", "cancelled"]
AssistOutcome = Literal["place", "area", "multiple_locations", "none"]
AssistSourceKind = Literal["link", "upload", "osa", "source"]
AssistSourceMediaKind = Literal["image", "video"]


class AssistRun(Base):
    __tablename__ = "assist_runs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    mode: Mapped[AssistMode] = mapped_column(String(16))
    status: Mapped[AssistStatus] = mapped_column(
        String(16), default="queued", server_default=text("'queued'")
    )
    stage: Mapped[str | None] = mapped_column(String(24))
    stage_detail: Mapped[str | None] = mapped_column(String(240))
    progress: Mapped[float | None] = mapped_column(Float)
    outcome: Mapped[AssistOutcome | None] = mapped_column(String(24))
    provider_job_id: Mapped[str | None] = mapped_column(String(128))
    source_kind: Mapped[AssistSourceKind] = mapped_column(String(16))
    source_url: Mapped[str | None] = mapped_column(Text)
    source_posted_at: Mapped[datetime | None]
    source_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("sources.id", ondelete="SET NULL")
    )
    title: Mapped[str | None] = mapped_column(String(255))
    context: Mapped[str | None] = mapped_column(Text)
    search_area: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    clip_ranges: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    target_lat: Mapped[float | None] = mapped_column(Float)
    target_lng: Mapped[float | None] = mapped_column(Float)
    dedup_key: Mapped[str | None] = mapped_column(String(64))
    media_key: Mapped[str | None] = mapped_column(String(64))
    result_summary: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    steps: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    metrics: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    cost_usd: Mapped[float | None] = mapped_column(Float)
    result_osa_key: Mapped[str | None] = mapped_column(Text)
    proof_image_key: Mapped[str | None] = mapped_column(Text)
    thumbnail_key: Mapped[str | None] = mapped_column(Text)
    # Each file keeps its zero-based source_index even when earlier sources have no file.
    source_media: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    published_event_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("events.id", ondelete="SET NULL")
    )
    duration_s: Mapped[float | None] = mapped_column(Float)
    error_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[CreatedAt]
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    hidden_at: Mapped[datetime | None]

    user = relationship("User", foreign_keys=[user_id])

    __table_args__ = (
        literal_check("mode", AssistMode, "ck_assist_runs_mode_valid"),
        literal_check("status", AssistStatus, "ck_assist_runs_status_valid"),
        literal_check("outcome", AssistOutcome, "ck_assist_runs_outcome_valid", nullable=True),
        literal_check("source_kind", AssistSourceKind, "ck_assist_runs_source_kind_valid"),
        Index("ix_assist_runs_user_id_created_at", "user_id", "created_at"),
        Index("ix_assist_runs_status_created_at", "status", "created_at"),
        Index(
            "ix_assist_runs_dedup_key",
            "dedup_key",
            postgresql_where=text("dedup_key IS NOT NULL"),
        ),
        Index(
            "ix_assist_runs_media_key",
            "media_key",
            postgresql_where=text("media_key IS NOT NULL"),
        ),
        Index(
            "ix_assist_runs_source_url",
            "source_url",
            postgresql_where=text("source_url IS NOT NULL"),
        ),
    )

from __future__ import annotations

import math
import uuid
from datetime import datetime
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.assist_run import (
    AssistMode,
    AssistOutcome,
    AssistSourceKind,
    AssistSourceMediaKind,
    AssistStatus,
)
from app.models.event import LAT_MAX, LAT_MIN, LNG_MAX, LNG_MIN, TITLE_MAX_LENGTH
from app.models.source import MAX_CLIPS_PER_SOURCE
from app.schemas.source import ClipRange, validate_ordered_clips

ASSIST_CONTEXT_MAX_LENGTH = 3000
ASSIST_MAX_CLIP_RANGES = MAX_CLIPS_PER_SOURCE
ASSIST_MAX_MEDIA = 10
ASSIST_MAX_VIDEO_DURATION_S = 600
ASSIST_MIN_CLIP_DURATION_S = 0.05
ASSIST_MAX_LATITUDE = 85
AssistClipRange = ClipRange


def _check_finite(value: float, name: str) -> float:
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite")
    return value


class AssistCircleArea(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["circle"] = "circle"
    lat: float = Field(ge=LAT_MIN, le=LAT_MAX)
    lng: float = Field(ge=LNG_MIN, le=LNG_MAX)
    radius_m: float = Field(gt=0)

    @field_validator("lat", "lng", "radius_m")
    @classmethod
    def _finite(cls, value: float, info) -> float:
        return _check_finite(value, info.field_name)


class AssistPolygonArea(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["polygon"] = "polygon"
    coordinates: list[list[list[float]]]

    @field_validator("coordinates")
    @classmethod
    def _validate_rings(cls, rings: list[list[list[float]]]) -> list[list[list[float]]]:
        if not rings:
            raise ValueError("Polygon must contain at least one ring")
        for ring in rings:
            if len(ring) < 4:
                raise ValueError("Each polygon ring must contain at least 4 positions")
            for pos in ring:
                if len(pos) < 2:
                    raise ValueError("Each polygon position must be [lng, lat]")
                lng, lat = pos[0], pos[1]
                if not (math.isfinite(lng) and math.isfinite(lat)):
                    raise ValueError("Polygon coordinates must be finite")
                if not (LNG_MIN <= lng <= LNG_MAX and LAT_MIN <= lat <= LAT_MAX):
                    raise ValueError("Polygon coordinates out of range")
        return rings


AssistSearchArea = Annotated[AssistCircleArea | AssistPolygonArea, Field(discriminator="kind")]


class AssistTarget(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lat: float = Field(ge=LAT_MIN, le=LAT_MAX)
    lng: float = Field(ge=LNG_MIN, le=LNG_MAX)

    @field_validator("lat", "lng")
    @classmethod
    def _finite(cls, value: float, info) -> float:
        return _check_finite(value, info.field_name)


class AssistQuotaRead(BaseModel):
    geolocate_used: int
    geolocate_limit: int
    prove_used: int
    prove_limit: int
    has_active_run: bool
    budget_exhausted: bool = False
    resets_at: datetime


class AssistConfigRead(BaseModel):
    enabled: bool
    modes: list[AssistMode]
    quota: AssistQuotaRead | None = None


class AssistShotsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    upload_id: uuid.UUID | None = None
    run_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _one_video_source(self) -> Self:
        if (self.upload_id is None) == (self.run_id is None):
            raise ValueError("Provide exactly one of upload_id or run_id.")
        return self


class AssistShotRead(BaseModel):
    index: int = Field(ge=1)
    start_s: float = Field(ge=0)
    end_s: float = Field(gt=0)
    duration_s: float = Field(gt=0)
    thumbnail_url: str


class AssistShotsRead(BaseModel):
    duration_s: float = Field(ge=0)
    shots: list[AssistShotRead] = Field(default_factory=list)


class AssistRunCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: AssistMode
    upload_id: uuid.UUID | None = Field(
        default=None,
        description="File staged from an X, Telegram, TikTok or Facebook post link by `POST /uploads/from-link`.",
    )
    additional_upload_ids: list[uuid.UUID] = Field(
        default_factory=list,
        max_length=ASSIST_MAX_MEDIA - 1,
        description=(
            "Staged files that show the same place as the primary media. A run takes one video at most."
        ),
    )
    retry_from_run_id: uuid.UUID | None = Field(
        default=None, description="Previous run whose media the new run reuses."
    )
    retry_media_index: int | None = Field(
        default=None,
        ge=0,
        description="Zero-based index of a single file from the previous run to reuse.",
    )
    title: str | None = Field(default=None, max_length=TITLE_MAX_LENGTH)
    context: str | None = Field(default=None, max_length=ASSIST_CONTEXT_MAX_LENGTH)
    search_area: AssistSearchArea | None = None
    target: AssistTarget | None = None
    clip_ranges: list[AssistClipRange] | None = Field(
        default=None, min_length=1, max_length=ASSIST_MAX_CLIP_RANGES
    )

    @field_validator("clip_ranges")
    @classmethod
    def _ordered_clip_ranges(
        cls, ranges: list[AssistClipRange] | None
    ) -> list[AssistClipRange] | None:
        validated = validate_ordered_clips(ranges)
        if validated is None:
            return None
        total_duration_s = 0.0
        for item in validated:
            duration_s = item.end_s - item.start_s
            if duration_s < ASSIST_MIN_CLIP_DURATION_S - 1e-6:
                raise ValueError(
                    f"Each clip must be at least {ASSIST_MIN_CLIP_DURATION_S:.2f} seconds long."
                )
            total_duration_s += duration_s
        if total_duration_s > ASSIST_MAX_VIDEO_DURATION_S:
            raise ValueError(
                f"Total clip duration cannot exceed {ASSIST_MAX_VIDEO_DURATION_S} seconds."
            )
        return validated

    @model_validator(mode="after")
    def _one_media_input(self) -> Self:
        if (self.upload_id is None) == (self.retry_from_run_id is None):
            raise ValueError("Provide exactly one of upload_id or retry_from_run_id.")
        if self.retry_media_index is not None and self.retry_from_run_id is None:
            raise ValueError("retry_media_index requires retry_from_run_id.")
        return self


class AssistRunAuthorRead(BaseModel):
    username: str
    avatar_url: str | None = None


class AssistRelatedRunRead(BaseModel):
    id: uuid.UUID
    mode: AssistMode
    status: AssistStatus
    outcome: AssistOutcome | None = None
    author_username: str
    differences: list[str] = Field(default_factory=list)


class AssistPointRead(BaseModel):
    lat: float
    lng: float
    label: str | None = None
    confidence: str | None = None


class AssistLocationRead(BaseModel):
    lat: float
    lng: float
    radius_m: float | None = None
    confidence: str | None = None


class AssistAreaRead(BaseModel):
    lat: float
    lng: float
    radius_m: float


AssistCandidateStatus = Literal["lead", "inconclusive", "ruled_out"]


class AssistCandidateRead(BaseModel):
    lat: float
    lng: float
    label: str | None = None
    status: AssistCandidateStatus | None = None
    reason: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _coerce_legacy(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        out = dict(data)
        legacy_reason = out.pop("rejection_reason", None)
        if out.get("reason") is None and legacy_reason:
            out["reason"] = legacy_reason
        if out.get("status") is None and legacy_reason:
            out["status"] = "ruled_out"
        return out


class AssistIdentifiedShot(BaseModel):
    label: str
    media_index: int | None = Field(default=None, ge=0)
    start_s: float | None = Field(default=None, ge=0)
    end_s: float | None = Field(default=None, gt=0)


class AssistResultSummary(BaseModel):
    proof_retry_until: datetime | None = None
    location: AssistLocationRead | None = None
    camera: AssistPointRead | None = None
    landmarks: list[AssistPointRead] = Field(default_factory=list)
    proof_text: str | None = None
    text: str | None = None
    clues: list[str] = Field(default_factory=list)
    blocker: str | None = None
    next_check: str | None = None
    analyzed_clip: AssistClipRange | None = None
    shots: list[AssistIdentifiedShot] = Field(default_factory=list)
    area: AssistAreaRead | None = None
    candidates: list[AssistCandidateRead] = Field(default_factory=list)


class AssistStepRead(BaseModel):
    id: str
    stage: str | None = None
    label: str
    status: str
    started_at: datetime | None = None
    finished_at: datetime | None = None
    duration_s: float | None = None
    detail: str | None = None
    metrics: dict[str, Any] = Field(default_factory=dict)


class AssistMetricsRead(BaseModel):
    engine_version: str | None = None
    imagery_layers: list[str] = Field(default_factory=list)
    tool_calls: int | None = None
    landmarks_matched: int | None = None
    accuracy_m: float | None = None
    camera_heading_deg: float | None = None


class AssistDraftCreateRead(BaseModel):
    event_id: uuid.UUID


class AssistRunMediaRead(BaseModel):
    url: str
    kind: AssistSourceMediaKind
    source_index: int | None = None
    source_url: str | None = Field(
        default=None, description="Overrides the run's source URL for this file."
    )


class AssistRunListItem(BaseModel):
    has_unverified_location: bool = False
    id: uuid.UUID
    mode: AssistMode
    status: AssistStatus
    outcome: AssistOutcome | None = None
    title: str | None = None
    source_kind: AssistSourceKind
    source_url: str | None = None
    thumbnail_url: str | None = None
    proof_image_url: str | None = None
    source_media: list[AssistRunMediaRead] = Field(default_factory=list)
    author: AssistRunAuthorRead
    published_event_id: uuid.UUID | None = None
    duration_s: float | None = None
    created_at: datetime
    finished_at: datetime | None = None


class FeedAssistRead(AssistRunListItem):
    type: Literal["assist"] = "assist"
    is_graphic: bool
    feed_at: datetime


class AssistRunRead(AssistRunListItem):
    stage: str | None = None
    stage_detail: str | None = None
    progress: float | None = None
    source_id: uuid.UUID | None = None
    source_posted_at: datetime | None = None
    context: str | None = None
    search_area: AssistSearchArea | None = None
    clip_ranges: list[AssistClipRange] | None = Field(
        default=None,
        description="Selected clips of the video. Null when the run uses the full video.",
    )
    target_lat: float | None = None
    target_lng: float | None = None
    result_summary: AssistResultSummary | None = None
    steps: list[AssistStepRead] = Field(default_factory=list)
    metrics: AssistMetricsRead | None = None
    has_osa_archive: bool = False
    can_cancel: bool = False
    error_message: str | None = None
    started_at: datetime | None = None
    # Set while an admin withholds the run; only an admin reads a withheld run.
    hidden_at: datetime | None = None
    # Populated on creation when an active or verified run already exists on the same source.
    related_run: AssistRelatedRunRead | None = None

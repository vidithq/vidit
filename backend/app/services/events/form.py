"""The event form every write verb takes, and the steps they share: check it, write it, commit."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from typing import Any

from geoalchemy2.elements import WKBElement
from sqlalchemy.orm import Session

from app.models.conflict import Conflict
from app.models.event import Event, OsaConfidence
from app.models.tag import Tag
from app.models.user import User
from app.schemas.media import ProofMediaCreate
from app.schemas.osa import (
    EventProofPointCreate,
    EventTimeCreate,
    LocationFootprint,
    OsaOrigin,
    OsaWithdrawn,
)
from app.schemas.source import SourceCreate
from app.services import uploads, versions
from app.services.evidence_intake import attach_evidence_and_commit

from .coordinates import footprint_shape
from .osa import (
    PlannedEventTime,
    PlannedProofPoint,
    apply_event_times,
    apply_proof_points,
    plan_event_times,
    plan_proof_points,
    validate_event_osa_id,
)
from .rules import (
    _require_conflict,
    _require_proof_image,
    _resolve_conflicts,
    _resolve_tags,
    _sanitize_proof,
)
from .sources import PlannedSource, apply_sources, check_publish_floor, plan_sources, planned_floor


@dataclass(frozen=True)
class EventForm:
    """The fields every event write posts, parsed."""

    title: str
    proof_data: str | None
    occurred_date: date | None
    occurred_time: time | None
    tag_ids: list[uuid.UUID]
    conflict_ids: list[uuid.UUID]
    sources: list[SourceCreate]
    proof_media: list[ProofMediaCreate] = field(default_factory=list)
    location_confidence: OsaConfidence | None = None
    location_radius_m: float | None = None
    location_footprint: LocationFootprint | None = None
    times: list[EventTimeCreate] | None = None
    proof_points: list[EventProofPointCreate] | None = None
    topics: list[str] = field(default_factory=list)
    license: str | None = None
    origin: OsaOrigin | None = None
    withdrawn: OsaWithdrawn | None = None
    osa_id: uuid.UUID | None = None
    fields_set: frozenset[str] = field(default_factory=frozenset)


@dataclass(frozen=True)
class PreparedForm:
    proof: str | None
    tags: list[Tag]
    conflicts: list[Conflict]
    sources: list[PlannedSource]
    occurred_date: date | None
    occurred_time: time | None
    times: list[PlannedEventTime]
    proof_points: list[PlannedProofPoint]
    location_confidence: OsaConfidence | None
    location_radius_m: float | None
    location_footprint: WKBElement | None
    location_footprint_geojson: dict[str, Any] | None
    topics: list[str]
    license: str | None
    origin_tool: str | None
    origin_url: str | None
    withdrawn_at: datetime | None
    withdrawn_reason: str | None
    osa_id: uuid.UUID | None
    proof_media: list[ProofMediaCreate] = field(default_factory=list)


def prepare_form(
    db: Session, form: EventForm, *, geo: Event | None, uploader: User, publication: bool
) -> PreparedForm:
    """Run every check of ``form`` before anything is written, ``geo`` being the event it
    replaces (None on a create).

    ``publication`` adds the floors a publish holds: a proof image, in the posted proof or else
    the stored one, and a conflict.
    """
    fields = form.fields_set
    proof = _sanitize_proof(form.proof_data)
    if publication:
        _require_proof_image(proof if proof is not None or geo is None else geo.proof)
    tags = _resolve_tags(db, form.tag_ids)
    conflicts = _resolve_conflicts(db, form.conflict_ids)
    if publication:
        _require_conflict(conflicts)

    location_confidence = (
        form.location_confidence
        if geo is None or "location_confidence" in fields
        else geo.location_confidence
    )
    location_radius_m = (
        form.location_radius_m
        if geo is None or "location_radius_m" in fields
        else geo.location_radius_m
    )
    if geo is None or "location_footprint" in fields:
        footprint_wkb = footprint_shape(form.location_footprint)
        footprint_json = versions.footprint_geojson(footprint_wkb)
    else:
        footprint_wkb = geo.location_footprint
        footprint_json = versions.footprint_geojson(geo.location_footprint)

    topics = list(form.topics) if geo is None or "topics" in fields else list(geo.topics)
    event_license = form.license if geo is None or "license" in fields else geo.license
    if geo is None or "origin" in fields:
        origin_tool = form.origin.tool if form.origin is not None else None
        origin_url = form.origin.url if form.origin is not None else None
    else:
        origin_tool = geo.origin_tool
        origin_url = geo.origin_url

    if geo is None or "withdrawn" in fields:
        withdrawn_at = form.withdrawn.at.astimezone(UTC) if form.withdrawn is not None else None
        withdrawn_reason = form.withdrawn.reason if form.withdrawn is not None else None
    else:
        withdrawn_at = geo.withdrawn_at
        withdrawn_reason = geo.withdrawn_reason

    osa_id = form.osa_id if geo is None or "osa_id" in fields else geo.osa_id
    validate_event_osa_id(
        db,
        owner_id=uploader.id,
        osa_id=osa_id,
        exclude_event_id=geo.id if geo is not None else None,
    )

    planned = plan_sources(db, geo=geo, specs=form.sources, uploader=uploader)
    check_publish_floor(planned_floor(planned))

    occurred_date, occurred_time, planned_times = plan_event_times(
        geo,
        occurred_date=form.occurred_date,
        occurred_time=form.occurred_time,
        times=form.times,
        times_set="times" in fields,
        planned_sources=planned,
    )
    planned_points, synced_sources = plan_proof_points(
        geo,
        proof_points=form.proof_points,
        proof_points_set="proof_points" in fields,
        planned_sources=planned,
    )

    return PreparedForm(
        proof=proof,
        tags=tags,
        conflicts=conflicts,
        sources=synced_sources,
        occurred_date=occurred_date,
        occurred_time=occurred_time,
        times=planned_times,
        proof_points=planned_points,
        location_confidence=location_confidence,
        location_radius_m=location_radius_m,
        location_footprint=footprint_wkb,
        location_footprint_geojson=footprint_json,
        topics=topics,
        license=event_license,
        origin_tool=origin_tool,
        origin_url=origin_url,
        withdrawn_at=withdrawn_at,
        withdrawn_reason=withdrawn_reason,
        osa_id=osa_id,
        proof_media=list(form.proof_media),
    )


def write_form(
    db: Session,
    geo: Event,
    form: EventForm,
    prepared: PreparedForm,
    coords: WKBElement | None,
) -> None:
    # The collection assignments lazy-load, which would flush a half-edited row.
    with db.no_autoflush:
        geo.title = form.title
        geo.coords = coords
        geo.location_confidence = prepared.location_confidence
        geo.location_radius_m = prepared.location_radius_m
        geo.location_footprint = prepared.location_footprint
        geo.occurred_date = prepared.occurred_date
        geo.occurred_time = prepared.occurred_time
        geo.topics = prepared.topics
        geo.license = prepared.license
        geo.origin_tool = prepared.origin_tool
        geo.origin_url = prepared.origin_url
        geo.withdrawn_at = prepared.withdrawn_at
        geo.withdrawn_reason = prepared.withdrawn_reason
        geo.osa_id = prepared.osa_id
        geo.tags = prepared.tags
        geo.conflicts = prepared.conflicts


def commit_form(
    db: Session,
    geo: Event,
    prepared: PreparedForm,
    *,
    uploader: User,
    sweep_context: str,
) -> Event:
    """Write sources, times, and proof points onto ``geo``, promote proof images, and commit."""
    removed, applied_sources = apply_sources(db, geo, prepared.sources)
    apply_event_times(db, geo, prepared.times, applied_sources)
    apply_proof_points(db, geo, prepared.proof_points, applied_sources)
    attach_evidence_and_commit(
        db,
        event=geo,
        proof_html=prepared.proof,
        take_proof_uploads=lambda keys: uploads.take_proof_uploads(
            db, uploader=uploader, storage_keys=keys
        ),
        sweep_context=sweep_context,
        removed=removed,
        proof_media=prepared.proof_media,
    )
    db.refresh(geo)
    return geo

"""OSA 0.3.0 event planning, persistence, and sync helpers.

Keeps ``events.occurred_date`` / ``occurred_time`` synced with the primary ``occurred`` row in
``event_times``, and keeps ``sources.capture_position`` synced with ``camera`` rows in
``event_proof_points``.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from datetime import date, time
from typing import Any

from geoalchemy2.shape import from_shape
from shapely.geometry import Point
from sqlalchemy.orm import Session

from app.models.event import (
    Event,
    EventProofPoint,
    EventTime,
    OsaConfidence,
    ProofPointRole,
    TimeRole,
)
from app.models.source import Source
from app.schemas.osa import (
    EventProofPointCreate,
    EventTimeCreate,
    extract_occurred_date_time,
    time_value_from_occurred,
)
from app.schemas.source import CoordsCreate
from app.services import versions

from .errors import DuplicateOsaIdError, SourceNotFoundError
from .sources import PlannedSource


@dataclass(frozen=True)
class PlannedEventTime:
    value: str
    role: TimeRole
    source_index: int | None
    confidence: OsaConfidence | None
    osa_extensions: dict[str, Any]


@dataclass(frozen=True)
class PlannedProofPoint:
    lat: float
    lng: float
    role: ProofPointRole
    label: str | None
    source_index: int | None
    confidence: OsaConfidence | None
    osa_extensions: dict[str, Any]


def validate_event_osa_id(
    db: Session,
    *,
    owner_id: uuid.UUID,
    osa_id: uuid.UUID | None,
    exclude_event_id: uuid.UUID | None = None,
) -> None:
    """Reject a duplicate ``osa_id`` on another event owned by ``owner_id``."""
    if osa_id is None:
        return
    query = db.query(Event.id).filter(Event.owner_id == owner_id, Event.osa_id == osa_id)
    if exclude_event_id is not None:
        query = query.filter(Event.id != exclude_event_id)
    if query.first() is not None:
        raise DuplicateOsaIdError(f"Another event already uses osa_id {osa_id}")


def _resolve_source_index(
    planned_sources: list[PlannedSource],
    *,
    source_id: uuid.UUID | None,
    source_index: int | None,
) -> int | None:
    if source_index is not None:
        if source_index < 0 or source_index >= len(planned_sources):
            raise SourceNotFoundError(
                f"source_index {source_index} does not name a source on this event"
            )
        return source_index
    if source_id is not None:
        for index, planned in enumerate(planned_sources):
            if planned.stored is not None and planned.stored.id == source_id:
                return index
            spec_osa = (
                planned.spec.osa_id
                if "osa_id" in planned.spec.model_fields_set
                else (planned.stored.osa_id if planned.stored is not None else None)
            )
            if spec_osa is not None and spec_osa == source_id:
                return index
        raise SourceNotFoundError(f"No source {source_id} on this event")
    return None


def plan_event_times(
    geo: Event | None,
    *,
    occurred_date: date | None,
    occurred_time: time | None,
    times: list[EventTimeCreate] | None,
    times_set: bool,
    planned_sources: list[PlannedSource],
) -> tuple[date | None, time | None, list[PlannedEventTime]]:
    """Compute effective ``(occurred_date, occurred_time, event_times)`` for an event write."""
    if times_set and times is not None:
        planned = [
            PlannedEventTime(
                value=entry.value,
                role=entry.role,
                source_index=_resolve_source_index(
                    planned_sources,
                    source_id=entry.source_id,
                    source_index=entry.source_index,
                ),
                confidence=entry.confidence,
                osa_extensions={},
            )
            for entry in times
        ]
        first_occurred = next((entry for entry in planned if entry.role == "occurred"), None)
        if first_occurred is not None:
            proj_date, proj_time = extract_occurred_date_time(first_occurred.value)
        else:
            proj_date, proj_time = None, None
        return proj_date, proj_time, planned

    stored_id_to_index = {
        planned.stored.id: index
        for index, planned in enumerate(planned_sources)
        if planned.stored is not None
    }
    surviving: list[PlannedEventTime] = []
    if geo is not None:
        for existing in geo.times:
            if existing.source_id is not None and existing.source_id not in stored_id_to_index:
                continue
            surviving.append(
                PlannedEventTime(
                    value=existing.value,
                    role=existing.role,
                    source_index=(
                        stored_id_to_index[existing.source_id]
                        if existing.source_id is not None
                        else None
                    ),
                    confidence=existing.confidence,
                    osa_extensions=dict(existing.osa_extensions or {}),
                )
            )

    first_occ_index = next(
        (idx for idx, entry in enumerate(surviving) if entry.role == "occurred"), None
    )
    unchanged = (
        geo is not None
        and geo.occurred_date == occurred_date
        and geo.occurred_time == occurred_time
    )
    formatted = time_value_from_occurred(occurred_date, occurred_time)
    if not (unchanged and (first_occ_index is not None or formatted is None)):
        if formatted is not None:
            if first_occ_index is not None:
                surviving[first_occ_index] = replace(surviving[first_occ_index], value=formatted)
            else:
                surviving.insert(
                    0,
                    PlannedEventTime(
                        value=formatted,
                        role="occurred",
                        source_index=None,
                        confidence=None,
                        osa_extensions={},
                    ),
                )
        elif first_occ_index is not None:
            surviving.pop(first_occ_index)

    return occurred_date, occurred_time, surviving


def plan_proof_points(
    geo: Event | None,
    *,
    proof_points: list[EventProofPointCreate] | None,
    proof_points_set: bool,
    planned_sources: list[PlannedSource],
) -> tuple[list[PlannedProofPoint], list[PlannedSource]]:
    """Plan ``event_proof_points`` and keep ``PlannedSource.capture_position`` in sync."""
    if proof_points_set and proof_points is not None:
        planned = [
            PlannedProofPoint(
                lat=entry.lat,
                lng=entry.lng,
                role=entry.role,
                label=entry.label,
                source_index=_resolve_source_index(
                    planned_sources,
                    source_id=entry.source_id,
                    source_index=entry.source_index,
                ),
                confidence=entry.confidence,
                osa_extensions={},
            )
            for entry in proof_points
        ]
        camera_by_source: dict[int, PlannedProofPoint] = {}
        for point in planned:
            if point.role == "camera" and point.source_index is not None:
                camera_by_source.setdefault(point.source_index, point)
        for index, source in enumerate(planned_sources):
            if index not in camera_by_source and source.spec.capture_position is not None:
                pos = source.spec.capture_position
                extra = PlannedProofPoint(
                    lat=pos.lat,
                    lng=pos.lng,
                    role="camera",
                    label=None,
                    source_index=index,
                    confidence=None,
                    osa_extensions={},
                )
                planned.append(extra)
                camera_by_source[index] = extra
        synced_sources = _sync_planned_captures(planned_sources, camera_by_source)
        return planned, synced_sources

    stored_id_to_index = {
        planned.stored.id: index
        for index, planned in enumerate(planned_sources)
        if planned.stored is not None
    }
    planned = []
    handled_cameras: set[int] = set()
    if geo is not None:
        for existing in geo.proof_points:
            if existing.source_id is not None and existing.source_id not in stored_id_to_index:
                continue
            src_index = (
                stored_id_to_index[existing.source_id] if existing.source_id is not None else None
            )
            if existing.role == "camera":
                if src_index is None:
                    continue
                capture_pos = planned_sources[src_index].spec.capture_position
                if capture_pos is None:
                    continue
                if src_index in handled_cameras:
                    continue
                handled_cameras.add(src_index)
                planned.append(
                    PlannedProofPoint(
                        lat=capture_pos.lat,
                        lng=capture_pos.lng,
                        role="camera",
                        label=existing.label,
                        source_index=src_index,
                        confidence=existing.confidence,
                        osa_extensions=dict(existing.osa_extensions or {}),
                    )
                )
            else:
                shape = versions.point_shape(existing.coords)
                assert shape is not None
                planned.append(
                    PlannedProofPoint(
                        lat=shape["lat"],
                        lng=shape["lng"],
                        role=existing.role,
                        label=existing.label,
                        source_index=src_index,
                        confidence=existing.confidence,
                        osa_extensions=dict(existing.osa_extensions or {}),
                    )
                )

    for index, source in enumerate(planned_sources):
        if source.spec.capture_position is not None and index not in handled_cameras:
            pos = source.spec.capture_position
            planned.append(
                PlannedProofPoint(
                    lat=pos.lat,
                    lng=pos.lng,
                    role="camera",
                    label=None,
                    source_index=index,
                    confidence=None,
                    osa_extensions={},
                )
            )
            handled_cameras.add(index)

    return planned, planned_sources


def _sync_planned_captures(
    planned_sources: list[PlannedSource],
    camera_by_source: dict[int, PlannedProofPoint],
) -> list[PlannedSource]:
    synced: list[PlannedSource] = []
    for index, planned in enumerate(planned_sources):
        camera = camera_by_source.get(index)
        if camera is None:
            synced.append(planned)
        else:
            coords_wkb = from_shape(Point(camera.lng, camera.lat), srid=4326)
            spec_copy = planned.spec.model_copy(
                update={"capture_position": CoordsCreate(lat=camera.lat, lng=camera.lng)}
            )
            synced.append(replace(planned, spec=spec_copy, capture_position=coords_wkb))
    return synced


def apply_event_times(
    db: Session,
    geo: Event,
    planned_times: list[PlannedEventTime],
    applied_sources: list[Source],
) -> None:
    """Replace ``geo.times`` with ``planned_times`` using the flushed source UUIDs."""
    with db.no_autoflush:
        geo.times.clear()
    db.flush()
    with db.no_autoflush:
        for position, entry in enumerate(planned_times):
            source_id = (
                applied_sources[entry.source_index].id if entry.source_index is not None else None
            )
            geo.times.append(
                EventTime(
                    event_id=geo.id,
                    value=entry.value,
                    role=entry.role,
                    source_id=source_id,
                    confidence=entry.confidence,
                    position=position,
                    osa_extensions=dict(entry.osa_extensions),
                )
            )
    db.flush()


def apply_proof_points(
    db: Session,
    geo: Event,
    planned_points: list[PlannedProofPoint],
    applied_sources: list[Source],
) -> None:
    """Replace ``geo.proof_points`` with ``planned_points`` and sync ``capture_position``."""
    with db.no_autoflush:
        geo.proof_points.clear()
    db.flush()
    camera_by_source_id: dict[uuid.UUID, Any] = {}
    with db.no_autoflush:
        for position, entry in enumerate(planned_points):
            source_id = (
                applied_sources[entry.source_index].id if entry.source_index is not None else None
            )
            point_wkb = from_shape(Point(entry.lng, entry.lat), srid=4326)
            if entry.role == "camera" and source_id is not None:
                camera_by_source_id.setdefault(source_id, point_wkb)
            geo.proof_points.append(
                EventProofPoint(
                    event_id=geo.id,
                    coords=point_wkb,
                    role=entry.role,
                    label=entry.label,
                    source_id=source_id,
                    confidence=entry.confidence,
                    position=position,
                    osa_extensions=dict(entry.osa_extensions),
                )
            )
        for source in applied_sources:
            source.capture_position = camera_by_source_id.get(source.id)
    db.flush()


def sync_primary_occurred_time(geo: Event) -> None:
    """Sync the primary ``occurred`` row in ``geo.times`` from ``occurred_date`` / ``time``."""
    formatted = time_value_from_occurred(geo.occurred_date, geo.occurred_time)
    first_occ = next((entry for entry in geo.times if entry.role == "occurred"), None)
    if formatted is None:
        if first_occ is not None:
            geo.times.remove(first_occ)
    elif first_occ is not None:
        first_occ.value = formatted
    else:
        for entry in geo.times:
            entry.position += 1
        geo.times.insert(0, EventTime(value=formatted, role="occurred", position=0))


def planned_time_entries(
    planned_times: list[PlannedEventTime], planned_sources: list[PlannedSource]
) -> list[dict[str, Any]]:
    """Format planned times like ``versions.time_entries`` for the no-change check."""
    entries: list[dict[str, Any]] = []
    for entry in planned_times:
        source_ref: str | None = None
        if entry.source_index is not None:
            stored = planned_sources[entry.source_index].stored
            source_ref = str(stored.id) if stored is not None else f"new:{entry.source_index}"
        entries.append(
            {
                "value": entry.value,
                "role": entry.role,
                "source_id": source_ref,
                "confidence": entry.confidence,
            }
        )
    return entries


def planned_proof_point_entries(
    planned_points: list[PlannedProofPoint], planned_sources: list[PlannedSource]
) -> list[dict[str, Any]]:
    """Format planned proof points like ``versions.proof_point_entries`` for no-change checks."""
    entries: list[dict[str, Any]] = []
    for entry in planned_points:
        source_ref: str | None = None
        if entry.source_index is not None:
            stored = planned_sources[entry.source_index].stored
            source_ref = str(stored.id) if stored is not None else f"new:{entry.source_index}"
        entries.append(
            {
                "lat": entry.lat,
                "lng": entry.lng,
                "role": entry.role,
                "label": entry.label,
                "source_id": source_ref,
                "confidence": entry.confidence,
            }
        )
    return entries

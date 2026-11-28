"""Helpers the events sub-routers share, kept here so none imports another."""

import uuid
from typing import Any

from fastapi import HTTPException
from sqlalchemy import ColumnElement
from sqlalchemy.orm import Session, joinedload, selectinload

from app.models.event import Event, EventVersion
from app.models.source import EventSource, Source
from app.models.user import User
from app.schemas.event import (
    EventList,
    EventRead,
    EventVersionRead,
    EventWriteBase,
)
from app.schemas.osa import (
    EventProofPointRead,
    EventTimeRead,
    FootprintMultiPolygon,
    FootprintPolygon,
    LocationFootprint,
    OsaOrigin,
    OsaWithdrawn,
)
from app.services.event_filters import visible_events
from app.services.events.form import EventForm
from app.services.events.sources import build_source_read
from app.services.geolocator_credit import (
    CREDIT_LOAD,
    live_geolocators,
)
from app.services.thumbnails import thumbnail_loads, thumbnail_media
from app.services.versions import footprint_geojson, point_shape

# Every relationship ``build_source_read`` reads, for a query that serves sources.
SOURCE_LOAD = (
    selectinload(Event.event_sources)
    .joinedload(EventSource.source)
    .options(selectinload(Source.links), selectinload(Source.tags), selectinload(Source.media))
)

# Every relationship ``build_event_read`` reads: the event page and the detection queue. A
# paged query may take it, since ``joinedload`` covers the many-to-one owner and requested_by
# only and every set is a ``selectinload``, which never row-multiplies against ``LIMIT``.
DETAIL_LOADS = (
    joinedload(Event.owner),
    joinedload(Event.requested_by),
    *thumbnail_loads(),
    selectinload(Event.tags),
    selectinload(Event.conflicts),
    CREDIT_LOAD,
    SOURCE_LOAD,
    selectinload(Event.detection),
    selectinload(Event.times),
    selectinload(Event.proof_points),
)


def event_form_from(body: EventWriteBase) -> EventForm:
    """Convert a validated JSON write body into the service layer's :class:`EventForm`."""
    return EventForm(
        title=body.title,
        proof_data=body.proof,
        tag_ids=body.tag_ids,
        conflict_ids=body.conflict_ids,
        occurred_date=body.occurred_date,
        occurred_time=body.occurred_time,
        sources=body.sources,
        proof_media=body.proof_media,
        location_confidence=body.location_confidence,
        location_radius_m=body.location_radius_m,
        location_footprint=body.location_footprint,
        times=body.times,
        proof_points=body.proof_points,
        topics=body.topics,
        license=body.license,
        origin=body.origin,
        withdrawn=body.withdrawn,
        osa_id=body.osa_id,
        fields_set=frozenset(body.model_fields_set),
    )


def _or_404(geo: Event | None) -> Event:
    if geo is None:
        raise HTTPException(status_code=404, detail="Event not found")
    return geo


def readable_events(current_user: User | None) -> tuple[ColumnElement[bool], ...]:
    """The rows ``GET /{id}`` serves: a withheld (``hidden_at``) row only to an admin, who must
    read what was taken down to judge the report."""
    if current_user is not None and current_user.is_admin:
        return (Event.deleted_at.is_(None),)
    return visible_events()


def resolve_live_event(db: Session, event_id: uuid.UUID) -> Event:
    """Fetch a live event by id, or 404.

    A withheld row reads as 404: a takedown freezes the event for its owner too, until the
    admin moderation endpoint lifts it. Resolved in the handler, not as a dependency, so the
    rate limit counts a request for an unknown id.
    """
    return _or_404(db.query(Event).filter(Event.id == event_id, *visible_events()).first())


def resolve_readable_event(db: Session, event_id: uuid.UUID, current_user: User | None) -> Event:
    """The event a history or approvals read may serve, with the visibility of ``GET /{id}``."""
    return _or_404(
        db.query(Event).filter(Event.id == event_id, *readable_events(current_user)).first()
    )


def _card_fields(geo: Event) -> dict[str, Any]:
    """The fields ``EventRead`` and ``EventList`` share."""
    return {
        "id": geo.id,
        "title": geo.title,
        "coords": point_shape(geo.coords),
        "occurred_date": geo.occurred_date,
        "is_graphic": geo.is_graphic,
        "status": geo.status,
        "before_closed_status": geo.before_closed_status,
        "owner": geo.owner,
        "geolocators": live_geolocators(geo),
        "tags": geo.tags,
        "conflicts": geo.conflicts,
    }


def build_event_list(geo: Event) -> EventList:
    """The caller eager-loads ``CREDIT_LOAD``."""
    return EventList(**_card_fields(geo), requested_at=geo.requested_at, media=thumbnail_media(geo))


def build_version_read(row: EventVersion) -> EventVersionRead:
    """A soft-deleted editor is dropped, as :func:`build_event_read` does for requesters and
    geolocators."""
    editor = row.edited_by
    return EventVersionRead(
        id=row.id,
        version_no=row.version_no,
        edited_by=editor if editor is not None and editor.deleted_at is None else None,
        note=row.note,
        created_at=row.created_at,
        snapshot=row.snapshot,
        redacted=row.redacted_at is not None,
    )


def _footprint_read(value: Any) -> LocationFootprint | None:
    raw = footprint_geojson(value)
    if raw is None:
        return None
    if raw["type"] == "Polygon":
        return FootprintPolygon.model_validate(raw)
    return FootprintMultiPolygon.model_validate(raw)


def _proof_point_reads(geo: Event) -> list[EventProofPointRead]:
    reads: list[EventProofPointRead] = []
    for entry in geo.proof_points:
        shape = point_shape(entry.coords)
        assert shape is not None
        reads.append(
            EventProofPointRead(
                id=entry.id,
                lat=shape["lat"],
                lng=shape["lng"],
                role=entry.role,
                label=entry.label,
                source_id=entry.source_id,
                confidence=entry.confidence,
            )
        )
    return reads


def build_event_read(geo: Event) -> EventRead:
    """Callers eager-load ``requested_by``,
    ``geolocators`` and their users, and the sources (``SOURCE_LOAD``).
    ``thumbnail`` may be a proof image on an event without a source file;
    callers wanting it there eager-load ``Event.media``.
    """
    origin = (
        OsaOrigin(tool=geo.origin_tool, url=geo.origin_url) if geo.origin_tool is not None else None
    )
    withdrawn = (
        OsaWithdrawn(at=geo.withdrawn_at, reason=geo.withdrawn_reason)
        if geo.withdrawn_at is not None and geo.withdrawn_reason is not None
        else None
    )
    return EventRead(
        **_card_fields(geo),
        location_confidence=geo.location_confidence,
        location_radius_m=geo.location_radius_m,
        location_footprint=_footprint_read(geo.location_footprint),
        sources=[build_source_read(es.source, role=es.role) for es in geo.event_sources],
        proof=geo.proof,
        occurred_time=geo.occurred_time,
        times=[EventTimeRead.model_validate(entry) for entry in geo.times],
        proof_points=_proof_point_reads(geo),
        topics=list(geo.topics),
        license=geo.license,
        origin=origin,
        withdrawn=withdrawn,
        osa_id=geo.osa_id,
        created_at=geo.created_at,
        geolocated_at=geo.geolocated_at,
        closed_at=geo.closed_at,
        hidden_at=geo.hidden_at,
        version_no=geo.version_no,
        close_reason=geo.close_reason,
        detected_from_url=geo.detection.from_url if geo.detection is not None else None,
        detected_via=geo.detection.via if geo.detection is not None else None,
        # Null a soft-deleted requester: a banned account must not surface on a
        # live event owned by someone else (the owner's soft-delete hides their
        # events; the requester's does not).
        requested_by=(
            geo.requested_by
            if geo.requested_by is not None and geo.requested_by.deleted_at is None
            else None
        ),
        thumbnail=thumbnail_media(geo),
    )

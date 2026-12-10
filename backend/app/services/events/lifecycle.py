"""Event lifecycle orchestration: create, file version/publish, close."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import cast

from geoalchemy2.shape import from_shape
from shapely.geometry import Point
from sqlalchemy.orm import Session

from app.cache import points_cache
from app.errors import EventNotFoundError
from app.models.event import (
    ORIGIN_MANUAL,
    ORIGIN_X_ARCHIVE,
    ORIGIN_X_BOT,
    STATUS_CLOSED,
    STATUS_DRAFT,
    STATUS_GEOLOCATED,
    BeforeClosedStatus,
    DetectedVia,
    Event,
    EventDetection,
    EventGeolocator,
    EventOrigin,
)
from app.models.user import User
from app.schemas.event import EventClosePreviewRead, EventWriteBase
from app.services import geolocator_credit, versions
from app.services.event_filters import visible_events
from app.services.evidence_intake import StoredObject, sweep_unreferenced
from app.services.permissions import ensure_owner
from app.services.row_locks import lock_live_event

from .coordinates import validate_coordinates
from .errors import EventStateError, NothingChangedError, VersionMismatchError
from .form import commit_form, prepare_form, write_form
from .queries import SOURCE_LOAD, reload_event_detail
from .sources import (
    classify_event_sources,
    comparable,
    delete_orphan_sources,
    shown_event_sources,
)

# The states ``publish_version`` accepts. ``draft`` is version 0 and leaves it published.
_WRITABLE = (STATUS_DRAFT, STATUS_GEOLOCATED)


@dataclass(frozen=True)
class ImportProvenance:
    """Where a machine-written row came from: the post, its thread, the entry."""

    tweet_id: int | None
    url: str
    thread_tweet_ids: list[int]
    via: DetectedVia
    post_at: datetime | None


def origin_for_via(via: DetectedVia) -> EventOrigin:
    """Map an X ingest entry to its ``Event.origin`` value."""
    return ORIGIN_X_ARCHIVE if via == "archive" else ORIGIN_X_BOT


def stamp_provenance(row: Event, provenance: ImportProvenance) -> None:
    """Attach the ``event_detections`` row and origin to a machine-written ``row`` once at creation."""
    row.origin = origin_for_via(provenance.via)
    row.detection = EventDetection(
        via=provenance.via,
        from_url=provenance.url,
        from_post_id=provenance.tweet_id,
        thread_post_ids=provenance.thread_tweet_ids or None,
        post_at=provenance.post_at,
    )


def credit_geolocator(db: Session, geo: Event, user: User) -> None:
    """Make ``user`` the owner and credit them as geolocator.

    Upholds "a ``geolocated`` event's ``owner_id`` is among its ``event_geolocators``"
    (the basis of the GDPR-erasure floor in ``admin.hard_delete_user``).
    """
    geo.owner_id = user.id
    db.flush()
    credit = db.get(EventGeolocator, (geo.id, user.id))
    if credit is None:
        credit = EventGeolocator(event_id=geo.id, user_id=user.id)
        db.add(credit)
    credit.state = "active"
    credit.joined_at = datetime.now(UTC)


def create_with_evidence(
    db: Session,
    *,
    current_user: User,
    form: EventWriteBase,
    lat: float,
    lng: float,
    geolocator_invites: Sequence[str] = (),
) -> Event:
    """Create a ``geolocated`` event with its evidence under the full floor."""
    validate_coordinates(lat, lng)
    prepared = prepare_form(db, form, geo=None, uploader=current_user)

    # ``proof`` lands via the intake below; the model default covers NOT NULL until then.
    geo = Event(
        owner_id=current_user.id,
        geolocated_at=datetime.now(UTC),
        origin=ORIGIN_MANUAL,
    )
    write_form(db, geo, form, prepared, from_shape(Point(lng, lat), srid=4326))
    db.add(geo)
    db.flush()
    credit_geolocator(db, geo, current_user)
    geolocator_credit.invite_on_publish(db, geo=geo, usernames=geolocator_invites)
    reloaded = commit_form(
        db,
        geo,
        prepared,
        uploader=current_user,
        sweep_context="event create rollback",
        note=form.note,
    )
    points_cache.invalidate()
    return reloaded


def publish_version(
    db: Session,
    *,
    event_id: uuid.UUID,
    current_user: User,
    form: EventWriteBase,
    lat: float,
    lng: float,
    note: str | None = None,
    expected_version: int | None = None,
    geolocator_invites: Sequence[str] = (),
) -> Event:
    """Write the posted form onto the event and file the state it supersedes as a version."""
    geo = lock_live_event(db, event_id)
    if geo.status not in _WRITABLE:
        raise EventStateError("Only a draft or a geolocated event can be edited")
    if expected_version is not None and expected_version != geo.version_no:
        raise VersionMismatchError(
            f"This event is at version {geo.version_no}; reload it before saving"
        )
    publishing = geo.status == STATUS_DRAFT
    if geolocator_invites and not publishing:
        raise EventStateError(
            "A published event invites its geolocators through its geolocator invitations"
        )
    ensure_owner(geo, current_user)

    validate_coordinates(lat, lng)
    prepared = prepare_form(db, form, geo=geo, uploader=current_user)
    proof = prepared.proof if prepared.proof is not None else geo.proof

    proposed = {
        "title": form.title,
        "coords": {"lat": lat, "lng": lng},
        "occurred_date": (
            form.occurred_date.isoformat() if form.occurred_date is not None else None
        ),
        "occurred_time": (
            form.occurred_time.isoformat() if form.occurred_time is not None else None
        ),
        "tags": versions.tag_entries(prepared.tags),
        "conflicts": versions.conflict_entries(prepared.conflicts),
        "proof": proof,
    }
    current_snapshot = versions.build_snapshot(geo)
    planned = prepared.sources
    fields_move = (
        publishing
        or not versions.matches_current(current_snapshot, proposed)
        or comparable(geo.event_sources, archives=False) != comparable(planned, archives=False)
    )
    copies_move = comparable(geo.event_sources, archives=True) != comparable(planned, archives=True)
    if not fields_move and not copies_move:
        raise NothingChangedError(f"Nothing changed since version {geo.version_no}.")

    effective_note = note if note is not None else form.note
    versions.file_version(
        db,
        geo=geo,
        edited_by=current_user,
        note=effective_note,
        snapshot=current_snapshot,
        enforce_ceiling=fields_move,
    )

    write_form(db, geo, form, prepared, from_shape(Point(lng, lat), srid=4326))
    if publishing:
        geo.status = STATUS_GEOLOCATED
        geo.geolocated_at = datetime.now(UTC)
        credit_geolocator(db, geo, current_user)
        geolocator_credit.invite_on_publish(db, geo=geo, usernames=geolocator_invites)
    reloaded = commit_form(
        db,
        geo,
        prepared,
        uploader=current_user,
        sweep_context=f"event {geo.id} publish_version rollback",
        note=effective_note,
    )
    points_cache.invalidate()
    return reloaded


def close_preview(db: Session, *, event_id: uuid.UUID, current_user: User) -> EventClosePreviewRead:
    """Preview which sources closing ``event_id`` can delete or must keep (owner-only)."""
    geo = (
        db.query(Event).options(SOURCE_LOAD).filter(Event.id == event_id, *visible_events()).first()
    )
    if geo is None:
        raise EventNotFoundError("Event not found")
    ensure_owner(geo, current_user)
    if geo.status == STATUS_CLOSED:
        raise EventStateError("This event is already closed")
    return classify_event_sources(db, geo, viewer=current_user)


def close(
    db: Session,
    *,
    event_id: uuid.UUID,
    current_user: User,
    close_reason: str,
    delete_source_ids: Sequence[uuid.UUID] = (),
) -> Event:
    """Close an event (owner-only, any live state). Nothing reopens a closed row.

    Deletes each named non-site source head owned by the event owner that this event cites and no
    other event or case cites, then sweeps unreferenced stored files after commit.
    """
    geo = lock_live_event(db, event_id)
    ensure_owner(geo, current_user)
    if geo.status == STATUS_CLOSED:
        raise EventStateError("This event is already closed")
    geo.before_closed_status = cast(BeforeClosedStatus, geo.status)
    geo.status = STATUS_CLOSED
    geo.closed_at = datetime.now(UTC)
    geo.close_reason = close_reason
    removed: list[StoredObject] = []
    if delete_source_ids:
        db.flush()
        cited_ids = {
            sid
            for es in shown_event_sources(geo, current_user)
            for sid in (es.source_id, es.source.head_id)
            if sid is not None
        }
        selected_ids = list(dict.fromkeys(sid for sid in delete_source_ids if sid in cited_ids))
        if selected_ids:
            removed = delete_orphan_sources(
                db,
                selected_ids,
                owner_id=geo.owner_id,
                preserve_case_links=True,
                exclude_event_id=geo.id,
                include_named_files=True,
                exclude_hidden=not current_user.is_admin,
            )
            db.expire(geo, ["event_sources", "sources"])
    db.commit()
    points_cache.invalidate()
    if removed:
        sweep_unreferenced(db, removed, context=f"event {event_id} close")
    return reload_event_detail(db, event_id)

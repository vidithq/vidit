"""Event lifecycle orchestration: create, open/update request, file version/publish, close."""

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
from app.models.event import (
    ORIGIN_MANUAL,
    ORIGIN_X_ARCHIVE,
    ORIGIN_X_BOT,
    STATUS_CLOSED,
    STATUS_DETECTED,
    STATUS_GEOLOCATED,
    STATUS_REQUESTED,
    BeforeClosedStatus,
    DetectedVia,
    Event,
    EventDetection,
    EventGeolocator,
    EventOrigin,
)
from app.models.user import User
from app.schemas.event import EventWriteBase
from app.services import geolocator_credit, notifications, versions
from app.services.permissions import ensure_owner
from app.services.row_locks import lock_live_event

from .coordinates import _optional_point, validate_coordinates
from .errors import EventStateError, NothingChangedError, VersionMismatchError
from .form import commit_form, prepare_form, write_form
from .queries import reload_event_detail
from .sources import comparable

# The states ``publish_version`` accepts. The first two are version 0 and leave it published.
_UNPUBLISHED = (STATUS_REQUESTED, STATUS_DETECTED)
_WRITABLE = (*_UNPUBLISHED, STATUS_GEOLOCATED)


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
    prepared = prepare_form(db, form, geo=None, uploader=current_user, publication=True)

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


def submit_request(
    db: Session,
    *,
    current_user: User,
    form: EventWriteBase,
    lat: float | None = None,
    lng: float | None = None,
    provenance: ImportProvenance | None = None,
) -> Event:
    """Create a ``requested`` event with its sources (an open call)."""
    guess_point = _optional_point(lat, lng, field="coords")
    prepared = prepare_form(db, form, geo=None, uploader=current_user, publication=False)

    geo = Event(
        owner_id=current_user.id,
        # Survives fulfilment, when ``owner_id`` transfers to the fulfiller.
        requested_by_id=current_user.id,
        status=STATUS_REQUESTED,
        origin=ORIGIN_MANUAL,
        requested_at=datetime.now(UTC),
    )
    if provenance is not None:
        stamp_provenance(geo, provenance)
    write_form(db, geo, form, prepared, guess_point)
    db.add(geo)
    db.flush()
    return commit_form(
        db,
        geo,
        prepared,
        uploader=current_user,
        sweep_context="event request create rollback",
        note=form.note,
    )


def update_request(
    db: Session,
    *,
    event_id: uuid.UUID,
    current_user: User,
    form: EventWriteBase,
    lat: float | None = None,
    lng: float | None = None,
) -> Event:
    """Correct an open request in place (owner-only, only while ``requested``); no version."""
    geo = lock_live_event(db, event_id)
    ensure_owner(geo, current_user)
    if geo.status != STATUS_REQUESTED:
        raise EventStateError("Only an open request can be edited")

    guess_point = _optional_point(lat, lng, field="coords")
    prepared = prepare_form(db, form, geo=geo, uploader=current_user, publication=False)
    write_form(db, geo, form, prepared, guess_point)
    return commit_form(
        db,
        geo,
        prepared,
        uploader=current_user,
        sweep_context=f"event {geo.id} request edit rollback",
        note=form.note,
    )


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
        raise EventStateError("Only a request, a detection or a geolocated event can be edited")
    if expected_version is not None and expected_version != geo.version_no:
        raise VersionMismatchError(
            f"This event is at version {geo.version_no}; reload it before saving"
        )
    publishing = geo.status in _UNPUBLISHED
    if geolocator_invites and not publishing:
        raise EventStateError(
            "A published event invites its geolocators through its geolocator invitations"
        )
    fulfils_request = geo.status == STATUS_REQUESTED
    if not fulfils_request:
        ensure_owner(geo, current_user)

    validate_coordinates(lat, lng)
    prepared = prepare_form(db, form, geo=geo, uploader=current_user, publication=True)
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
    if fulfils_request:
        notifications.notify_request_fulfilled(db, event=geo, fulfiller=current_user)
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


def close(db: Session, *, event_id: uuid.UUID, current_user: User, close_reason: str) -> Event:
    """Close an event (owner-only, any live state). Nothing reopens a closed row."""
    geo = lock_live_event(db, event_id)
    ensure_owner(geo, current_user)
    if geo.status == STATUS_CLOSED:
        raise EventStateError("This event is already closed")
    geo.before_closed_status = cast(BeforeClosedStatus, geo.status)
    geo.status = STATUS_CLOSED
    geo.closed_at = datetime.now(UTC)
    geo.close_reason = close_reason
    db.commit()
    points_cache.invalidate()
    return reload_event_detail(db, event_id)

"""DB-level CHECK constraints on ``events`` and ``sources``, reached through the ORM and
the API.

Each test builds a row that violates one CHECK and asserts the commit raises (the
idiom of ``test_social.py::test_check_constraint_blocks_self_follow``), rolling back
so teardown sees a clean session.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from geoalchemy2.shape import from_shape
from shapely.geometry import Point
from sqlalchemy.exc import IntegrityError

from app.models.event import (
    STATUS_CLOSED,
    STATUS_DETECTED,
    STATUS_GEOLOCATED,
    STATUS_REQUESTED,
    Event,
    EventGeolocator,
    EventProofPoint,
    EventTime,
)
from app.models.source import EventSource, Source, SourceLink
from tests._fixtures import make_event
from tests.conftest import login_as
from tests.events._helpers import (
    client,
    source_spec,
    sources_field,
    staged_proof,
)


def _bare_event(db, *, author, **overrides) -> Event:
    """The NOT NULL floor, so a test isolates one CHECK at a time."""
    fields = {
        "owner_id": author.id,
        "title": "Constraint probe",
    }
    fields.update(overrides)
    return Event(**fields)


def test_status_check_rejects_value_outside_the_domain(db, author):
    """A status outside the four values is rejected by Postgres, not only by the
    ``EventStatus`` Literal."""
    bad = _bare_event(db, author=author, status="archived")
    db.add(bad)
    with pytest.raises(IntegrityError, match="ck_events_status_valid"):
        db.commit()
    db.rollback()


def test_coords_status_check_rejects_geolocated_without_coords(db, author):
    """A ``geolocated`` row needs a subject coordinate; the other states are free."""
    bad = _bare_event(
        db,
        author=author,
        status=STATUS_GEOLOCATED,
        geolocated_at=datetime.now(UTC),
        coords=None,
    )
    db.add(bad)
    with pytest.raises(IntegrityError, match="ck_events_coords_status"):
        db.commit()
    db.rollback()


def test_coords_status_check_allows_requested_without_coords(db, author):
    """``requested`` with no coordinate is valid: the CHECK binds only ``geolocated``."""
    ok = _bare_event(
        db,
        author=author,
        status=STATUS_REQUESTED,
        requested_at=datetime.now(UTC),
        coords=None,
    )
    db.add(ok)
    db.commit()
    db.delete(ok)
    db.commit()


def test_before_closed_status_check_rejects_value_outside_the_domain(db, author):
    """``before_closed_status`` on a closed row must name one of the three live states."""
    bad = _bare_event(
        db,
        author=author,
        status=STATUS_CLOSED,
        closed_at=datetime.now(UTC),
        before_closed_status="published",
        coords=from_shape(Point(34.5, 48.5), srid=4326),
    )
    db.add(bad)
    with pytest.raises(IntegrityError, match="ck_events_before_closed_status"):
        db.commit()
    db.rollback()


def test_before_closed_status_check_admits_a_retraction(db, author):
    """A retracted row keeps its coordinate and publication stamp, so all the CHECKs
    still hold."""
    ok = _bare_event(
        db,
        author=author,
        status=STATUS_CLOSED,
        closed_at=datetime.now(UTC),
        before_closed_status="geolocated",
        geolocated_at=datetime.now(UTC),
        coords=from_shape(Point(34.5, 48.5), srid=4326),
    )
    db.add(ok)
    db.commit()
    db.delete(ok)
    db.commit()


def test_before_closed_status_check_rejects_null_on_closed_row(db, author):
    """A closed row needs a ``before_closed_status``, so a withdrawn request stays
    distinguishable from a rejected detection."""
    bad = _bare_event(
        db,
        author=author,
        status=STATUS_CLOSED,
        closed_at=datetime.now(UTC),
        before_closed_status=None,
    )
    db.add(bad)
    with pytest.raises(IntegrityError, match="ck_events_before_closed_status"):
        db.commit()
    db.rollback()


def test_before_closed_status_check_rejects_value_on_non_closed_row(db, author):
    """A live row must carry a NULL ``before_closed_status``."""
    bad = _bare_event(
        db,
        author=author,
        status=STATUS_REQUESTED,
        before_closed_status="requested",
    )
    db.add(bad)
    with pytest.raises(IntegrityError, match="ck_events_before_closed_status"):
        db.commit()
    db.rollback()


def test_closed_stamp_check_rejects_closed_without_closed_at(db, author):
    """A closed row must carry ``closed_at``."""
    bad = _bare_event(
        db,
        author=author,
        status=STATUS_CLOSED,
        before_closed_status=STATUS_REQUESTED,
        closed_at=None,
    )
    db.add(bad)
    with pytest.raises(IntegrityError, match="ck_events_closed_stamp"):
        db.commit()
    db.rollback()


def test_geolocated_stamp_check_rejects_geolocated_without_geolocated_at(db, author):
    """A geolocated row must carry ``geolocated_at``."""
    bad = _bare_event(
        db,
        author=author,
        status=STATUS_GEOLOCATED,
        coords=from_shape(Point(34.5, 48.5), srid=4326),
        geolocated_at=None,
    )
    db.add(bad)
    with pytest.raises(IntegrityError, match="ck_events_geolocated_stamp"):
        db.commit()
    db.rollback()


def test_event_source_role_check_rejects_values_outside_the_domain(db, author):
    """``event_sources.role`` is a closed list in Postgres, not only in the Literal."""
    geo = make_event(db, author=author)
    extra = Source(capture_device=None, links=[SourceLink(url="https://e.com/x")])
    db.add(EventSource(event_id=geo.id, source=extra, role="primary", position=1))
    with pytest.raises(IntegrityError, match="ck_event_sources_role_valid"):
        db.commit()
    db.rollback()


def test_source_capture_device_check_rejects_values_outside_the_domain(db):
    """``sources.capture_device`` holds only the 8 OSA values or NULL."""
    bad = Source(capture_device="article", links=[SourceLink(url="https://e.com/x")])
    db.add(bad)
    with pytest.raises(IntegrityError, match="ck_sources_capture_device_valid"):
        db.commit()
    db.rollback()


@pytest.mark.parametrize(
    "fields",
    [
        {"publisher_platform": "telegram"},
        {"publisher_url": "https://t.me/channel"},
    ],
)
def test_source_publisher_check_requires_name_when_platform_or_url_is_set(db, fields):
    bad = Source(**fields)
    db.add(bad)
    with pytest.raises(IntegrityError, match="ck_sources_publisher_name"):
        db.commit()
    db.rollback()


def test_source_origin_check_requires_tool_when_url_is_set(db):
    bad = Source(origin_url="https://example.org/case/1")
    db.add(bad)
    with pytest.raises(IntegrityError, match="ck_sources_origin_tool"):
        db.commit()
    db.rollback()


def test_source_link_archive_and_precision_checks(db, author):
    """Snapshot URL pairs with archive_provider, archived_at needs a snapshot, and
    archived_at may be NULL when snapshot_url and archive_provider are set."""
    geo = make_event(db, author=author)
    source_id = geo.sources[0].id

    # Snapshot with provider and NULL archived_at is allowed.
    ok = SourceLink(
        source_id=source_id,
        url="https://example.com/no-timestamp",
        snapshot_url="https://web.archive.org/web/2026/https://example.com/no-timestamp",
        archive_provider="wayback",
        archived_at=None,
        posted_at_precision="day",
    )
    db.add(ok)
    db.commit()
    db.delete(ok)
    db.commit()

    # Snapshot without archive_provider is rejected.
    db.add(
        SourceLink(
            source_id=source_id,
            url="https://example.com/missing-provider",
            snapshot_url="https://web.archive.org/web/2026/https://example.com/missing-provider",
            archived_at=datetime.now(UTC),
        )
    )
    with pytest.raises(IntegrityError, match="ck_source_links_archive_stamp"):
        db.commit()
    db.rollback()

    # archived_at without snapshot_url is rejected.
    db.add(
        SourceLink(
            source_id=source_id,
            url="https://example.com/orphan-timestamp",
            archived_at=datetime.now(UTC),
        )
    )
    with pytest.raises(IntegrityError, match="ck_source_links_archive_stamp"):
        db.commit()
    db.rollback()

    # Invalid archive_provider is rejected.
    db.add(
        SourceLink(
            source_id=source_id,
            url="https://example.com/bad-provider",
            snapshot_url="https://web.archive.org/web/2026/https://example.com/bad-provider",
            archive_provider="local",
        )
    )
    with pytest.raises(IntegrityError, match="ck_source_links_archive_provider_valid"):
        db.commit()
    db.rollback()

    # Invalid posted_at_precision is rejected.
    db.add(
        SourceLink(
            source_id=source_id,
            url="https://example.com/bad-precision",
            posted_at_precision="month",
        )
    )
    with pytest.raises(IntegrityError, match="ck_source_links_posted_at_precision_valid"):
        db.commit()
    db.rollback()


def test_a_source_holds_each_url_once(db, author):
    geo = make_event(db, author=author, source_url="https://example.com/post")
    db.add(SourceLink(source_id=geo.sources[0].id, url="https://example.com/post"))
    with pytest.raises(IntegrityError, match="uq_source_links_source_url"):
        db.commit()
    db.rollback()


def test_geolocate_rejects_missing_coordinates_at_the_form_boundary(db, author, conflict):
    """``lat`` / ``lng`` are required fields, so omitting them 422s before the
    service or the CHECK is reached."""
    geo = make_event(db, author=author, status=STATUS_DETECTED, with_media=True)
    [source] = geo.sources
    response = client.post(
        f"/api/v1/events/{geo.id}/versions",
        headers=login_as(client, author),
        json={
            "title": "No coordinates supplied",
            "occurred_date": "2026-05-01",
            "conflict_ids": [str(conflict.id)],
            "sources": sources_field(source_spec(id=str(source.id), media_id=str(source.media.id))),
            "proof": staged_proof(author),
        },
    )
    assert response.status_code == 422


# No router queries ``EventGeolocator.user_id`` yet, so this pins the query shape the
# index serves directly against the ORM.


def test_event_geolocators_reverse_query_by_user(db, author, second_user):
    """Every ``EventGeolocator`` row for one user, newest first (the shape
    ``ix_event_geolocators_user_created_at`` backs)."""
    older = make_event(db, author=author)
    newer = make_event(db, author=author)
    unrelated = make_event(db, author=author)  # second_user never geolocated this one

    db.add(
        EventGeolocator(
            event_id=older.id, user_id=second_user.id, state="active", joined_at=datetime.now(UTC)
        )
    )
    db.add(
        EventGeolocator(
            event_id=newer.id, user_id=second_user.id, state="active", joined_at=datetime.now(UTC)
        )
    )
    db.commit()

    rows = (
        db.query(EventGeolocator)
        .filter(EventGeolocator.user_id == second_user.id)
        .order_by(EventGeolocator.joined_at.desc())
        .all()
    )
    event_ids = {r.event_id for r in rows}
    assert event_ids == {older.id, newer.id}
    assert unrelated.id not in event_ids


def test_event_osa_check_constraints_and_owner_osa_id_uniqueness(db, author, second_user):
    bad_conf = _bare_event(
        db,
        author=author,
        status=STATUS_REQUESTED,
        location_confidence="high",
    )
    db.add(bad_conf)
    with pytest.raises(IntegrityError, match="ck_events_location_confidence_valid"):
        db.commit()
    db.rollback()

    bad_radius = _bare_event(
        db,
        author=author,
        status=STATUS_REQUESTED,
        location_radius_m=0.0,
    )
    db.add(bad_radius)
    with pytest.raises(IntegrityError, match="ck_events_location_radius_positive"):
        db.commit()
    db.rollback()

    bad_footprint = _bare_event(
        db,
        author=author,
        status=STATUS_REQUESTED,
        location_footprint=from_shape(Point(34.5, 48.5), srid=4326),
    )
    db.add(bad_footprint)
    with pytest.raises(IntegrityError, match="ck_events_location_footprint_type"):
        db.commit()
    db.rollback()

    bad_origin = _bare_event(
        db,
        author=author,
        status=STATUS_REQUESTED,
        origin_url="https://example.org/events/1",
    )
    db.add(bad_origin)
    with pytest.raises(IntegrityError, match="ck_events_origin_tool"):
        db.commit()
    db.rollback()

    for withdrawn_fields in (
        {"withdrawn_at": datetime.now(UTC)},
        {"withdrawn_reason": "Duplicate"},
        {"withdrawn_at": datetime.now(UTC), "withdrawn_reason": "   "},
    ):
        db.add(_bare_event(db, author=author, status=STATUS_REQUESTED, **withdrawn_fields))
        with pytest.raises(IntegrityError, match="ck_events_withdrawn_pair"):
            db.commit()
        db.rollback()

    shared_osa_id = uuid.uuid4()
    first = _bare_event(db, author=author, status=STATUS_REQUESTED, osa_id=shared_osa_id)
    db.add(first)
    db.commit()
    try:
        same_owner = _bare_event(db, author=author, status=STATUS_REQUESTED, osa_id=shared_osa_id)
        db.add(same_owner)
        with pytest.raises(IntegrityError, match="uq_events_owner_osa_id"):
            db.commit()
        db.rollback()

        other_owner = _bare_event(
            db, author=second_user, status=STATUS_REQUESTED, osa_id=shared_osa_id
        )
        db.add(other_owner)
        db.commit()
        db.delete(other_owner)
        db.commit()
    finally:
        db.delete(first)
        db.commit()


def test_event_times_and_proof_points_check_constraints(db, author):
    geo = make_event(db, author=author)

    db.add(EventTime(event_id=geo.id, value="2026-03-14", role="invalid"))
    with pytest.raises(IntegrityError, match="ck_event_times_role_valid"):
        db.commit()
    db.rollback()

    db.add(EventTime(event_id=geo.id, value="2026-03-14", role="occurred", confidence="high"))
    with pytest.raises(IntegrityError, match="ck_event_times_confidence_valid"):
        db.commit()
    db.rollback()

    db.add(EventTime(event_id=geo.id, value="2026-03-14", role="observed", source_id=None))
    with pytest.raises(IntegrityError, match="ck_event_times_observed_source"):
        db.commit()
    db.rollback()

    pt = from_shape(Point(34.5, 48.5), srid=4326)
    db.add(EventProofPoint(event_id=geo.id, coords=pt, role="target"))
    with pytest.raises(IntegrityError, match="ck_event_proof_points_role_valid"):
        db.commit()
    db.rollback()

    db.add(EventProofPoint(event_id=geo.id, coords=pt, role="landmark", confidence="high"))
    with pytest.raises(IntegrityError, match="ck_event_proof_points_confidence_valid"):
        db.commit()
    db.rollback()

    db.add(EventProofPoint(event_id=geo.id, coords=pt, role="camera", source_id=None))
    with pytest.raises(IntegrityError, match="ck_event_proof_points_camera_source"):
        db.commit()
    db.rollback()

"""Integration tests for OSA 0.3.0 event fields, times sync, proof points, and versions."""

from __future__ import annotations

import uuid

from app.models.event import Event, EventVersion
from tests.conftest import login_as
from tests.events._helpers import (
    client,
    filed_source,
    source_spec,
    sources_field,
    stage_file,
    staged_proof,
)

_POLYGON = {
    "type": "Polygon",
    "coordinates": [[[37.0, 48.0], [37.1, 48.0], [37.1, 48.1], [37.0, 48.1], [37.0, 48.0]]],
}
_MULTIPOLYGON = {
    "type": "MultiPolygon",
    "coordinates": [
        [[[37.0, 48.0], [37.1, 48.0], [37.1, 48.1], [37.0, 48.1], [37.0, 48.0]]],
        [[[37.2, 48.2], [37.3, 48.2], [37.3, 48.3], [37.2, 48.3], [37.2, 48.2]]],
    ],
}


def _create_payload(author, conflict, **overrides):
    payload = {
        "title": "OSA event",
        "lat": 48.05,
        "lng": 37.05,
        "proof": staged_proof(author),
        "conflict_ids": [str(conflict.id)],
        "sources": filed_source(author),
    }
    payload.update(overrides)
    return payload


def test_event_osa_fields_full_round_trip(db, author, conflict):
    osa_id = str(uuid.uuid4())
    response = client.post(
        "/api/v1/events",
        headers=login_as(client, author),
        json=_create_payload(
            author,
            conflict,
            location_confidence="probable",
            location_radius_m=150.0,
            location_footprint=_POLYGON,
            times=[
                {"value": "2026-03-14T10:30:00+02:00", "role": "occurred", "confidence": "certain"},
                {"value": "2026-03-14", "role": "observed", "source_index": 0},
                {"value": "2026-03-01/2026-03-13", "role": "valid"},
            ],
            proof_points=[
                {
                    "lat": 48.06,
                    "lng": 37.06,
                    "role": "landmark",
                    "label": "Radio mast",
                    "confidence": "certain",
                },
                {"lat": 48.07, "lng": 37.07, "role": "candidate", "confidence": "refuted"},
                {"lat": 48.04, "lng": 37.04, "role": "camera", "source_index": 0},
            ],
            topics=["Q110999040", "Q12345"],
            license="CC-BY-4.0",
            origin={"tool": "azimut", "url": "https://example.org/events/1"},
            withdrawn={"at": "2026-03-16T09:00:00Z", "reason": "Superseded by newer footage"},
            osa_id=osa_id,
        ),
    )
    assert response.status_code == 201, response.text
    created = response.json()
    source_id = created["sources"][0]["id"]

    # Times project the first occurred instant into UTC occurred_date and occurred_time.
    assert created["occurred_date"] == "2026-03-14"
    assert created["occurred_time"] == "08:30:00"
    assert len(created["times"]) == 3
    assert created["times"][0]["value"] == "2026-03-14T10:30:00+02:00"
    assert created["times"][0]["role"] == "occurred"
    assert created["times"][0]["confidence"] == "certain"
    assert created["times"][1]["role"] == "observed"
    assert created["times"][1]["source_id"] == source_id
    assert created["times"][2]["role"] == "valid"

    # Camera proof point syncs onto sources[0].capture_position.
    assert created["sources"][0]["capture_position"] == {"lat": 48.04, "lng": 37.04}
    assert len(created["proof_points"]) == 3
    assert created["proof_points"][0]["label"] == "Radio mast"
    assert created["proof_points"][2]["role"] == "camera"
    assert created["proof_points"][2]["source_id"] == source_id

    assert created["location_confidence"] == "probable"
    assert created["location_radius_m"] == 150.0
    assert created["location_footprint"] == _POLYGON
    assert created["topics"] == ["Q110999040", "Q12345"]
    assert created["license"] == "CC-BY-4.0"
    assert created["origin"] == {"tool": "azimut", "url": "https://example.org/events/1"}
    assert created["withdrawn"] == {
        "at": "2026-03-16T09:00:00Z",
        "reason": "Superseded by newer footage",
    }
    assert created["osa_id"] == osa_id

    # GET /events/{id} serves the same persisted payload.
    fetched = client.get(f"/api/v1/events/{created['id']}", headers=login_as(client, author))
    assert fetched.status_code == 200
    body = fetched.json()
    assert body["location_footprint"] == _POLYGON
    assert body["topics"] == ["Q110999040", "Q12345"]
    assert len(body["times"]) == 3
    assert len(body["proof_points"]) == 3


def test_legacy_occurred_date_and_capture_position_sync_to_osa_tables(author, conflict):
    response = client.post(
        "/api/v1/events",
        headers=login_as(client, author),
        json=_create_payload(
            author,
            conflict,
            occurred_date="2026-05-01",
            occurred_time="14:30",
            sources=filed_source(author, capture_position={"lat": 48.1, "lng": 37.2}),
        ),
    )
    assert response.status_code == 201, response.text
    created = response.json()
    source_id = created["sources"][0]["id"]
    media_id = created["sources"][0]["media"]["id"]

    assert created["times"] == [
        {
            "id": created["times"][0]["id"],
            "value": "2026-05-01T14:30:00Z",
            "role": "occurred",
            "source_id": None,
            "confidence": None,
        }
    ]
    assert created["proof_points"] == [
        {
            "id": created["proof_points"][0]["id"],
            "lat": 48.1,
            "lng": 37.2,
            "role": "camera",
            "label": None,
            "source_id": source_id,
            "confidence": None,
        }
    ]

    # Legacy edit clearing occurred_time and capture_position updates both OSA tables.
    edit = client.post(
        f"/api/v1/events/{created['id']}/versions",
        headers=login_as(client, author),
        json={
            "title": created["title"],
            "lat": 48.05,
            "lng": 37.05,
            "occurred_date": "2026-05-02",
            "occurred_time": None,
            "proof": created["proof"],
            "conflict_ids": [str(conflict.id)],
            "sources": sources_field(
                source_spec(id=source_id, media_id=media_id, capture_position=None)
            ),
            "version_no": 1,
        },
    )
    assert edit.status_code == 200, edit.text
    updated = edit.json()
    assert updated["times"][0]["value"] == "2026-05-02"
    assert updated["proof_points"] == []
    assert updated["sources"][0]["capture_position"] is None


def test_version_snapshots_capture_and_preserve_osa_fields(db, author, conflict):
    response = client.post(
        "/api/v1/events",
        headers=login_as(client, author),
        json=_create_payload(
            author,
            conflict,
            location_confidence="possible",
            location_radius_m=500.0,
            location_footprint=_POLYGON,
            topics=["Q100"],
            license="CC0-1.0",
            times=[{"value": "2026-04-01~", "role": "occurred", "confidence": "possible"}],
            proof_points=[{"lat": 48.08, "lng": 37.08, "role": "landmark", "label": "Bridge"}],
        ),
    )
    assert response.status_code == 201, response.text
    created = response.json()
    source_id = created["sources"][0]["id"]
    media_id = created["sources"][0]["media"]["id"]

    # Re-posting the exact legacy fields without OSA fields triggers nothing_changed.
    noop = client.post(
        f"/api/v1/events/{created['id']}/versions",
        headers=login_as(client, author),
        json={
            "title": created["title"],
            "lat": 48.05,
            "lng": 37.05,
            "occurred_date": "2026-04-01",
            "proof": created["proof"],
            "conflict_ids": [str(conflict.id)],
            "sources": sources_field(source_spec(id=source_id, media_id=media_id)),
            "version_no": 1,
        },
    )
    assert noop.status_code == 409
    assert noop.json()["detail"]["code"] == "nothing_changed"

    # Changing only OSA fields files version 1 in history with the full prior OSA state.
    edit = client.post(
        f"/api/v1/events/{created['id']}/versions",
        headers=login_as(client, author),
        json={
            "title": created["title"],
            "lat": 48.05,
            "lng": 37.05,
            "occurred_date": "2026-04-01",
            "proof": created["proof"],
            "conflict_ids": [str(conflict.id)],
            "sources": sources_field(source_spec(id=source_id, media_id=media_id)),
            "location_confidence": "certain",
            "location_footprint": _MULTIPOLYGON,
            "topics": ["Q100", "Q200"],
            "version_no": 1,
        },
    )
    assert edit.status_code == 200, edit.text
    updated = edit.json()
    assert updated["version_no"] == 2
    assert updated["location_confidence"] == "certain"
    assert updated["location_footprint"] == _MULTIPOLYGON
    assert updated["topics"] == ["Q100", "Q200"]
    # Unmentioned OSA fields (license, times, proof_points) survive untouched.
    assert updated["license"] == "CC0-1.0"
    assert updated["times"][0]["value"] == "2026-04-01~"
    assert updated["proof_points"][0]["label"] == "Bridge"

    v1 = (
        db.query(EventVersion)
        .filter(EventVersion.event_id == uuid.UUID(created["id"]), EventVersion.version_no == 1)
        .one()
    )
    assert v1.snapshot["location_confidence"] == "possible"
    assert v1.snapshot["location_radius_m"] == 500.0
    assert v1.snapshot["location_footprint"] == _POLYGON
    assert v1.snapshot["topics"] == ["Q100"]
    assert v1.snapshot["license"] == "CC0-1.0"
    assert v1.snapshot["times"] == [
        {"value": "2026-04-01~", "role": "occurred", "source_id": None, "confidence": "possible"}
    ]
    assert v1.snapshot["proof_points"] == [
        {
            "lat": 48.08,
            "lng": 37.08,
            "role": "landmark",
            "label": "Bridge",
            "source_id": None,
            "confidence": None,
        }
    ]


def test_osa_id_uniqueness_is_scoped_per_owner(author, second_user, conflict):
    shared_osa_id = str(uuid.uuid4())
    first = client.post(
        "/api/v1/events",
        headers=login_as(client, author),
        json=_create_payload(author, conflict, osa_id=shared_osa_id),
    )
    assert first.status_code == 201, first.text

    duplicate = client.post(
        "/api/v1/events",
        headers=login_as(client, author),
        json=_create_payload(author, conflict, osa_id=shared_osa_id),
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"]["code"] == "duplicate_osa_id"

    other_owner = client.post(
        "/api/v1/events",
        headers=login_as(client, second_user),
        json=_create_payload(second_user, conflict, osa_id=shared_osa_id),
    )
    assert other_owner.status_code == 201, other_owner.text


def test_invalid_source_references_and_invalid_footprint_are_rejected(author, conflict):
    bad_time_source = client.post(
        "/api/v1/events",
        headers=login_as(client, author),
        json=_create_payload(
            author,
            conflict,
            times=[{"value": "2026-03-14", "role": "observed", "source_id": str(uuid.uuid4())}],
        ),
    )
    assert bad_time_source.status_code == 400
    assert bad_time_source.json()["detail"]["code"] == "source_not_found"

    bad_camera_source = client.post(
        "/api/v1/events",
        headers=login_as(client, author),
        json=_create_payload(
            author,
            conflict,
            proof_points=[{"lat": 48.0, "lng": 37.0, "role": "camera", "source_index": 5}],
        ),
    )
    assert bad_camera_source.status_code == 400
    assert bad_camera_source.json()["detail"]["code"] == "source_not_found"

    bowtie = {
        "type": "Polygon",
        "coordinates": [[[0.0, 0.0], [2.0, 2.0], [2.0, 0.0], [0.0, 2.0], [0.0, 0.0]]],
    }
    bad_footprint = client.post(
        "/api/v1/events",
        headers=login_as(client, author),
        json=_create_payload(author, conflict, location_footprint=bowtie),
    )
    assert bad_footprint.status_code == 400
    assert bad_footprint.json()["detail"]["code"] == "invalid_footprint"


def test_request_create_and_update_support_osa_fields(db, author):
    created = client.post(
        "/api/v1/events/requests",
        headers=login_as(client, author),
        json={
            "title": "Request with OSA metadata",
            "sources": sources_field(source_spec(upload_id=stage_file(author))),
            "location_confidence": "possible",
            "topics": ["Q999"],
            "times": [{"value": "2026-06", "role": "occurred"}],
        },
    )
    assert created.status_code == 201, created.text
    req = created.json()
    assert req["location_confidence"] == "possible"
    assert req["topics"] == ["Q999"]
    assert req["occurred_date"] is None
    assert req["times"][0]["value"] == "2026-06"

    row = db.get(Event, uuid.UUID(req["id"]))
    assert row is not None
    assert row.topics == ["Q999"]

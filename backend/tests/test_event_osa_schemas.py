"""Pure-Python unit tests for OSA 0.3.0 event schemas, validators, and model constraints."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time

import pytest
from pydantic import ValidationError

from app.models.event import Event, EventProofPoint, EventTime
from app.schemas.event import EventCreate, EventRequestWrite, EventVersionCreate
from app.schemas.osa import (
    OSA_CONFIDENCES,
    PROOF_POINT_ROLES,
    TIME_ROLES,
    EventProofPointCreate,
    EventTimeCreate,
    FootprintMultiPolygon,
    FootprintPolygon,
    OsaOrigin,
    OsaWithdrawn,
    extract_occurred_date_time,
    is_osa_time_value,
    time_value_from_occurred,
)
from app.schemas.source import SourceCreate, SourceLinkCreate
from app.services.events.coordinates import footprint_shape
from app.services.events.errors import InvalidFootprintError
from app.services.versions import footprint_geojson

_SQUARE = [[[37.0, 48.0], [37.1, 48.0], [37.1, 48.1], [37.0, 48.1], [37.0, 48.0]]]
_SQUARE_2 = [[[38.0, 49.0], [38.1, 49.0], [38.1, 49.1], [38.0, 49.1], [38.0, 49.0]]]
_BASE_SOURCE = [SourceCreate(role="direct", links=[SourceLinkCreate(url="https://example.com/1")])]


def test_osa_event_enums_match_0_3_0():
    assert OSA_CONFIDENCES == ("certain", "probable", "possible", "refuted")
    assert TIME_ROLES == ("occurred", "observed", "valid")
    assert PROOF_POINT_ROLES == ("landmark", "candidate", "camera")


@pytest.mark.parametrize(
    "value",
    [
        "2026",
        "2026-03",
        "2026-03-14",
        "2026~",
        "2026-03?",
        "2026-03-14%",
        "2026-03-14T08:30:00Z",
        "2026-03-14T08:30:00.250Z",
        "2026-03-14T10:30:00+02:00",
        "2026-03-14T03:30:00-05:00",
        "2026-03-14/2026-03-16",
        "2026-03~/2026-04?",
        "2026-03-14/..",
        "../2026-03-14",
        "2026-03-14T08:00:00Z/2026-03-14T09:00:00Z",
        "../2026-03-14T09:00:00+00:00",
        "2026-03-14T08:00:00Z/..",
    ],
)
def test_osa_time_grammar_accepts_valid_values(value: str):
    assert is_osa_time_value(value) is True


@pytest.mark.parametrize(
    "value",
    [
        "",
        "not-a-date",
        "2026-13-01",
        "2026-02-30",
        "2026-03-14T08:30:00",
        "2026-03-14T08:30:00Z~",
        "2026-03-14T25:00:00Z",
        "2026-03-14/2026-03-15T00:00:00Z",
        "../..",
        "2026-03-14/2026-03-15/2026-03-16",
        "2026-03-14/",
        "/2026-03-14",
    ],
)
def test_osa_time_grammar_rejects_invalid_values(value: str):
    assert is_osa_time_value(value) is False


def test_occurred_date_time_projection_round_trips():
    assert time_value_from_occurred(None, None) is None
    assert time_value_from_occurred(None, time(12, 0)) is None
    assert time_value_from_occurred(date(2026, 3, 14), None) == "2026-03-14"
    assert time_value_from_occurred(date(2026, 3, 14), time(14, 30, 0)) == "2026-03-14T14:30:00Z"

    assert extract_occurred_date_time("2026-03-14") == (date(2026, 3, 14), None)
    assert extract_occurred_date_time("2026-03-14~") == (date(2026, 3, 14), None)
    assert extract_occurred_date_time("../2026-03-14") == (date(2026, 3, 14), None)
    assert extract_occurred_date_time("2026-03-14T14:30:00Z") == (
        date(2026, 3, 14),
        time(14, 30, 0),
    )
    assert extract_occurred_date_time("2026-03-14T01:30:00+03:00") == (
        date(2026, 3, 13),
        time(22, 30, 0),
    )
    assert extract_occurred_date_time("2026-03") == (None, None)
    assert extract_occurred_date_time("2026") == (None, None)


def test_event_time_create_validation():
    default_time = EventTimeCreate(value="2026-03-14")
    assert default_time.role == "occurred"
    assert default_time.confidence is None

    observed = EventTimeCreate(
        value="2026-03-14T08:00:00Z", role="observed", source_index=0, confidence="probable"
    )
    assert observed.source_index == 0

    with pytest.raises(ValidationError):
        EventTimeCreate(value="2026-03-14T08:00:00", role="occurred")
    with pytest.raises(ValidationError):
        EventTimeCreate(value="2026-03-14", role="observed")
    with pytest.raises(ValidationError):
        EventTimeCreate(
            value="2026-03-14",
            role="observed",
            source_id=uuid.uuid4(),
            source_index=0,
        )
    with pytest.raises(ValidationError):
        EventTimeCreate(value="2026-03-14", confidence="high")


def test_event_proof_point_create_validation():
    landmark = EventProofPointCreate(
        lat=48.5, lng=37.5, role="landmark", label="  Water tower  ", confidence="certain"
    )
    assert landmark.label == "Water tower"

    blank_label = EventProofPointCreate(lat=48.5, lng=37.5, role="candidate", label="   ")
    assert blank_label.label is None

    camera = EventProofPointCreate(lat=48.5, lng=37.5, role="camera", source_id=uuid.uuid4())
    assert camera.role == "camera"

    with pytest.raises(ValidationError):
        EventProofPointCreate(lat=48.5, lng=37.5, role="camera")
    with pytest.raises(ValidationError):
        EventProofPointCreate(
            lat=48.5, lng=37.5, role="camera", source_id=uuid.uuid4(), source_index=0
        )
    with pytest.raises(ValidationError):
        EventProofPointCreate(lat=95.0, lng=37.5, role="landmark")
    with pytest.raises(ValidationError):
        EventProofPointCreate(lat=48.5, lng=-190.0, role="landmark")
    with pytest.raises(ValidationError):
        EventProofPointCreate(lat=float("nan"), lng=37.5, role="landmark")


def test_footprint_polygon_and_multipolygon_validation():
    poly = FootprintPolygon(type="Polygon", coordinates=_SQUARE)
    wkb = footprint_shape(poly)
    assert footprint_geojson(wkb) == {"type": "Polygon", "coordinates": _SQUARE}

    multi = FootprintMultiPolygon(type="MultiPolygon", coordinates=[_SQUARE, _SQUARE_2])
    multi_wkb = footprint_shape(multi)
    assert footprint_geojson(multi_wkb) == {
        "type": "MultiPolygon",
        "coordinates": [_SQUARE, _SQUARE_2],
    }

    # Unclosed ring fails schema validation.
    with pytest.raises(ValidationError):
        FootprintPolygon(
            type="Polygon", coordinates=[[[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]]]
        )

    # Too few positions fails schema validation.
    with pytest.raises(ValidationError):
        FootprintPolygon(type="Polygon", coordinates=[[[0.0, 0.0], [1.0, 0.0], [0.0, 0.0]]])

    # Out-of-bounds coordinate fails schema validation.
    with pytest.raises(ValidationError):
        FootprintPolygon(
            type="Polygon",
            coordinates=[[[200.0, 0.0], [201.0, 0.0], [201.0, 1.0], [200.0, 0.0]]],
        )

    # Self-intersecting bowtie fails geometry validity.
    bowtie = FootprintPolygon(
        type="Polygon",
        coordinates=[[[0.0, 0.0], [2.0, 2.0], [2.0, 0.0], [0.0, 2.0], [0.0, 0.0]]],
    )
    with pytest.raises(InvalidFootprintError):
        footprint_shape(bowtie)

    # Zero-area degenerate polygon fails geometry validity.
    degenerate = FootprintPolygon(
        type="Polygon",
        coordinates=[[[0.0, 0.0], [1.0, 0.0], [2.0, 0.0], [0.0, 0.0]]],
    )
    with pytest.raises(InvalidFootprintError):
        footprint_shape(degenerate)


def test_event_write_accepts_full_osa_fields():
    osa_id = uuid.uuid4()
    created = EventCreate(
        title="Shelling on depot",
        lat=48.05,
        lng=37.05,
        location_confidence="probable",
        location_radius_m=250.5,
        location_footprint={"type": "Polygon", "coordinates": _SQUARE},
        times=[
            {"value": "2026-03-14T10:00:00Z", "role": "occurred", "confidence": "certain"},
            {"value": "2026-03-14", "role": "observed", "source_index": 0},
        ],
        proof_points=[
            {"lat": 48.06, "lng": 37.06, "role": "landmark", "label": "Chimney"},
            {"lat": 48.04, "lng": 37.04, "role": "camera", "source_index": 0},
        ],
        topics=["Q110999040", "Q1"],
        license="  CC-BY-4.0  ",
        origin=OsaOrigin(tool="azimut", url="https://example.org/events/1"),
        withdrawn=OsaWithdrawn(
            at=datetime(2026, 3, 15, 12, 0, 0),
            reason="  Duplicate of another event  ",
        ),
        osa_id=osa_id,
        sources=_BASE_SOURCE,
    )
    assert created.location_confidence == "probable"
    assert created.location_radius_m == 250.5
    assert created.topics == ["Q110999040", "Q1"]
    assert created.license == "CC-BY-4.0"
    assert created.withdrawn is not None
    assert created.withdrawn.at == datetime(2026, 3, 15, 12, 0, 0, tzinfo=UTC)
    assert created.withdrawn.reason == "Duplicate of another event"
    assert created.osa_id == osa_id

    # Request and version write schemas inherit the same OSA fields.
    req = EventRequestWrite(title="Open request", topics=["Q42"], sources=_BASE_SOURCE)
    assert req.topics == ["Q42"]
    ver = EventVersionCreate(
        title="Edited event",
        lat=48.0,
        lng=37.0,
        location_confidence="refuted",
        sources=_BASE_SOURCE,
    )
    assert ver.location_confidence == "refuted"


@pytest.mark.parametrize(
    "bad_kwargs",
    [
        {"location_confidence": "high"},
        {"location_radius_m": 0},
        {"location_radius_m": -10.5},
        {"location_radius_m": float("inf")},
        {"location_footprint": {"type": "Point", "coordinates": [0, 0]}},
        {"topics": ["Q0"]},
        {"topics": ["q123"]},
        {"topics": ["123"]},
        {"topics": ["Q1", "Q1"]},
        {"license": "not a valid license"},
        {"license": "ftp://example.org/license"},
        {"origin": {"tool": "Invalid Tool"}},
        {"origin": {"tool": "azimut", "url": "javascript:alert(1)"}},
        {"withdrawn": {"at": "2026-03-15T12:00:00Z", "reason": "   "}},
    ],
)
def test_event_write_rejects_invalid_osa_fields(bad_kwargs: dict):
    with pytest.raises(ValidationError):
        EventCreate(title="Probe", lat=48.0, lng=37.0, sources=_BASE_SOURCE, **bad_kwargs)


def test_event_osa_model_constraints_and_indexes_exist():
    event_checks = {c.name for c in Event.__table__.constraints if getattr(c, "name", None)}
    event_indexes = {idx.name for idx in Event.__table__.indexes}
    time_checks = {c.name for c in EventTime.__table__.constraints if getattr(c, "name", None)}
    time_indexes = {idx.name for idx in EventTime.__table__.indexes}
    pp_checks = {c.name for c in EventProofPoint.__table__.constraints if getattr(c, "name", None)}
    pp_indexes = {idx.name for idx in EventProofPoint.__table__.indexes}

    assert {
        "ck_events_location_confidence_valid",
        "ck_events_location_radius_positive",
        "ck_events_location_footprint_type",
        "ck_events_origin_tool",
        "ck_events_withdrawn_pair",
    } <= event_checks
    assert {
        "ix_events_location_footprint",
        "uq_events_owner_osa_id",
        "ix_events_osa_id",
    } <= event_indexes
    assert {
        "ck_event_times_role_valid",
        "ck_event_times_confidence_valid",
        "ck_event_times_observed_source",
    } <= time_checks
    assert {"ix_event_times_event_id", "ix_event_times_source_id"} <= time_indexes
    assert {
        "ck_event_proof_points_role_valid",
        "ck_event_proof_points_confidence_valid",
        "ck_event_proof_points_camera_source",
    } <= pp_checks
    assert {"ix_event_proof_points_event_id", "ix_event_proof_points_source_id"} <= pp_indexes

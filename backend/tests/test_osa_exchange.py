"""Integration tests for OSA 0.5.0 export/import endpoints and Bearer token exchange."""

from __future__ import annotations

import io
import json
import uuid
from datetime import UTC, datetime, timedelta

import osa

from app.models.case import Case, CaseEvent, CaseSource
from app.models.conflict import Conflict
from app.models.event import (
    STATUS_DETECTED,
    STATUS_GEOLOCATED,
    STATUS_REQUESTED,
    Event,
    EventVersion,
)
from app.models.source import Source, SourceLink
from app.models.user import User
from app.services.osa.export import OSA_DOCUMENT_SCHEMA
from app.services.osa.extensions import INTERNAL_OSA_KEY, build_osa_extensions
from tests._fixtures import case_description, client
from tests.conftest import login_as
from tests.events._helpers import filed_source, published_geo, staged_proof

_POLYGON = {
    "type": "Polygon",
    "coordinates": [
        [[35.04, 48.46], [35.05, 48.46], [35.05, 48.47], [35.04, 48.47], [35.04, 48.46]]
    ],
}


def _mint_bearer(user: User, name: str = "osa-client") -> dict[str, str]:
    resp = client.post(
        "/api/v1/auth/tokens",
        json={"name": name},
        headers=login_as(client, user),
    )
    assert resp.status_code == 201, resp.text
    client.cookies.clear()
    return {"Authorization": f"Bearer {resp.json()['token']}"}


def _create_full_published_event(
    db,
    user: User,
    conflict: Conflict,
    *,
    title: str = "Bridge strike",
) -> dict:
    sources = filed_source(user, "https://example.com/footage/1")
    sources[0]["title"] = "Dashcam footage"
    sources[0]["capture_device"] = "dashcam"
    sources[0]["capture_position"] = {"lat": 48.465, "lng": 35.047}

    proof = staged_proof(user)
    payload = {
        "title": title,
        "lat": 48.4647,
        "lng": 35.0462,
        "occurred_date": "2026-05-01",
        "occurred_time": "10:00:00",
        "sources": sources,
        "proof": proof,
        "conflict_ids": [str(conflict.id)],
    }
    resp = client.post("/api/v1/events", json=payload, headers=login_as(client, user))
    assert resp.status_code == 201, resp.text
    client.cookies.clear()
    return resp.json()


# Single-event export


def test_export_single_event_json_and_zip_validates_with_osa(db, regular_user, conflict):
    created = _create_full_published_event(db, regular_user, conflict)
    event_id = uuid.UUID(created["id"])

    # Attach passive OSA 0.5.0 fields and third-party extensions directly to verify export.
    event = db.get(Event, event_id)
    assert event is not None
    src = event.event_sources[0].source
    src_export_id = str(src.id)
    proof_sha = event.media[0].sha256
    event.osa_extensions = build_osa_extensions(
        {"azimut:case_ref": "alpha"},
        {
            "location": {
                "confidence": "certain",
                "radius_m": 30.0,
                "footprint": _POLYGON,
            },
            "time": [
                {
                    "value": "2026-05-01T10:00:00Z",
                    "role": "occurred",
                    "confidence": "probable",
                    "azimut:sun": "low",
                },
                {"value": "2026-05-01", "role": "observed", "source": src_export_id},
            ],
            "proof_points": [
                {
                    "lat": 48.465,
                    "lng": 35.047,
                    "role": "camera",
                    "label": "Bridge approach",
                    "source": src_export_id,
                    "confidence": "certain",
                    "azimut:fov": 65,
                },
                {"lat": 48.466, "lng": 35.048, "role": "landmark", "label": "Water tower"},
            ],
            "proof_media": {proof_sha: {"credit": "analyst_a", "license": "CC-BY-4.0"}},
            "topics": ["Q110999040"],
            "license": "CC-BY-4.0",
            "origin": {"tool": "azimut", "url": "https://azimut.example/events/1"},
        },
    )
    src.osa_extensions = build_osa_extensions(
        {"azimut:verified": True},
        {
            "publisher": {
                "name": "Local Reporter",
                "platform": "telegram",
                "url": "https://t.me/localreporter",
            },
            "license": "CC-BY-4.0",
            "origin": {"tool": "azimut", "url": "https://azimut.example/src/1"},
            "media": {"credit": "Reporter", "license": "CC-BY-4.0"},
        },
    )
    db.commit()

    # Public anonymous JSON export.
    json_resp = client.get(f"/api/v1/events/{event_id}/osa")
    assert json_resp.status_code == 200, json_resp.text
    assert json_resp.headers["content-type"].startswith("application/json")
    assert f"event-{event_id}.osa.json" in json_resp.headers["content-disposition"]
    doc = json_resp.json()
    osa.validate(doc)
    assert INTERNAL_OSA_KEY not in json.dumps(doc)

    ev = doc["events"][0]
    assert ev["title"] == "Bridge strike"
    assert ev["azimut:case_ref"] == "alpha"
    assert ev["location"]["confidence"] == "certain"
    assert ev["location"]["radius_m"] == 30.0
    assert ev["location"]["footprint"]["type"] == "Polygon"
    assert len(ev["time"]) == 2
    assert ev["time"][0]["azimut:sun"] == "low"
    assert ev["proof"]["points"][0]["azimut:fov"] == 65
    assert ev["proof"]["media"][0]["credit"] == "analyst_a"
    assert doc["sources"][0]["azimut:verified"] is True
    assert doc["sources"][0]["publisher"]["name"] == "Local Reporter"
    assert doc["sources"][0]["media"]["credit"] == "Reporter"

    # ZIP export validates with osa.read_package and bundles both source and proof images.
    zip_resp = client.get(f"/api/v1/events/{event_id}/osa?format=zip")
    assert zip_resp.status_code == 200, zip_resp.text
    assert zip_resp.headers["content-type"].startswith("application/zip")
    assert f"event-{event_id}.osa.zip" in zip_resp.headers["content-disposition"]
    pkg_doc = osa.read_package(io.BytesIO(zip_resp.content))
    assert pkg_doc["events"][0]["id"] == ev["id"]


def test_export_single_event_visibility_and_exportability(
    db, regular_user, second_user, admin_user
):
    # Detected event: hidden from anonymous and strangers, accessible to owner (including via Bearer) and admin.
    detected = published_geo(db, regular_user, status=STATUS_DETECTED)
    detected.version_no = 0
    detected.geolocated_at = None
    detected.detected_at = datetime.now(UTC)
    db.commit()

    assert client.get(f"/api/v1/events/{detected.id}/osa").status_code == 404
    assert (
        client.get(
            f"/api/v1/events/{detected.id}/osa", headers=login_as(client, second_user)
        ).status_code
        == 404
    )
    client.cookies.clear()

    bearer = _mint_bearer(regular_user)
    owner_resp = client.get(f"/api/v1/events/{detected.id}/osa", headers=bearer)
    assert owner_resp.status_code == 200, owner_resp.text
    osa.validate(owner_resp.json())

    admin_resp = client.get(
        f"/api/v1/events/{detected.id}/osa", headers=login_as(client, admin_user)
    )
    assert admin_resp.status_code == 200
    client.cookies.clear()

    # Coordinate-less request returns 422 event_not_exportable to its owner.
    req = Event(
        owner_id=regular_user.id,
        title="Needs geolocation",
        coords=None,
        status=STATUS_REQUESTED,
        version_no=0,
        requested_at=datetime.now(UTC),
    )
    db.add(req)
    db.commit()
    unexportable = client.get(f"/api/v1/events/{req.id}/osa", headers=bearer)
    assert unexportable.status_code == 422
    assert unexportable.json()["detail"]["code"] == "event_not_exportable"


# Case export


def test_export_case_with_events_and_uncited_sources_and_empty_case(db, regular_user, conflict):
    created = _create_full_published_event(db, regular_user, conflict)
    event_id = uuid.UUID(created["id"])

    uncited_src = Source(
        title="Satellite lead",
        capture_device="satellite",
        osa_extensions={"azimut:lead": True},
    )
    uncited_src.links = [SourceLink(url="https://example.com/sat-lead")]
    db.add(uncited_src)
    db.flush()

    case = Case(
        owner_id=regular_user.id,
        title="Northern sector",
        **case_description("Scope of the northern sector."),
        osa_extensions=build_osa_extensions(
            {"azimut:folder": "north"},
            {"topics": ["Q110999040"], "tags": ["north-sector"], "license": "CC-BY-4.0"},
        ),
    )
    db.add(case)
    db.flush()
    db.add(CaseEvent(case_id=case.id, event_id=event_id))
    db.add(
        CaseSource(
            case_id=case.id,
            source_id=uncited_src.id,
            position=0,
            osa_extensions={"azimut:role": "background"},
        )
    )
    db.commit()

    resp = client.get(f"/api/v1/cases/{case.id}/osa")
    assert resp.status_code == 200, resp.text
    doc = resp.json()
    osa.validate(doc)
    assert len(doc["cases"]) == 1
    assert len(doc["events"]) == 1
    assert len(doc["sources"]) == 2
    assert doc["cases"][0]["azimut:folder"] == "north"
    assert doc["cases"][0]["topics"] == ["Q110999040"]
    assert doc["cases"][0]["tags"] == ["north-sector"]
    assert doc["cases"][0]["license"] == "CC-BY-4.0"
    assert doc["cases"][0]["sources"] == [{"id": str(uncited_src.id), "azimut:role": "background"}]

    zip_resp = client.get(f"/api/v1/cases/{case.id}/osa?format=zip")
    assert zip_resp.status_code == 200
    osa.read_package(io.BytesIO(zip_resp.content))

    # Empty case exports cleanly under OSA 0.5.0.
    empty_case = Case(
        owner_id=regular_user.id,
        title="Empty dossier",
        **case_description("No items yet."),
    )
    db.add(empty_case)
    db.commit()
    empty_resp = client.get(f"/api/v1/cases/{empty_case.id}/osa")
    assert empty_resp.status_code == 200, empty_resp.text
    empty_doc = empty_resp.json()
    osa.validate(empty_doc)
    assert empty_doc["events"] == []
    assert empty_doc["sources"] == []
    assert len(empty_doc["cases"]) == 1


# Bulk filtered export


def test_export_filtered_events_and_ids(db, regular_user, conflict):
    ev1 = _create_full_published_event(db, regular_user, conflict, title="River crossing alpha")
    ev2 = _create_full_published_event(db, regular_user, conflict, title="Depot strike beta")

    by_ids = client.get(f"/api/v1/events/osa?ids={ev1['id']}&ids={ev2['id']}")
    assert by_ids.status_code == 200, by_ids.text
    doc = by_ids.json()
    osa.validate(doc)
    assert len(doc["events"]) == 2

    by_query = client.get(f"/api/v1/events/osa?q=River&author={regular_user.username}")
    assert by_query.status_code == 200, by_query.text
    q_doc = by_query.json()
    osa.validate(q_doc)
    assert [e["title"] for e in q_doc["events"]] == ["River crossing alpha"]

    none_match = client.get("/api/v1/events/osa?q=nonexistenttermxyz")
    assert none_match.status_code == 422
    assert none_match.json()["detail"]["code"] == "no_exportable_events"


# Import, round-trip, conflict resolution, and Bearer auth


def test_import_osa_zip_round_trip_with_bearer_and_conflict_rules(db, regular_user, second_user):
    # Ensure a conflict with matching Wikidata QID exists so imported event publishes cleanly.
    conflict = Conflict(
        name=f"conflict-osa-{uuid.uuid4().hex[:8]}",
        wikidata_id=f"Q{uuid.uuid4().int % 9000000 + 1000000}",
        is_ongoing=True,
        origin="manual",
    )
    db.add(conflict)
    db.commit()
    try:
        created = _create_full_published_event(db, regular_user, conflict)
        event_id = uuid.UUID(created["id"])
        ev_row = db.get(Event, event_id)
        assert ev_row is not None
        src_row = ev_row.event_sources[0].source
        proof_sha = ev_row.media[0].sha256
        ev_row.osa_extensions = build_osa_extensions(
            {"azimut:tag": "v1"},
            {
                "location": {
                    "confidence": "certain",
                    "radius_m": 30.0,
                    "footprint": _POLYGON,
                },
                "time": [
                    {"value": "2026-05-01T10:00:00Z", "role": "occurred", "confidence": "probable"},
                    {"value": "2026-05-01", "role": "observed", "source": str(src_row.id)},
                ],
                "proof_points": [
                    {
                        "lat": 48.465,
                        "lng": 35.047,
                        "role": "camera",
                        "label": "Bridge approach",
                        "source": str(src_row.id),
                        "confidence": "certain",
                    },
                    {"lat": 48.466, "lng": 35.048, "role": "landmark", "label": "Water tower"},
                ],
                "proof_media": {proof_sha: {"credit": "Analyst A", "license": "CC-BY-4.0"}},
                "topics": [conflict.wikidata_id],
                "license": "CC-BY-4.0",
                "origin": {"tool": "azimut", "url": "https://azimut.example/events/1"},
            },
        )
        src_row.osa_extensions = build_osa_extensions(
            {"azimut:src": "orig"},
            {
                "publisher": {"name": "Local Reporter", "platform": "telegram"},
                "license": "CC-BY-4.0",
                "media": {"credit": "Reporter", "license": "CC-BY-4.0"},
            },
        )

        uncited = Source(title="Extra lead", osa_extensions={"azimut:extra": 1})
        uncited.links = [SourceLink(url="https://example.com/extra-lead")]
        db.add(uncited)
        db.flush()

        case = Case(
            owner_id=regular_user.id,
            title="Round-trip dossier",
            **case_description("Case notes for exchange."),
            osa_extensions=build_osa_extensions(
                {"azimut:case_meta": "keep"},
                {
                    "topics": [conflict.wikidata_id],
                    "tags": ["corridor"],
                    "license": "CC-BY-4.0",
                    "event_refs": {str(event_id): {"azimut:folder": "verified"}},
                },
            ),
        )
        db.add(case)
        db.flush()
        db.add(CaseEvent(case_id=case.id, event_id=event_id))
        db.add(
            CaseSource(
                case_id=case.id,
                source_id=uncited.id,
                position=0,
                osa_extensions={"azimut:ref": "pinned"},
            )
        )
        db.commit()

        # Export case as .osa.zip.
        zip_resp = client.get(f"/api/v1/cases/{case.id}/osa?format=zip")
        assert zip_resp.status_code == 200, zip_resp.text
        bundle_bytes = zip_resp.content
        exported_doc = osa.read_package(io.BytesIO(bundle_bytes))

        # Unauthenticated import is rejected.
        assert (
            client.post(
                "/api/v1/osa/import",
                content=bundle_bytes,
                headers={"Content-Type": "application/zip"},
            ).status_code
            == 401
        )

        # Import into second_user using a Bearer personal API token (no cookie / no CSRF).
        bearer = _mint_bearer(second_user)
        imp = client.post(
            "/api/v1/osa/import",
            files={"file": ("bundle.osa.zip", bundle_bytes, "application/zip")},
            headers=bearer,
        )
        assert imp.status_code == 200, imp.text
        result = imp.json()
        assert result["events"] == {"created": 1, "updated": 0, "skipped": 0}
        assert result["cases"] == {"created": 1, "updated": 0, "skipped": 0}
        assert result["sources"] == {"created": 2, "reused": 0}

        # Verify imported event is published (geolocated), carries extensions, media, and _osa passive fields.
        imported_event = (
            db.query(Event).filter(Event.owner_id == second_user.id, Event.osa_id == event_id).one()
        )
        assert imported_event.status == STATUS_GEOLOCATED
        assert imported_event.version_no == 1
        assert imported_event.osa_extensions["azimut:tag"] == "v1"
        assert len(imported_event.osa_extensions[INTERNAL_OSA_KEY]["time"]) == 2
        assert len(imported_event.osa_extensions[INTERNAL_OSA_KEY]["proof_points"]) == 2
        assert len(imported_event.media) == 1
        assert imported_event.event_sources[0].source.media is not None

        imported_case = (
            db.query(Case).filter(Case.owner_id == second_user.id, Case.osa_id == case.id).one()
        )
        assert imported_case.osa_extensions["azimut:case_meta"] == "keep"
        assert imported_case.osa_extensions[INTERNAL_OSA_KEY]["tags"] == ["corridor"]
        assert len(imported_case.case_sources) == 1
        assert imported_case.case_sources[0].osa_extensions == {"azimut:ref": "pinned"}

        # Re-export the imported case and confirm 100% lossless round-trip.
        re_export = client.get(f"/api/v1/cases/{imported_case.id}/osa", headers=bearer)
        assert re_export.status_code == 200, re_export.text
        re_doc = re_export.json()
        osa.validate(re_doc)
        assert INTERNAL_OSA_KEY not in json.dumps(re_doc)
        assert re_doc["cases"][0]["id"] == exported_doc["cases"][0]["id"]
        assert re_doc["cases"][0]["events"] == [{"id": str(event_id), "azimut:folder": "verified"}]
        assert re_doc["cases"][0]["topics"] == [conflict.wikidata_id]
        assert re_doc["cases"][0]["tags"] == ["corridor"]
        assert re_doc["cases"][0]["sources"][0]["azimut:ref"] == "pinned"
        assert re_doc["events"][0]["id"] == exported_doc["events"][0]["id"]
        assert re_doc["events"][0]["location"] == exported_doc["events"][0]["location"]
        assert re_doc["events"][0]["time"] == exported_doc["events"][0]["time"]
        assert (
            re_doc["events"][0]["proof"]["points"] == exported_doc["events"][0]["proof"]["points"]
        )
        assert re_doc["events"][0]["proof"]["media"][0]["credit"] == "Analyst A"
        assert re_doc["events"][0]["azimut:tag"] == "v1"

        re_sources = {s["id"]: s for s in re_doc["sources"]}
        assert re_sources[str(src_row.id)]["publisher"] == {
            "name": "Local Reporter",
            "platform": "telegram",
        }
        assert re_sources[str(src_row.id)]["media"]["credit"] == "Reporter"

        # Re-importing the exact same document (tie on updated_at) skips both event and case.
        tie = client.post("/api/v1/osa/import", json=exported_doc, headers=bearer)
        assert tie.status_code == 200, tie.text
        assert tie.json()["events"] == {"created": 0, "updated": 0, "skipped": 1}
        assert tie.json()["cases"] == {"created": 0, "updated": 0, "skipped": 1}

        # Importing a newer updated_at updates both and files a new EventVersion snapshot.
        newer_doc = json.loads(json.dumps(exported_doc))
        newer_ts = (datetime.now(UTC) + timedelta(hours=1)).isoformat().replace("+00:00", "Z")
        newer_doc["events"][0]["updated_at"] = newer_ts
        newer_doc["events"][0]["title"] = "Updated bridge strike"
        newer_doc["cases"][0]["updated_at"] = newer_ts
        newer_doc["cases"][0]["title"] = "Updated dossier"

        updated = client.post("/api/v1/osa/import", json=newer_doc, headers=bearer)
        assert updated.status_code == 200, updated.text
        assert updated.json()["events"] == {"created": 0, "updated": 1, "skipped": 0}
        assert updated.json()["cases"] == {"created": 0, "updated": 1, "skipped": 0}

        db.expire_all()
        reloaded = db.get(Event, imported_event.id)
        assert reloaded is not None
        assert reloaded.title == "Updated bridge strike"
        assert reloaded.version_no == 2
        versions_count = (
            db.query(EventVersion).filter(EventVersion.event_id == imported_event.id).count()
        )
        assert versions_count == 1
    finally:
        db.rollback()
        db.query(Conflict).filter(Conflict.id == conflict.id).delete(synchronize_session=False)
        db.commit()


def test_import_json_without_media_lands_as_detected_and_invalid_returns_422(db, regular_user):
    src_id = str(uuid.uuid4())
    ev_id = str(uuid.uuid4())
    doc = {
        "$schema": OSA_DOCUMENT_SCHEMA,
        "producer": {"tool": "azimut", "version": "1.0.0"},
        "created_at": "2026-05-01T12:00:00Z",
        "events": [
            {
                "id": ev_id,
                "title": "Link-only OSA event",
                "location": {"lat": 48.5, "lng": 35.1},
                "sources": [{"id": src_id, "role": "direct"}],
                "authors": [{"name": "external_analyst"}],
                "updated_at": "2026-05-01T12:00:00Z",
                "proof": {"text": "Observed **landmark** from link."},
            }
        ],
        "sources": [
            {
                "id": src_id,
                "links": [{"url": "https://example.com/post/42", "posted_at": "2026-05-01"}],
                "graphic": False,
            }
        ],
    }

    # Authenticated via session cookie + CSRF.
    resp = client.post("/api/v1/osa/import", json=doc, headers=login_as(client, regular_user))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["events"] == {"created": 1, "updated": 0, "skipped": 0}
    assert body["warnings"]

    row = (
        db.query(Event)
        .filter(Event.owner_id == regular_user.id, Event.osa_id == uuid.UUID(ev_id))
        .one()
    )
    assert row.status == STATUS_DETECTED
    assert row.version_no == 0

    # OSA 0.5.0 rejects withdrawn on events with 422 invalid_osa_document.
    withdrawn_doc = json.loads(json.dumps(doc))
    withdrawn_doc["events"][0]["withdrawn"] = {
        "at": "2026-05-02T00:00:00Z",
        "reason": "Retracted",
    }
    rejected_withdrawn = client.post(
        "/api/v1/osa/import",
        json=withdrawn_doc,
        headers=login_as(client, regular_user),
    )
    assert rejected_withdrawn.status_code == 422
    assert rejected_withdrawn.json()["detail"]["code"] == "invalid_osa_document"

    # Invalid OSA document returns 422 with structured OSA errors.
    bad = client.post(
        "/api/v1/osa/import",
        json={"events": [], "sources": []},
        headers=login_as(client, regular_user),
    )
    assert bad.status_code == 422
    detail = bad.json()["detail"]
    assert detail["code"] == "invalid_osa_document"
    assert detail["errors"]

    # Unsupported content type returns 415.
    wrong_ct = client.post(
        "/api/v1/osa/import",
        content=b"plain text",
        headers={**login_as(client, regular_user), "Content-Type": "text/plain"},
    )
    assert wrong_ct.status_code == 415
    assert wrong_ct.json()["detail"]["code"] == "unsupported_osa_media_type"


# Standalone source export and import


def test_export_standalone_source_json_zip_visibility_and_unexportable(
    db, regular_user, second_user, admin_user, conflict
):
    created = _create_full_published_event(db, regular_user, conflict)
    source_id = created["sources"][0]["id"]

    # Public source on a visible published event exports as valid OSA 0.5.0 JSON and ZIP.
    json_resp = client.get(f"/api/v1/sources/{source_id}/osa")
    assert json_resp.status_code == 200, json_resp.text
    assert json_resp.headers["content-type"].startswith("application/json")
    assert f"source-{source_id}.osa.json" in json_resp.headers["content-disposition"]
    doc = json_resp.json()
    osa.validate(doc)
    assert doc["$schema"] == OSA_DOCUMENT_SCHEMA
    assert doc["events"] == []
    assert "cases" not in doc
    assert len(doc["sources"]) == 1
    assert doc["sources"][0]["title"] == "Dashcam footage"

    zip_resp = client.get(f"/api/v1/sources/{source_id}/osa?format=zip")
    assert zip_resp.status_code == 200, zip_resp.text
    assert zip_resp.headers["content-type"].startswith("application/zip")
    assert f"source-{source_id}.osa.zip" in zip_resp.headers["content-disposition"]
    pkg_doc = osa.read_package(io.BytesIO(zip_resp.content))
    assert pkg_doc["events"] == []
    assert len(pkg_doc["sources"]) == 1

    # Source attached only to a private detected event is hidden from anonymous and strangers,
    # readable by its owner and admins.
    detected = published_geo(db, regular_user, status=STATUS_DETECTED)
    detected.version_no = 0
    detected.geolocated_at = None
    detected.detected_at = datetime.now(UTC)
    db.commit()
    detected_src_id = detected.event_sources[0].source_id

    assert client.get(f"/api/v1/sources/{detected_src_id}/osa").status_code == 404
    assert (
        client.get(
            f"/api/v1/sources/{detected_src_id}/osa",
            headers=login_as(client, second_user),
        ).status_code
        == 404
    )
    client.cookies.clear()

    owner_resp = client.get(
        f"/api/v1/sources/{detected_src_id}/osa",
        headers=login_as(client, regular_user),
    )
    assert owner_resp.status_code == 200, owner_resp.text
    osa.validate(owner_resp.json())
    client.cookies.clear()

    admin_resp = client.get(
        f"/api/v1/sources/{detected_src_id}/osa",
        headers=login_as(client, admin_user),
    )
    assert admin_resp.status_code == 200, admin_resp.text
    client.cookies.clear()

    # Source attached to a visible case exports publicly.
    case_src = Source(title="Case-only lead", capture_device="satellite")
    case_src.links = [SourceLink(url="https://example.com/case-lead")]
    db.add(case_src)
    db.flush()
    case = Case(
        owner_id=regular_user.id,
        title="Source visibility case",
        **case_description("Case holding one collected source."),
    )
    db.add(case)
    db.flush()
    db.add(CaseSource(case_id=case.id, source_id=case_src.id, position=0))
    db.commit()

    case_src_resp = client.get(f"/api/v1/sources/{case_src.id}/osa")
    assert case_src_resp.status_code == 200, case_src_resp.text
    osa.validate(case_src_resp.json())

    # Unattached source returns 404 to non-admins; a bare source with neither links nor media
    # returns 422 source_not_exportable when visible to an admin.
    bare_src = Source(title="Bare source")
    db.add(bare_src)
    db.commit()
    assert client.get(f"/api/v1/sources/{bare_src.id}/osa").status_code == 404
    bare_admin = client.get(
        f"/api/v1/sources/{bare_src.id}/osa",
        headers=login_as(client, admin_user),
    )
    assert bare_admin.status_code == 422
    assert bare_admin.json()["detail"]["code"] == "source_not_exportable"
    client.cookies.clear()


def test_import_standalone_source_document_creates_and_reuses(db, regular_user):
    standalone_id = str(uuid.uuid4())
    doc = {
        "$schema": OSA_DOCUMENT_SCHEMA,
        "producer": {"tool": "azimut", "version": "1.0.0"},
        "created_at": "2026-05-01T12:00:00Z",
        "events": [],
        "sources": [
            {
                "id": standalone_id,
                "title": "Standalone lead",
                "links": [{"url": "https://example.com/standalone/1"}],
                "graphic": False,
                "publisher": {"name": "@leadchannel", "platform": "telegram"},
            }
        ],
    }

    resp = client.post("/api/v1/osa/import", json=doc, headers=login_as(client, regular_user))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["events"] == {"created": 0, "updated": 0, "skipped": 0}
    assert body["cases"] == {"created": 0, "updated": 0, "skipped": 0}
    assert body["sources"] == {"created": 1, "reused": 0}

    created_row = db.query(Source).filter(Source.osa_id == uuid.UUID(standalone_id)).one()
    assert created_row.title == "Standalone lead"
    assert created_row.osa_extensions[INTERNAL_OSA_KEY]["publisher"] == {
        "name": "@leadchannel",
        "platform": "telegram",
    }

    # Attach the source to a case owned by regular_user and re-import to verify reuse.
    case = Case(
        owner_id=regular_user.id,
        title="Standalone reuse case",
        **case_description("Holds standalone source."),
    )
    db.add(case)
    db.flush()
    db.add(CaseSource(case_id=case.id, source_id=created_row.id, position=0))
    db.commit()

    doc["sources"][0]["title"] = "Updated standalone lead"
    reimport = client.post("/api/v1/osa/import", json=doc, headers=login_as(client, regular_user))
    assert reimport.status_code == 200, reimport.text
    assert reimport.json()["sources"] == {"created": 0, "reused": 1}
    db.expire_all()
    refreshed = db.get(Source, created_row.id)
    assert refreshed is not None
    assert refreshed.title == "Updated standalone lead"

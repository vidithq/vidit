"""Integration tests for OSA 0.5.0 export/import endpoints and Bearer token exchange."""

from __future__ import annotations

import hashlib
import io
import json
import uuid
from datetime import UTC, datetime, timedelta

import osa
from PIL import Image

from app.models.case import Case, CaseEvent, CaseSource
from app.models.conflict import Conflict
from app.models.event import (
    STATUS_CLOSED,
    STATUS_DETECTED,
    STATUS_GEOLOCATED,
    STATUS_REQUESTED,
    Event,
    EventGeolocator,
    EventVersion,
)
from app.models.media import Media
from app.models.source import Source, SourceLink
from app.models.user import User
from app.services.osa.export import OSA_DOCUMENT_SCHEMA
from app.services.osa.extensions import INTERNAL_OSA_KEY, build_osa_extensions
from app.services.osa.package import build_osa_zip
from tests._fixtures import case_description, client, make_event, storage_key, stored_keys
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


def test_export_single_event_zip_bypasses_gzip_while_json_compresses(db, regular_user, conflict):
    """Streamed .osa.zip bypasses GZipMiddleware and keeps Content-Length, while JSON compresses."""
    created = _create_full_published_event(db, regular_user, conflict)
    event_id = uuid.UUID(created["id"])
    event = db.get(Event, event_id)
    assert event is not None
    # Ensure JSON body exceeds the 1000-byte GZip minimum_size threshold.
    event.proof = f"{event.proof}<p>{'Matched road landmark along the northern ridge. ' * 30}</p>"
    db.commit()

    zip_resp = client.get(
        f"/api/v1/events/{event_id}/osa?format=zip",
        headers={"Accept-Encoding": "gzip"},
    )
    assert zip_resp.status_code == 200, zip_resp.text
    assert zip_resp.headers["content-type"].startswith("application/zip")
    assert "content-encoding" not in zip_resp.headers
    assert "content-length" in zip_resp.headers
    assert int(zip_resp.headers["content-length"]) == len(zip_resp.content)
    osa.read_package(io.BytesIO(zip_resp.content))

    json_resp = client.get(
        f"/api/v1/events/{event_id}/osa",
        headers={"Accept-Encoding": "gzip"},
    )
    assert json_resp.status_code == 200, json_resp.text
    assert json_resp.headers.get("content-encoding") == "gzip"
    osa.validate(json_resp.json())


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
    req = make_event(
        db,
        author=regular_user,
        lat=None,
        lng=None,
        occurred_date=None,
        title="Needs geolocation",
        status=STATUS_REQUESTED,
        source_url=None,
    )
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
    assert row.origin == "azimut"
    assert row.version_no == 0

    detail = client.get(f"/api/v1/events/{row.id}")
    assert detail.status_code == 200
    assert detail.json()["origin"] == "azimut"
    assert detail.json()["origin_url"] is None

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


def _make_jpeg(rgb: tuple[int, int, int]) -> tuple[bytes, str]:
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), rgb).save(buf, format="JPEG")
    raw = buf.getvalue()
    return raw, hashlib.sha256(raw).hexdigest()


def _media_doc(digest: str, filename: str) -> dict[str, object]:
    return {"sha256": digest, "mime": "image/jpeg", "filename": filename}


def test_osa_reimport_sweeps_replaced_media_and_promotes_detected(db, regular_user, conflict):
    proof1_bytes, proof1_sha = _make_jpeg((220, 20, 20))
    proof2_bytes, proof2_sha = _make_jpeg((20, 220, 20))
    proof3_bytes, proof3_sha = _make_jpeg((20, 20, 220))
    src1_bytes, src1_sha = _make_jpeg((200, 180, 10))
    src2_bytes, src2_sha = _make_jpeg((10, 180, 200))
    dropped_ev_bytes, dropped_ev_sha = _make_jpeg((150, 30, 150))
    dropped_case_bytes, dropped_case_sha = _make_jpeg((60, 60, 60))

    ev_uuid = str(uuid.uuid4())
    case_uuid = str(uuid.uuid4())
    reused_src_uuid = str(uuid.uuid4())
    dropped_ev_src_uuid = str(uuid.uuid4())
    dropped_case_src_uuid = str(uuid.uuid4())
    t1 = "2026-05-01T10:00:00Z"
    t2 = "2026-05-01T11:00:00Z"
    t3 = "2026-05-01T12:00:00Z"
    t4 = "2026-05-01T13:00:00Z"
    headers = login_as(client, regular_user)

    # 1. Initial ZIP without conflict topic -> detected event with proof + source + case source media.
    doc1 = {
        "$schema": OSA_DOCUMENT_SCHEMA,
        "producer": {"tool": "azimut", "version": "1.0.0"},
        "created_at": t1,
        "events": [
            {
                "id": ev_uuid,
                "title": "Bridge convoy",
                "location": {"lat": 48.5, "lng": 35.1},
                "sources": [
                    {"id": reused_src_uuid, "role": "direct"},
                    {"id": dropped_ev_src_uuid, "role": "context"},
                ],
                "authors": [{"name": "analyst"}],
                "updated_at": t1,
                "proof": {
                    "text": "Initial proof.",
                    "media": [_media_doc(proof1_sha, "proof1.jpg")],
                },
            }
        ],
        "cases": [
            {
                "id": case_uuid,
                "title": "Dossier one",
                "description": "Case notes",
                "events": [{"id": ev_uuid}],
                "sources": [{"id": dropped_case_src_uuid}],
                "updated_at": t1,
            }
        ],
        "sources": [
            {
                "id": reused_src_uuid,
                "title": "Primary clip",
                "capture_device": "smartphone",
                "links": [{"url": "https://example.com/primary"}],
                "graphic": False,
                "media": _media_doc(src1_sha, "src1.jpg"),
            },
            {
                "id": dropped_ev_src_uuid,
                "title": "Secondary clip",
                "capture_device": "smartphone",
                "links": [{"url": "https://example.com/secondary"}],
                "graphic": False,
                "media": _media_doc(dropped_ev_sha, "drop_ev.jpg"),
            },
            {
                "id": dropped_case_src_uuid,
                "title": "Case-only clip",
                "capture_device": "smartphone",
                "links": [{"url": "https://example.com/case-only"}],
                "graphic": False,
                "media": _media_doc(dropped_case_sha, "drop_case.jpg"),
            },
        ],
    }
    zip1 = build_osa_zip(
        doc1,
        {
            proof1_sha: (proof1_bytes, "image/jpeg"),
            src1_sha: (src1_bytes, "image/jpeg"),
            dropped_ev_sha: (dropped_ev_bytes, "image/jpeg"),
            dropped_case_sha: (dropped_case_bytes, "image/jpeg"),
        },
    )
    r1 = client.post(
        "/api/v1/osa/import",
        files={"file": ("v1.osa.zip", zip1, "application/zip")},
        headers=headers,
    )
    assert r1.status_code == 200, r1.text
    ev_row = (
        db.query(Event)
        .filter(Event.owner_id == regular_user.id, Event.osa_id == uuid.UUID(ev_uuid))
        .one()
    )
    assert ev_row.status == STATUS_DETECTED
    assert ev_row.version_no == 0
    ev_row_id = ev_row.id
    proof1_url = ev_row.media[0].storage_url
    src1_row = db.query(Source).filter(Source.osa_id == uuid.UUID(reused_src_uuid)).one()
    src1_row_id = src1_row.id
    assert src1_row.media is not None
    src1_url = src1_row.media.storage_url
    drop_ev_src_row = db.query(Source).filter(Source.osa_id == uuid.UUID(dropped_ev_src_uuid)).one()
    drop_ev_src_id = drop_ev_src_row.id
    assert drop_ev_src_row.media is not None
    drop_ev_url = drop_ev_src_row.media.storage_url
    drop_case_src_row = (
        db.query(Source).filter(Source.osa_id == uuid.UUID(dropped_case_src_uuid)).one()
    )
    drop_case_src_id = drop_case_src_row.id
    assert drop_case_src_row.media is not None
    drop_case_url = drop_case_src_row.media.storage_url

    keys_before = stored_keys()
    for url in (proof1_url, src1_url, drop_ev_url, drop_case_url):
        assert storage_key(url) in keys_before

    # 2. Re-import detected event with replaced proof + source media and dropped event/case sources.
    doc2 = {
        "$schema": OSA_DOCUMENT_SCHEMA,
        "producer": {"tool": "azimut", "version": "1.0.0"},
        "created_at": t2,
        "events": [
            {
                "id": ev_uuid,
                "title": "Bridge convoy updated",
                "location": {"lat": 48.5, "lng": 35.1},
                "sources": [{"id": reused_src_uuid, "role": "direct"}],
                "authors": [{"name": "analyst"}],
                "updated_at": t2,
                "proof": {
                    "text": "Updated proof.",
                    "media": [_media_doc(proof2_sha, "proof2.jpg")],
                },
            }
        ],
        "cases": [
            {
                "id": case_uuid,
                "title": "Dossier one",
                "description": "Case notes",
                "events": [{"id": ev_uuid}],
                "updated_at": t2,
            }
        ],
        "sources": [
            {
                "id": reused_src_uuid,
                "title": "Primary clip replaced",
                "capture_device": "smartphone",
                "links": [{"url": "https://example.com/primary"}],
                "graphic": False,
                "media": _media_doc(src2_sha, "src2.jpg"),
            }
        ],
    }
    zip2 = build_osa_zip(
        doc2,
        {
            proof2_sha: (proof2_bytes, "image/jpeg"),
            src2_sha: (src2_bytes, "image/jpeg"),
        },
    )
    r2 = client.post(
        "/api/v1/osa/import",
        files={"file": ("v2.osa.zip", zip2, "application/zip")},
        headers=headers,
    )
    assert r2.status_code == 200, r2.text
    assert r2.json()["events"] == {"created": 0, "updated": 1, "skipped": 0}
    assert r2.json()["cases"] == {"created": 0, "updated": 1, "skipped": 0}

    db.expire_all()
    assert db.query(Media).filter(Media.storage_url == proof1_url).count() == 0
    assert db.get(Source, drop_ev_src_id) is None
    assert db.get(Source, drop_case_src_id) is None
    ev_row = db.get(Event, ev_row_id)
    assert ev_row is not None
    assert len(ev_row.media) == 1
    proof2_url = ev_row.media[0].storage_url
    src1_row = db.get(Source, src1_row_id)
    assert src1_row is not None and src1_row.media is not None
    src2_url = src1_row.media.storage_url

    keys_after_v2 = stored_keys()
    for dropped_url in (proof1_url, src1_url, drop_ev_url, drop_case_url):
        assert storage_key(dropped_url) not in keys_after_v2
    assert storage_key(proof2_url) in keys_after_v2
    assert storage_key(src2_url) in keys_after_v2

    # 3. Re-import with conflict_id -> promotes detected event to geolocated and credits owner.
    doc3 = json.loads(json.dumps(doc2))
    doc3["created_at"] = t3
    doc3["events"][0]["updated_at"] = t3
    doc3["events"][0]["time"] = [{"value": "2026-05-01T10:00:00Z", "role": "occurred"}]
    zip3 = build_osa_zip(doc3, {})
    r3 = client.post(
        "/api/v1/osa/import",
        params={"conflict_id": str(conflict.id)},
        files={"file": ("v3.osa.zip", zip3, "application/zip")},
        headers=headers,
    )
    assert r3.status_code == 200, r3.text
    db.expire_all()
    ev_row = db.get(Event, ev_row_id)
    assert ev_row is not None
    assert ev_row.status == STATUS_GEOLOCATED
    assert ev_row.version_no == 1
    assert (
        db.query(EventVersion)
        .filter(EventVersion.event_id == ev_row_id, EventVersion.version_no == 0)
        .count()
        == 1
    )
    assert (
        db.query(EventGeolocator)
        .filter(EventGeolocator.event_id == ev_row_id, EventGeolocator.user_id == regular_user.id)
        .count()
        == 1
    )

    # 4. Re-import geolocated event replacing proof2 with proof3 preserves history-pinned proof2.
    doc4 = json.loads(json.dumps(doc3))
    doc4["created_at"] = t4
    doc4["events"][0]["updated_at"] = t4
    doc4["events"][0]["proof"] = {
        "text": "Follow-up proof.",
        "media": [_media_doc(proof3_sha, "proof3.jpg")],
    }
    zip4 = build_osa_zip(doc4, {proof3_sha: (proof3_bytes, "image/jpeg")})
    r4 = client.post(
        "/api/v1/osa/import",
        files={"file": ("v4.osa.zip", zip4, "application/zip")},
        headers=headers,
    )
    assert r4.status_code == 200, r4.text
    db.expire_all()
    keys_after_v4 = stored_keys()
    assert storage_key(proof2_url) in keys_after_v4
    assert db.query(Media).filter(Media.storage_url == proof2_url).count() == 1
    assert (
        db.query(EventGeolocator)
        .filter(EventGeolocator.event_id == ev_row_id, EventGeolocator.user_id == regular_user.id)
        .count()
        == 1
    )


def test_osa_reimport_skips_closed_withheld_and_soft_deleted_collisions(db, regular_user):
    closed_uuid = str(uuid.uuid4())
    withheld_uuid = str(uuid.uuid4())
    deleted_uuid = str(uuid.uuid4())
    withheld_case_uuid = str(uuid.uuid4())
    src_uuid = str(uuid.uuid4())
    t1 = "2026-05-01T10:00:00Z"
    t2 = "2026-05-01T11:00:00Z"

    def _event_entry(ev_id: str, title: str, ts: str) -> dict[str, object]:
        return {
            "id": ev_id,
            "title": title,
            "location": {"lat": 48.5, "lng": 35.1},
            "sources": [{"id": src_uuid, "role": "direct"}],
            "authors": [{"name": "analyst"}],
            "updated_at": ts,
            "proof": {"text": "Note."},
        }

    shared_source = {
        "id": src_uuid,
        "links": [{"url": "https://example.com/shared-src"}],
        "graphic": False,
    }
    doc1 = {
        "$schema": OSA_DOCUMENT_SCHEMA,
        "producer": {"tool": "azimut", "version": "1.0.0"},
        "created_at": t1,
        "events": [
            _event_entry(closed_uuid, "Original closed", t1),
            _event_entry(withheld_uuid, "Original withheld", t1),
            _event_entry(deleted_uuid, "Original deleted", t1),
        ],
        "cases": [
            {
                "id": withheld_case_uuid,
                "title": "Original withheld case",
                "description": "Note",
                "events": [{"id": closed_uuid}],
                "updated_at": t1,
            }
        ],
        "sources": [shared_source],
    }
    headers = login_as(client, regular_user)
    r1 = client.post("/api/v1/osa/import", json=doc1, headers=headers)
    assert r1.status_code == 200, r1.text

    now = datetime.now(UTC)
    closed_ev = db.query(Event).filter(Event.osa_id == uuid.UUID(closed_uuid)).one()
    closed_ev.status = STATUS_CLOSED
    closed_ev.before_closed_status = STATUS_DETECTED
    closed_ev.closed_at = now
    closed_ev.close_reason = "retracted"

    withheld_ev = db.query(Event).filter(Event.osa_id == uuid.UUID(withheld_uuid)).one()
    withheld_ev.hidden_at = now

    deleted_ev = db.query(Event).filter(Event.osa_id == uuid.UUID(deleted_uuid)).one()
    deleted_ev.deleted_at = now

    withheld_case = db.query(Case).filter(Case.osa_id == uuid.UUID(withheld_case_uuid)).one()
    withheld_case.hidden_at = now
    db.commit()

    doc2 = {
        "$schema": OSA_DOCUMENT_SCHEMA,
        "producer": {"tool": "azimut", "version": "1.0.0"},
        "created_at": t2,
        "events": [
            _event_entry(closed_uuid, "Attempt overwrite closed", t2),
            _event_entry(withheld_uuid, "Attempt overwrite withheld", t2),
            _event_entry(deleted_uuid, "Attempt overwrite deleted", t2),
        ],
        "cases": [
            {
                "id": withheld_case_uuid,
                "title": "Attempt overwrite withheld case",
                "description": "Updated",
                "events": [{"id": closed_uuid}],
                "updated_at": t2,
            }
        ],
        "sources": [shared_source],
    }
    r2 = client.post("/api/v1/osa/import", json=doc2, headers=headers)
    assert r2.status_code == 200, r2.text
    assert r2.json()["events"] == {"created": 0, "updated": 0, "skipped": 3}
    assert r2.json()["cases"] == {"created": 0, "updated": 0, "skipped": 1}

    db.expire_all()
    assert db.get(Event, closed_ev.id).title == "Original closed"  # type: ignore[union-attr]
    assert db.get(Event, withheld_ev.id).title == "Original withheld"  # type: ignore[union-attr]
    assert db.get(Event, deleted_ev.id).title == "Original deleted"  # type: ignore[union-attr]
    assert db.get(Case, withheld_case.id).title == "Original withheld case"  # type: ignore[union-attr]


def test_export_filtered_events_supports_handle_search_and_status(
    db, regular_user, second_user, conflict
):
    _create_full_published_event(db, regular_user, conflict, title="First analyst hit")
    _create_full_published_event(db, second_user, conflict, title="Second analyst hit")

    by_handle = client.get(f"/api/v1/events/osa?q=@{second_user.username}")
    assert by_handle.status_code == 200, by_handle.text
    doc = by_handle.json()
    osa.validate(doc)
    assert [e["title"] for e in doc["events"]] == ["Second analyst hit"]

    detected = published_geo(db, regular_user, status=STATUS_DETECTED)
    detected.version_no = 0
    detected.geolocated_at = None
    detected.detected_at = datetime.now(UTC)
    db.commit()

    by_status = client.get(
        "/api/v1/events/osa?status=detected",
        headers=login_as(client, regular_user),
    )
    assert by_status.status_code == 200, by_status.text
    assert [e["id"] for e in by_status.json()["events"]] == [str(detected.id)]


def test_import_multipart_closes_all_uploaded_file_handles(regular_user, monkeypatch):
    from starlette.datastructures import FormData

    closed_parts: list[list[str]] = []
    real_close = FormData.close

    async def spy_close(self):
        closed_parts.append([k for k, v in self.multi_items() if hasattr(v, "read")])
        await real_close(self)

    monkeypatch.setattr(FormData, "close", spy_close)
    headers = login_as(client, regular_user)

    missing = client.post(
        "/api/v1/osa/import",
        files=[("wrong", ("bad.json", b"{}", "application/json"))],
        headers=headers,
    )
    assert missing.status_code == 422

    extra = client.post(
        "/api/v1/osa/import",
        files=[
            ("file", ("bad.json", b"{}", "application/json")),
            ("extra", ("orphan.bin", b"extra", "application/octet-stream")),
        ],
        headers=headers,
    )
    assert extra.status_code == 422
    assert closed_parts == [["wrong"], ["file", "extra"]]


def test_export_zip_streams_multi_media_via_disk_temp_file_and_unlinks(
    db, regular_user, conflict, monkeypatch
):
    from pathlib import Path

    from app.services.osa import export as export_mod

    created = _create_full_published_event(db, regular_user, conflict, title="Streamed ZIP test")
    event_id = created["id"]

    created_paths: list[Path] = []
    real_writer = export_mod.write_osa_zip_to_temp_file

    def _spy_writer(*args, **kwargs):
        path = real_writer(*args, **kwargs)
        created_paths.append(path)
        assert path.exists()
        return path

    monkeypatch.setattr(export_mod, "write_osa_zip_to_temp_file", _spy_writer)

    resp = client.get(f"/api/v1/events/{event_id}/osa?format=zip")
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("application/zip")
    assert resp.headers["content-disposition"] == f'attachment; filename="event-{event_id}.osa.zip"'
    assert len(created_paths) == 1
    assert not created_paths[0].exists()

    pkg_doc = osa.read_package(io.BytesIO(resp.content))
    assert pkg_doc["events"][0]["id"] == event_id
    assert pkg_doc["sources"][0]["media"]["sha256"]
    assert pkg_doc["events"][0]["proof"]["media"][0]["sha256"]


def test_import_sets_event_origin_from_event_origin_or_producer_and_keeps_it_immutable(
    db, regular_user
):
    headers = login_as(client, regular_user)
    src_id = str(uuid.uuid4())
    ev_osa_id = str(uuid.uuid4())
    ev_azimut_origin_id = str(uuid.uuid4())
    ev_other_origin_id = str(uuid.uuid4())

    doc_generic = {
        "$schema": OSA_DOCUMENT_SCHEMA,
        "producer": {"tool": "bellingcat", "version": "1.0.0"},
        "created_at": "2026-05-01T12:00:00Z",
        "events": [
            {
                "id": ev_osa_id,
                "title": "Generic OSA import",
                "location": {"lat": 48.5, "lng": 35.1},
                "sources": [{"id": src_id, "role": "direct"}],
                "authors": [{"name": "external_analyst"}],
                "updated_at": "2026-05-01T12:00:00Z",
            },
            {
                "id": ev_azimut_origin_id,
                "title": "Event origin Azimut under generic producer",
                "location": {"lat": 48.6, "lng": 35.2},
                "sources": [{"id": src_id, "role": "direct"}],
                "authors": [{"name": "external_analyst"}],
                "updated_at": "2026-05-01T12:00:00Z",
                "origin": {"tool": "azimut"},
            },
        ],
        "sources": [
            {
                "id": src_id,
                "links": [{"url": "https://example.com/post/origin-test"}],
                "graphic": False,
            }
        ],
    }

    resp = client.post("/api/v1/osa/import", json=doc_generic, headers=headers)
    assert resp.status_code == 200, resp.text

    doc_azimut_producer_other_origin = {
        "$schema": OSA_DOCUMENT_SCHEMA,
        "producer": {"tool": "azimut", "version": "1.0.0"},
        "created_at": "2026-05-02T12:00:00Z",
        "events": [
            {
                "id": ev_other_origin_id,
                "title": "Explicit non-Azimut event origin",
                "location": {"lat": 48.7, "lng": 35.3},
                "sources": [{"id": src_id, "role": "direct"}],
                "authors": [{"name": "external_analyst"}],
                "updated_at": "2026-05-02T12:00:00Z",
                "origin": {"tool": "external_tool"},
            },
            {
                "id": ev_osa_id,
                "title": "Generic OSA import updated from Azimut",
                "location": {"lat": 48.5, "lng": 35.1},
                "sources": [{"id": src_id, "role": "direct"}],
                "authors": [{"name": "external_analyst"}],
                "updated_at": "2026-05-03T12:00:00Z",
                "origin": {"tool": "azimut"},
            },
        ],
        "sources": doc_generic["sources"],
    }

    resp2 = client.post(
        "/api/v1/osa/import", json=doc_azimut_producer_other_origin, headers=headers
    )
    assert resp2.status_code == 200, resp2.text

    rows = {
        str(row.osa_id): row.origin
        for row in db.query(Event)
        .filter(
            Event.owner_id == regular_user.id,
            Event.osa_id.in_(
                [
                    uuid.UUID(ev_osa_id),
                    uuid.UUID(ev_azimut_origin_id),
                    uuid.UUID(ev_other_origin_id),
                ]
            ),
        )
        .all()
    }
    assert rows == {
        ev_osa_id: "osa",
        ev_azimut_origin_id: "azimut",
        ev_other_origin_id: "osa",
    }


def test_import_sources_only_osa_creates_and_reuses_standalone_sources(db, regular_user, conflict):
    """Importing an OSA document with unreferenced sources creates standalone sources owned by the
    caller, reuses them on re-import, and populates result IDs across events, drafts, cases, and
    standalone sources."""
    headers = login_as(client, regular_user)
    standalone_osa_id = str(uuid.uuid4())
    doc = {
        "$schema": OSA_DOCUMENT_SCHEMA,
        "producer": {"tool": "azimut", "version": "1.0.0"},
        "created_at": "2026-06-01T12:00:00Z",
        "events": [],
        "sources": [
            {
                "id": standalone_osa_id,
                "title": "Standalone OSA clip",
                "capture_device": "drone",
                "links": [{"url": "https://t.me/osa_standalone/1"}],
                "graphic": False,
            }
        ],
    }
    osa.validate(doc)

    first = client.post("/api/v1/osa/import", json=doc, headers=headers)
    assert first.status_code == 200, first.text
    body1 = first.json()
    assert body1["sources"] == {"created": 1, "reused": 0}
    assert len(body1["created_source_ids"]) == 1
    assert body1["created_event_ids"] == []
    assert body1["draft_event_ids"] == []
    assert body1["created_case_ids"] == []

    source_id = body1["created_source_ids"][0]
    row = db.get(Source, uuid.UUID(source_id))
    assert row is not None
    assert row.is_standalone is True
    assert row.owner_id == regular_user.id

    # Publicly readable as a standalone source.
    client.cookies.clear()
    detail = client.get(f"/api/v1/sources/{source_id}")
    assert detail.status_code == 200
    assert detail.json()["title"] == "Standalone OSA clip"

    # Re-importing reuses the standalone source without duplicating.
    doc["sources"][0]["title"] = "Standalone OSA clip updated"
    second = client.post("/api/v1/osa/import", json=doc, headers=login_as(client, regular_user))
    assert second.status_code == 200, second.text
    body2 = second.json()
    assert body2["sources"] == {"created": 0, "reused": 1}
    assert body2["created_source_ids"] == [source_id]
    db.expire_all()
    assert db.get(Source, uuid.UUID(source_id)).title == "Standalone OSA clip updated"

    # Soft-deleted standalone source is not reused on re-import; a fresh row is created.
    db.get(Source, uuid.UUID(source_id)).deleted_at = datetime.now(UTC)
    db.commit()
    third = client.post("/api/v1/osa/import", json=doc, headers=login_as(client, regular_user))
    assert third.status_code == 200, third.text
    body3 = third.json()
    assert body3["sources"] == {"created": 1, "reused": 0}
    assert body3["created_source_ids"] != [source_id]

    # Mixed import populates created_event_ids, draft_event_ids, created_case_ids, created_source_ids.
    img_buf = io.BytesIO()
    Image.new("RGB", (4, 4), color=(10, 20, 30)).save(img_buf, format="PNG")
    img_bytes = img_buf.getvalue()
    img_sha = hashlib.sha256(img_bytes).hexdigest()

    ev_pub_id = str(uuid.uuid4())
    ev_draft_id = str(uuid.uuid4())
    ev_src_id = str(uuid.uuid4())
    extra_standalone_id = str(uuid.uuid4())
    case_osa_id = str(uuid.uuid4())
    mixed_doc = {
        "$schema": OSA_DOCUMENT_SCHEMA,
        "producer": {"tool": "azimut", "version": "1.0.0"},
        "created_at": "2026-06-02T12:00:00Z",
        "events": [
            {
                "id": ev_pub_id,
                "title": "Published OSA event",
                "location": {"lat": 48.5, "lng": 35.1},
                "sources": [{"id": ev_src_id, "role": "direct"}],
                "proof": {
                    "text": "Matched skyline.",
                    "media": [{"sha256": img_sha, "mime": "image/png", "filename": "proof.png"}],
                },
                "authors": [{"name": "analyst"}],
                "updated_at": "2026-06-02T12:00:00Z",
            },
            {
                "id": ev_draft_id,
                "title": "Draft OSA event",
                "location": {"lat": 48.6, "lng": 35.2},
                "sources": [{"id": ev_src_id, "role": "direct"}],
                "authors": [{"name": "analyst"}],
                "updated_at": "2026-06-02T12:00:00Z",
            },
        ],
        "cases": [
            {
                "id": case_osa_id,
                "title": "Imported case",
                "description": "Case description.",
                "events": [{"id": ev_pub_id}],
                "updated_at": "2026-06-02T12:00:00Z",
            }
        ],
        "sources": [
            {
                "id": ev_src_id,
                "links": [{"url": "https://t.me/osa_mixed/1"}],
                "media": [{"sha256": img_sha, "mime": "image/png", "filename": "clip.png"}][0],
                "graphic": False,
            },
            {
                "id": extra_standalone_id,
                "title": "Unreferenced standalone",
                "links": [{"url": "https://t.me/osa_mixed/2"}],
                "graphic": False,
            },
        ],
    }
    osa.validate(mixed_doc)
    zip_bytes = build_osa_zip(mixed_doc, {img_sha: (img_bytes, "image/png")})
    mixed_resp = client.post(
        "/api/v1/osa/import",
        params={"conflict_id": str(conflict.id)},
        files={"file": ("mixed.osa.zip", zip_bytes, "application/zip")},
        headers=login_as(client, regular_user),
    )
    assert mixed_resp.status_code == 200, mixed_resp.text
    mixed_body = mixed_resp.json()
    assert len(mixed_body["created_event_ids"]) == 1
    assert len(mixed_body["draft_event_ids"]) == 1
    assert len(mixed_body["created_case_ids"]) == 1
    assert len(mixed_body["created_source_ids"]) == 1
    assert mixed_body["events"] == {"created": 2, "updated": 0, "skipped": 0}
    assert mixed_body["cases"] == {"created": 1, "updated": 0, "skipped": 0}

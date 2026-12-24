"""Integration tests for OSA 0.5.0 export/import endpoints and Bearer token exchange."""

from __future__ import annotations

import hashlib
import io
import json
import uuid
import zipfile
from datetime import UTC, datetime, timedelta

import osa

from app.models.case import Case, CaseEvent, CaseSource
from app.models.conflict import Conflict
from app.models.event import (
    STATUS_CLOSED,
    STATUS_DRAFT,
    STATUS_GEOLOCATED,
    Event,
    EventGeolocator,
    EventVersion,
)
from app.models.media import Media
from app.models.source import Source, SourceLink
from app.models.user import User
from app.services.osa.export import OSA_DOCUMENT_SCHEMA
from app.services.osa.extensions import INTERNAL_OSA_KEY, build_osa_extensions
from tests._fixtures import (
    TINY_MP4,
    bearer,
    case_description,
    client,
    make_event,
    mint_api_token,
    storage_key,
    stored_keys,
)
from tests._osa import (
    POLYGON,
    build_osa_zip,
    case_entry,
    event_entry,
    image_bytes,
    media_entry,
    osa_doc,
    rich_event_passive,
    rich_source_passive,
    source_entry,
)
from tests.conftest import login_as
from tests.events._helpers import filed_source, staged_proof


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
        {"azimut:case_ref": "alpha"}, rich_event_passive(src_export_id, proof_sha)
    )
    src.osa_extensions = build_osa_extensions({"azimut:verified": True}, rich_source_passive())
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

    # Files are identified by digest only: no export names a media address.
    for exported in (doc, pkg_doc):
        media = [s["media"] for s in exported["sources"] if s.get("media")] + [
            m for e in exported["events"] for m in e["proof"].get("media", [])
        ]
        assert media
        assert all("url" not in m for m in media)


def test_streamed_zip_export_holds_no_database_connection_while_sending(db, regular_user, conflict):
    import anyio

    from app.database import engine
    from app.main import app

    created = _create_full_published_event(db, regular_user, conflict)
    db.close()
    baseline = engine.pool.checkedout()
    checked_out_while_sending: list[int] = []
    received: list[bytes] = []

    async def _receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def _send(message):
        if message["type"] == "http.response.body":
            checked_out_while_sending.append(engine.pool.checkedout())
            received.append(message.get("body", b""))

    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.4"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": f"/api/v1/events/{created['id']}/osa",
        "raw_path": f"/api/v1/events/{created['id']}/osa".encode(),
        "query_string": b"format=zip",
        "root_path": "",
        "headers": [(b"host", b"testserver")],
        "client": ("127.0.0.1", 50000),
        "server": ("testserver", 80),
    }
    anyio.run(app, scope, _receive, _send)

    assert len(checked_out_while_sending) > 2
    assert checked_out_while_sending == [baseline] * len(checked_out_while_sending)
    with zipfile.ZipFile(io.BytesIO(b"".join(received))) as bundle:
        assert bundle.testzip() is None


def test_export_zip_over_the_media_cap_answers_before_streaming(
    db, regular_user, conflict, monkeypatch
):
    from app.services.osa import export as export_mod

    created = _create_full_published_event(db, regular_user, conflict)
    monkeypatch.setattr(export_mod, "MAX_OSA_EXPORT_MEDIA_BYTES", 1)

    resp = client.get(f"/api/v1/events/{created['id']}/osa?format=zip")
    assert resp.status_code == 413
    assert resp.json()["detail"] == {
        "code": "osa_export_too_large",
        "message": "This export is too large for one package. Narrow the selection or export JSON.",
    }


def test_export_single_event_zip_bypasses_gzip_while_json_compresses(db, regular_user, conflict):
    """Streamed .osa.zip bypasses GZipMiddleware and sends no Content-Length, while JSON compresses."""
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
    assert "content-length" not in zip_resp.headers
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
    detected = make_event(db, author=regular_user, status=STATUS_DRAFT)

    assert client.get(f"/api/v1/events/{detected.id}/osa").status_code == 404
    assert (
        client.get(
            f"/api/v1/events/{detected.id}/osa", headers=login_as(client, second_user)
        ).status_code
        == 404
    )
    client.cookies.clear()

    auth = bearer(mint_api_token(regular_user)["token"])
    owner_resp = client.get(f"/api/v1/events/{detected.id}/osa", headers=auth)
    assert owner_resp.status_code == 200, owner_resp.text
    osa.validate(owner_resp.json())

    admin_resp = client.get(
        f"/api/v1/events/{detected.id}/osa", headers=login_as(client, admin_user)
    )
    assert admin_resp.status_code == 200
    client.cookies.clear()

    # Coordinate-less detection returns 422 event_not_exportable to its owner.
    undated = make_event(
        db,
        author=regular_user,
        lat=None,
        lng=None,
        occurred_date=None,
        title="Needs coordinates",
        status=STATUS_DRAFT,
        source_url=None,
    )
    unexportable = client.get(f"/api/v1/events/{undated.id}/osa", headers=auth)
    assert unexportable.status_code == 422
    assert unexportable.json()["detail"]["code"] == "event_not_exportable"


# Case export


def test_export_case_with_events_and_uncited_sources_and_empty_case(db, regular_user, conflict):
    created = _create_full_published_event(db, regular_user, conflict)
    event_id = uuid.UUID(created["id"])

    uncited_src = Source(
        owner_id=regular_user.id,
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


def test_import_osa_zip_round_trip_with_bearer_and_conflict_rules(
    db, regular_user, second_user, make_conflict
):
    # A conflict with a matching Wikidata QID lets the imported event publish.
    conflict = make_conflict(wikidata_id=f"Q{uuid.uuid4().int % 9000000 + 1000000}")
    created = _create_full_published_event(db, regular_user, conflict)
    event_id = uuid.UUID(created["id"])
    ev_row = db.get(Event, event_id)
    assert ev_row is not None
    src_row = ev_row.event_sources[0].source
    proof_sha = ev_row.media[0].sha256
    ev_row.osa_extensions = build_osa_extensions(
        {"azimut:tag": "v1"},
        rich_event_passive(str(src_row.id), proof_sha, topics=[conflict.wikidata_id]),
    )
    src_row.osa_extensions = build_osa_extensions({"azimut:src": "orig"}, rich_source_passive())

    uncited = Source(
        owner_id=regular_user.id,
        title="Extra lead",
        osa_extensions={"azimut:extra": 1},
    )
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
    with zipfile.ZipFile(io.BytesIO(bundle_bytes)) as bundle:
        assert bundle.testzip() is None
        assert f"files/{proof_sha}.jpg" in bundle.namelist()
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
    auth = bearer(mint_api_token(second_user)["token"])
    imp = client.post(
        "/api/v1/osa/import",
        files={"file": ("bundle.osa.zip", bundle_bytes, "application/zip")},
        headers=auth,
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

    # Re-export keeps the ids the first export gave.
    re_export = client.get(f"/api/v1/cases/{imported_case.id}/osa", headers=auth)
    assert re_export.status_code == 200, re_export.text
    re_doc = re_export.json()
    assert re_doc["cases"][0]["id"] == exported_doc["cases"][0]["id"]
    assert re_doc["events"][0]["id"] == exported_doc["events"][0]["id"]
    assert {s["id"] for s in re_doc["sources"]} == {s["id"] for s in exported_doc["sources"]}

    # Re-importing the exact same document (tie on updated_at) skips both event and case.
    tie = client.post("/api/v1/osa/import", json=exported_doc, headers=auth)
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

    updated = client.post("/api/v1/osa/import", json=newer_doc, headers=auth)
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


def test_import_then_export_keeps_every_osa_field(db, regular_user):
    src_a_id = str(uuid.uuid4())
    src_b_id = str(uuid.uuid4())
    ev_id = str(uuid.uuid4())
    case_id = str(uuid.uuid4())
    src_sha = hashlib.sha256(TINY_MP4).hexdigest()
    orig_src_sha = hashlib.sha256(b"orig-source-bytes").hexdigest()
    proof_bytes, proof_sha = image_bytes((90, 140, 200), "PNG")

    incoming = osa_doc(
        created_at="2026-11-08T12:00:00Z",
        cases=[
            case_entry(
                case_id,
                title="Northern river depot strike",
                description="Investigation into depot strikes.",
                events=[{"id": ev_id, "azimut:folder": "verified"}],
                sources=[{"id": src_b_id, "azimut:folder": "leads"}],
                created_at="2026-03-14T10:00:00Z",
                updated_at="2026-11-08T11:55:00Z",
                topics=["Q110999040"],
                tags=["logistics", "march-2026"],
                license="CC-BY-4.0",
                origin={"tool": "azimut", "url": "https://platform.example/cases/42"},
                authors=[{"name": "Field Collective", "url": "https://collective.example"}],
                **{"azimut:folders": ["verified", "leads"]},
            )
        ],
        events=[
            event_entry(
                ev_id,
                [src_a_id],
                title="Strike on a depot north of the river",
                updated_at="2026-11-07T08:58:00Z",
                location={
                    "lat": 48.5123,
                    "lng": 35.0456,
                    "confidence": "certain",
                    "radius_m": 50,
                    "footprint": POLYGON,
                    "example:method": "satellite_match",
                },
                time=[
                    {"value": "2026-03-14~", "role": "occurred", "confidence": "probable"},
                    {
                        "value": "2026-03-14T08:30:00Z",
                        "role": "observed",
                        "source": src_a_id,
                        "confidence": "possible",
                    },
                    {"value": "2026-03-10/2026-03-12", "role": "valid", "confidence": "certain"},
                ],
                proof={
                    "text": "The water tower and the rail spur match the satellite view.",
                    "media": [
                        {
                            **media_entry(proof_sha, "match.png", "image/png"),
                            "credit": "analyst_a",
                            "license": "CC-BY-4.0",
                        }
                    ],
                    "points": [
                        {
                            "lat": 48.5101,
                            "lng": 35.0402,
                            "role": "camera",
                            "label": "Filming position",
                            "source": src_a_id,
                            "confidence": "probable",
                        },
                        {
                            "lat": 48.513,
                            "lng": 35.047,
                            "role": "landmark",
                            "label": "Water tower",
                            "confidence": "certain",
                        },
                        {
                            "lat": 48.5188,
                            "lng": 35.0391,
                            "role": "candidate",
                            "label": "Second depot ruled out",
                            "confidence": "refuted",
                        },
                    ],
                },
                topics=["Q110999040"],
                tags=["strike", "depot"],
                license="CC0-1.0",
                origin={"tool": "example", "url": "https://platform.example/events/1842"},
                authors=[{"name": "analyst_a", "example:role": "lead"}],
                **{"example:review": {"state": "checked"}},
            )
        ],
        sources=[
            {
                "id": src_a_id,
                "links": [
                    {
                        "url": "https://t.me/channel/1234",
                        "posted_at": "2026-03-14T09:12:00Z",
                        "archive": {
                            "url": "https://web.archive.org/web/20260314101500/https://t.me/channel/1234",
                            "provider": "wayback",
                            "archived_at": "2026-03-14T10:15:00Z",
                        },
                    }
                ],
                "media": {
                    **media_entry(src_sha, "1234.mp4", "video/mp4"),
                    "original_sha256": orig_src_sha,
                    "credit": "@channel",
                    "license": "http://rightsstatements.org/vocab/UND/1.0/",
                },
                "graphic": False,
                "capture_device": "smartphone",
                "publisher": {
                    "name": "@channel",
                    "platform": "telegram",
                    "url": "https://t.me/channel",
                },
                "title": "Video of the strike",
                "tags": ["video"],
                "license": "CC-BY-NC-4.0",
                "origin": {"tool": "example", "url": "https://platform.example/sources/3309"},
                "example:views": 18400,
            },
            source_entry(
                src_b_id,
                "https://t.me/channel/1240",
                posted_at="2026-03-14",
                publisher={"name": "@channel", "platform": "telegram"},
                title="Uncited collected lead",
            ),
        ],
    )
    osa.validate(incoming)
    package = build_osa_zip(
        incoming, {src_sha: (TINY_MP4, "video/mp4"), proof_sha: (proof_bytes, "image/png")}
    )

    headers = login_as(client, regular_user)
    imported = client.post(
        "/api/v1/osa/import",
        files={"file": ("bundle.osa.zip", package, "application/zip")},
        headers=headers,
    )
    assert imported.status_code == 200, imported.text
    case_row = db.query(Case).filter(Case.osa_id == uuid.UUID(case_id)).one()

    resp = client.get(f"/api/v1/cases/{case_row.id}/osa", headers=headers)
    assert resp.status_code == 200, resp.text
    exported = resp.json()
    osa.validate(exported)
    assert INTERNAL_OSA_KEY not in json.dumps(exported)

    case_doc = incoming["cases"][0]
    out_case = exported["cases"][0]
    assert out_case["id"] == case_id
    assert out_case["events"] == [{"id": ev_id, "azimut:folder": "verified"}]
    assert out_case["sources"] == [{"id": src_b_id, "azimut:folder": "leads"}]
    assert out_case["topics"] == ["Q110999040"]
    assert out_case["tags"] == ["logistics", "march-2026"]
    assert out_case["license"] == "CC-BY-4.0"
    assert out_case["origin"] == case_doc["origin"]
    assert out_case["azimut:folders"] == ["verified", "leads"]
    assert out_case["authors"][0] == case_doc["authors"][0]
    assert [author["name"] for author in out_case["authors"][1:]] == [regular_user.username]

    ev_doc = incoming["events"][0]
    out_ev = exported["events"][0]
    assert out_ev["location"] == ev_doc["location"]
    assert out_ev["time"] == ev_doc["time"]
    assert out_ev["proof"]["points"] == ev_doc["proof"]["points"]
    assert out_ev["proof"]["media"][0]["credit"] == "analyst_a"
    assert out_ev["proof"]["media"][0]["license"] == "CC-BY-4.0"
    assert out_ev["topics"] == ["Q110999040"]
    assert sorted(out_ev["tags"]) == ["depot", "strike"]
    assert out_ev["license"] == "CC0-1.0"
    assert out_ev["origin"] == ev_doc["origin"]
    assert out_ev["example:review"] == {"state": "checked"}
    assert out_ev["authors"][0] == ev_doc["authors"][0]
    assert [author["name"] for author in out_ev["authors"][1:]] == [regular_user.username]

    src_a_doc = incoming["sources"][0]
    out_sources = {s["id"]: s for s in exported["sources"]}
    assert out_sources[src_a_id]["publisher"] == src_a_doc["publisher"]
    assert out_sources[src_a_id]["license"] == "CC-BY-NC-4.0"
    assert out_sources[src_a_id]["origin"] == src_a_doc["origin"]
    assert out_sources[src_a_id]["media"]["credit"] == "@channel"
    assert out_sources[src_a_id]["media"]["license"] == "http://rightsstatements.org/vocab/UND/1.0/"
    assert out_sources[src_a_id]["media"]["original_sha256"] == orig_src_sha
    assert out_sources[src_a_id]["example:views"] == 18400
    assert out_sources[src_b_id]["publisher"] == {"name": "@channel", "platform": "telegram"}
    assert out_sources[src_b_id]["links"][0]["posted_at"] == "2026-03-14"
    assert "graphic" not in out_sources[src_b_id]

    src_a = db.query(Source).filter(Source.osa_id == uuid.UUID(src_a_id)).one()
    assert src_a.captured_at == datetime(2026, 3, 14, 8, 30, tzinfo=UTC)


def test_import_json_without_media_lands_as_detected_and_invalid_returns_422(db, regular_user):
    src_id = str(uuid.uuid4())
    ev_id = str(uuid.uuid4())
    doc = osa_doc(
        events=[
            event_entry(
                ev_id,
                [src_id],
                title="Link-only OSA event",
                proof={"text": "Observed **landmark** from link."},
            )
        ],
        sources=[source_entry(src_id, "https://example.com/post/42", posted_at="2026-05-01")],
    )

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
    assert row.status == STATUS_DRAFT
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

    # Draft v0 source exports publicly for anonymous readers, strangers, owner, and admins.
    detected = make_event(db, author=regular_user, status=STATUS_DRAFT)
    detected_src_id = detected.event_sources[0].source_id

    anon_draft = client.get(f"/api/v1/sources/{detected_src_id}/osa")
    assert anon_draft.status_code == 200, anon_draft.text
    osa.validate(anon_draft.json())
    assert anon_draft.json()["sources"][0]["vidit:version_no"] == 0
    assert (
        client.get(
            f"/api/v1/sources/{detected_src_id}/osa",
            headers=login_as(client, second_user),
        ).status_code
        == 200
    )
    client.cookies.clear()

    # Withholding the source hides it from anonymous, strangers, and owner; admins still read it.
    db.get(Source, detected_src_id).hidden_at = datetime.now(UTC)
    db.commit()
    assert client.get(f"/api/v1/sources/{detected_src_id}/osa").status_code == 404
    assert (
        client.get(
            f"/api/v1/sources/{detected_src_id}/osa",
            headers=login_as(client, second_user),
        ).status_code
        == 404
    )
    client.cookies.clear()
    assert (
        client.get(
            f"/api/v1/sources/{detected_src_id}/osa",
            headers=login_as(client, regular_user),
        ).status_code
        == 404
    )
    client.cookies.clear()

    admin_resp = client.get(
        f"/api/v1/sources/{detected_src_id}/osa",
        headers=login_as(client, admin_user),
    )
    assert admin_resp.status_code == 200, admin_resp.text
    client.cookies.clear()

    # Source attached to a visible case exports publicly.
    case_src = Source(
        owner_id=regular_user.id,
        title="Case-only lead",
        capture_device="satellite",
    )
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

    # A bare source with neither links nor media returns 422 source_not_exportable when visible.
    bare_src = Source(owner_id=regular_user.id, title="Bare source")
    db.add(bare_src)
    db.commit()
    bare_resp = client.get(f"/api/v1/sources/{bare_src.id}/osa")
    assert bare_resp.status_code == 422
    assert bare_resp.json()["detail"]["code"] == "source_not_exportable"


def test_osa_reimport_sweeps_replaced_media_and_promotes_detected(db, regular_user, conflict):
    proof1_bytes, proof1_sha = image_bytes((220, 20, 20))
    proof2_bytes, proof2_sha = image_bytes((20, 220, 20))
    proof3_bytes, proof3_sha = image_bytes((20, 20, 220))
    src1_bytes, src1_sha = image_bytes((200, 180, 10))
    src2_bytes, src2_sha = image_bytes((10, 180, 200))
    dropped_ev_bytes, dropped_ev_sha = image_bytes((150, 30, 150))
    dropped_case_bytes, dropped_case_sha = image_bytes((60, 60, 60))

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
    doc1 = osa_doc(
        created_at=t1,
        events=[
            event_entry(
                ev_uuid,
                [reused_src_uuid, {"id": dropped_ev_src_uuid, "role": "context"}],
                title="Bridge convoy",
                updated_at=t1,
                proof={
                    "text": "Initial proof.",
                    "media": [media_entry(proof1_sha, "proof1.jpg")],
                },
            )
        ],
        cases=[
            case_entry(
                case_uuid,
                title="Dossier one",
                updated_at=t1,
                events=[{"id": ev_uuid}],
                sources=[{"id": dropped_case_src_uuid}],
            )
        ],
        sources=[
            source_entry(
                reused_src_uuid,
                "https://example.com/primary",
                title="Primary clip",
                capture_device="smartphone",
                media=media_entry(src1_sha, "src1.jpg"),
            ),
            source_entry(
                dropped_ev_src_uuid,
                "https://example.com/secondary",
                title="Secondary clip",
                capture_device="smartphone",
                media=media_entry(dropped_ev_sha, "drop_ev.jpg"),
            ),
            source_entry(
                dropped_case_src_uuid,
                "https://example.com/case-only",
                title="Case-only clip",
                capture_device="smartphone",
                media=media_entry(dropped_case_sha, "drop_case.jpg"),
            ),
        ],
    )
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
    assert ev_row.status == STATUS_DRAFT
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
    doc2 = osa_doc(
        created_at=t2,
        events=[
            event_entry(
                ev_uuid,
                [reused_src_uuid],
                title="Bridge convoy updated",
                updated_at=t2,
                proof={
                    "text": "Updated proof.",
                    "media": [media_entry(proof2_sha, "proof2.jpg")],
                },
            )
        ],
        cases=[case_entry(case_uuid, title="Dossier one", updated_at=t2, events=[{"id": ev_uuid}])],
        sources=[
            source_entry(
                reused_src_uuid,
                "https://example.com/primary",
                title="Primary clip replaced",
                capture_device="smartphone",
                media=media_entry(src2_sha, "src2.jpg"),
            )
        ],
    )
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
    # Detaching sources on event or case re-import leaves the source rows intact.
    assert db.get(Source, drop_ev_src_id) is not None
    assert db.get(Source, drop_case_src_id) is not None
    ev_row = db.get(Event, ev_row_id)
    assert ev_row is not None
    assert len(ev_row.media) == 1
    proof2_url = ev_row.media[0].storage_url
    src1_row = db.get(Source, src1_row_id)
    assert src1_row is not None and src1_row.media is not None
    src2_url = src1_row.media.storage_url

    keys_after_v2 = stored_keys()
    for replaced_url in (proof1_url, src1_url):
        assert storage_key(replaced_url) not in keys_after_v2
    for retained_url in (drop_ev_url, drop_case_url, proof2_url, src2_url):
        assert storage_key(retained_url) in keys_after_v2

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
        "media": [media_entry(proof3_sha, "proof3.jpg")],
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
        return event_entry(ev_id, [src_uuid], title=title, updated_at=ts, proof={"text": "Note."})

    shared_source = source_entry(src_uuid, "https://example.com/shared-src")
    doc1 = osa_doc(
        created_at=t1,
        events=[
            _event_entry(closed_uuid, "Original closed", t1),
            _event_entry(withheld_uuid, "Original withheld", t1),
            _event_entry(deleted_uuid, "Original deleted", t1),
        ],
        cases=[
            case_entry(
                withheld_case_uuid,
                title="Original withheld case",
                description="Note",
                updated_at=t1,
                events=[{"id": closed_uuid}],
            )
        ],
        sources=[shared_source],
    )
    headers = login_as(client, regular_user)
    r1 = client.post("/api/v1/osa/import", json=doc1, headers=headers)
    assert r1.status_code == 200, r1.text

    now = datetime.now(UTC)
    closed_ev = db.query(Event).filter(Event.osa_id == uuid.UUID(closed_uuid)).one()
    closed_ev.status = STATUS_CLOSED
    closed_ev.closed_at = now
    closed_ev.close_reason = "retracted"

    withheld_ev = db.query(Event).filter(Event.osa_id == uuid.UUID(withheld_uuid)).one()
    withheld_ev.hidden_at = now

    deleted_ev = db.query(Event).filter(Event.osa_id == uuid.UUID(deleted_uuid)).one()
    deleted_ev.deleted_at = now

    withheld_case = db.query(Case).filter(Case.osa_id == uuid.UUID(withheld_case_uuid)).one()
    withheld_case.hidden_at = now
    db.commit()

    doc2 = osa_doc(
        created_at=t2,
        events=[
            _event_entry(closed_uuid, "Attempt overwrite closed", t2),
            _event_entry(withheld_uuid, "Attempt overwrite withheld", t2),
            _event_entry(deleted_uuid, "Attempt overwrite deleted", t2),
        ],
        cases=[
            case_entry(
                withheld_case_uuid,
                title="Attempt overwrite withheld case",
                description="Updated",
                updated_at=t2,
                events=[{"id": closed_uuid}],
            )
        ],
        sources=[shared_source],
    )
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

    detected = make_event(db, author=regular_user, status=STATUS_DRAFT)

    by_status = client.get(
        "/api/v1/events/osa?status=draft",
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


def test_import_sets_event_origin_from_event_origin_or_producer_and_keeps_it_immutable(
    db, regular_user
):
    headers = login_as(client, regular_user)
    src_id = str(uuid.uuid4())
    ev_osa_id = str(uuid.uuid4())
    ev_azimut_origin_id = str(uuid.uuid4())
    ev_other_origin_id = str(uuid.uuid4())

    doc_generic = osa_doc(
        producer="bellingcat",
        events=[
            event_entry(ev_osa_id, [src_id], title="Generic OSA import"),
            event_entry(
                ev_azimut_origin_id,
                [src_id],
                title="Event origin Azimut under generic producer",
                lat=48.6,
                lng=35.2,
                origin={"tool": "azimut"},
            ),
        ],
        sources=[source_entry(src_id, "https://example.com/post/origin-test")],
    )

    resp = client.post("/api/v1/osa/import", json=doc_generic, headers=headers)
    assert resp.status_code == 200, resp.text

    doc_azimut_producer_other_origin = osa_doc(
        created_at="2026-05-02T12:00:00Z",
        events=[
            event_entry(
                ev_other_origin_id,
                [src_id],
                title="Explicit non-Azimut event origin",
                updated_at="2026-05-02T12:00:00Z",
                lat=48.7,
                lng=35.3,
                origin={"tool": "external_tool"},
            ),
            event_entry(
                ev_osa_id,
                [src_id],
                title="Generic OSA import updated from Azimut",
                updated_at="2026-05-03T12:00:00Z",
                origin={"tool": "azimut"},
            ),
        ],
        sources=doc_generic["sources"],
    )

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
    doc = osa_doc(
        created_at="2026-06-01T12:00:00Z",
        sources=[
            source_entry(
                standalone_osa_id,
                "https://t.me/osa_standalone/1",
                title="Standalone OSA clip",
                capture_device="drone",
            )
        ],
    )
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
    assert row.version_no == 1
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
    img_bytes, img_sha = image_bytes((10, 20, 30), "PNG")

    ev_pub_id = str(uuid.uuid4())
    ev_draft_id = str(uuid.uuid4())
    ev_src_id = str(uuid.uuid4())
    extra_standalone_id = str(uuid.uuid4())
    case_osa_id = str(uuid.uuid4())
    ts = "2026-06-02T12:00:00Z"
    mixed_doc = osa_doc(
        created_at=ts,
        events=[
            event_entry(
                ev_pub_id,
                [ev_src_id],
                title="Published OSA event",
                updated_at=ts,
                proof={
                    "text": "Matched skyline.",
                    "media": [media_entry(img_sha, "proof.png", "image/png")],
                },
            ),
            event_entry(
                ev_draft_id,
                [ev_src_id],
                title="Draft OSA event",
                updated_at=ts,
                lat=48.6,
                lng=35.2,
            ),
        ],
        cases=[
            case_entry(
                case_osa_id,
                title="Imported case",
                description="Case description.",
                updated_at=ts,
                events=[{"id": ev_pub_id}],
            )
        ],
        sources=[
            source_entry(
                ev_src_id,
                "https://t.me/osa_mixed/1",
                media=media_entry(img_sha, "clip.png", "image/png"),
            ),
            source_entry(
                extra_standalone_id,
                "https://t.me/osa_mixed/2",
                title="Unreferenced standalone",
            ),
        ],
    )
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


def test_osa_draft_only_source_starts_at_v0_exports_and_promotes_on_geolocated_import(
    db, regular_user, conflict
):
    """A new source attached only to a draft OSA event starts at v0, round-trips through OSA
    export with vidit:version_no == 0, and advances to v1 when a geolocated event cites it."""
    headers = login_as(client, regular_user)
    draft_ev_osa_id = str(uuid.uuid4())
    draft_src_osa_id = str(uuid.uuid4())
    ts = "2026-06-02T12:00:00Z"
    draft_doc = osa_doc(
        created_at=ts,
        events=[
            event_entry(
                draft_ev_osa_id,
                [draft_src_osa_id],
                title="Draft OSA event",
                updated_at=ts,
                lat=48.6,
                lng=35.2,
            )
        ],
        sources=[
            source_entry(
                draft_src_osa_id,
                "https://t.me/osa_v0_roundtrip/1",
                title="Draft OSA clip",
            )
        ],
    )
    osa.validate(draft_doc)

    imported = client.post(
        "/api/v1/osa/import",
        params={"conflict_id": str(conflict.id)},
        json=draft_doc,
        headers=headers,
    )
    assert imported.status_code == 200, imported.text
    row = (
        db.query(Source)
        .filter(Source.owner_id == regular_user.id, Source.osa_id == uuid.UUID(draft_src_osa_id))
        .one()
    )
    assert row.version_no == 0

    # Exporting the v0 source produces a valid OSA document carrying vidit:version_no == 0.
    exported = client.get(f"/api/v1/sources/{row.id}/osa")
    assert exported.status_code == 200, exported.text
    exported_doc = exported.json()
    osa.validate(exported_doc)
    assert exported_doc["sources"][0]["vidit:version_no"] == 0

    # Importing a geolocated event that cites the same OSA source promotes it to v1.
    proof_bytes, proof_sha = image_bytes((120, 180, 90))
    src_bytes, src_sha = image_bytes((90, 120, 180))
    geo_ev_osa_id = str(uuid.uuid4())
    geo_doc = osa_doc(
        created_at="2026-06-03T12:00:00Z",
        events=[
            event_entry(
                geo_ev_osa_id,
                [draft_src_osa_id],
                title="Geolocated OSA event",
                updated_at="2026-06-03T12:00:00Z",
                lat=48.6,
                lng=35.2,
                proof={
                    "text": "Matched on imagery.",
                    "media": [media_entry(proof_sha, "proof.png", "image/png")],
                },
            )
        ],
        sources=[
            source_entry(
                draft_src_osa_id,
                "https://t.me/osa_v0_roundtrip/1",
                title="Draft OSA clip",
                media=media_entry(src_sha, "clip.png", "image/png"),
            )
        ],
    )
    osa.validate(geo_doc)
    zip_bytes = build_osa_zip(
        geo_doc,
        {
            proof_sha: (proof_bytes, "image/png"),
            src_sha: (src_bytes, "image/png"),
        },
    )
    promoted = client.post(
        "/api/v1/osa/import",
        params={"conflict_id": str(conflict.id)},
        files={"file": ("geo.osa.zip", zip_bytes, "application/zip")},
        headers=login_as(client, regular_user),
    )
    assert promoted.status_code == 200, promoted.text
    assert len(promoted.json()["created_event_ids"]) == 1
    db.expire_all()
    assert db.get(Source, row.id).version_no == 1


def test_osa_import_fallback_reuses_owner_media_source_without_mutating_and_stays_same_owner(
    db, regular_user, second_user, conflict
):
    """When an OSA source carries no matching osa_id/id, import falls back to same-owner media
    digest matching (preferring v1+ over v0), cites the matched head without overwriting curated
    fields or re-uploading media, and never matches another analyst's source."""
    from app.services.storage import content_sha256, prepare_media

    src_bytes, raw_sha = image_bytes((110, 160, 210), "JPEG")
    proof_bytes, proof_sha = image_bytes((210, 160, 110), "PNG")
    cleaned_sha = content_sha256(
        prepare_media(src_bytes, "image/jpeg", produce_derivatives=False).cleaned
    )
    t0 = datetime(2026, 4, 1, 10, 0, tzinfo=UTC)

    older_v0 = Source(
        owner_id=regular_user.id,
        version_no=0,
        title="Draft v0 copy",
        created_at=t0,
        links=[SourceLink(url="https://t.me/osa_dedup/v0")],
        media=Media(
            storage_url="https://cdn.example/osa-v0.jpg",
            kind="image",
            sha256=cleaned_sha,
            original_sha256=raw_sha,
            mime="image/jpeg",
        ),
    )
    curated_v1 = Source(
        owner_id=regular_user.id,
        version_no=1,
        title="Curated drone footage",
        capture_device="drone",
        created_at=t0 + timedelta(hours=1),
        links=[SourceLink(url="https://t.me/osa_dedup/curated")],
        media=Media(
            storage_url="https://cdn.example/osa-curated.jpg",
            kind="image",
            sha256=cleaned_sha,
            original_sha256=raw_sha,
            mime="image/jpeg",
        ),
    )
    db.add_all([older_v0, curated_v1])
    db.commit()
    curated_id = curated_v1.id
    before_keys = stored_keys()

    ev_osa_id = str(uuid.uuid4())
    unseen_src_id = str(uuid.uuid4())
    ts = "2026-06-10T12:00:00Z"
    doc = osa_doc(
        created_at=ts,
        events=[
            event_entry(
                ev_osa_id,
                [unseen_src_id],
                title="Fallback media reuse event",
                updated_at=ts,
                proof={
                    "text": "Confirmed against imagery.",
                    "media": [media_entry(proof_sha, "proof.png", "image/png")],
                },
            )
        ],
        sources=[
            source_entry(
                unseen_src_id,
                "https://t.me/osa_dedup/import-link",
                title="Unedited OSA title",
                capture_device="smartphone",
                media=media_entry(raw_sha, "clip.jpg", "image/jpeg"),
            )
        ],
    )
    osa.validate(doc)
    zip_bytes = build_osa_zip(
        doc,
        {
            raw_sha: (src_bytes, "image/jpeg"),
            proof_sha: (proof_bytes, "image/png"),
        },
    )

    resp = client.post(
        "/api/v1/osa/import",
        params={"conflict_id": str(conflict.id)},
        files={"file": ("fallback.osa.zip", zip_bytes, "application/zip")},
        headers=login_as(client, regular_user),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["sources"] == {"created": 0, "reused": 1}
    client.cookies.clear()

    db.expire_all()
    imported_ev = (
        db.query(Event)
        .filter(Event.owner_id == regular_user.id, Event.osa_id == uuid.UUID(ev_osa_id))
        .one()
    )
    assert [es.source_id for es in imported_ev.event_sources] == [curated_id]
    kept = db.get(Source, curated_id)
    assert kept is not None
    assert kept.title == "Curated drone footage"
    assert kept.capture_device == "drone"
    assert [sl.url for sl in kept.links] == ["https://t.me/osa_dedup/curated"]
    assert kept.version_no == 1
    # Only the proof image landed in storage; no duplicate source media was uploaded.
    new_keys = stored_keys() - before_keys
    assert len(new_keys) == 1

    # Another analyst importing the exact same package creates their own source.
    other_resp = client.post(
        "/api/v1/osa/import",
        params={"conflict_id": str(conflict.id)},
        files={"file": ("fallback-other.osa.zip", zip_bytes, "application/zip")},
        headers=login_as(client, second_user),
    )
    assert other_resp.status_code == 200, other_resp.text
    assert other_resp.json()["sources"] == {"created": 1, "reused": 0}
    client.cookies.clear()

    other_ev = (
        db.query(Event)
        .filter(Event.owner_id == second_user.id, Event.osa_id == uuid.UUID(ev_osa_id))
        .one()
    )
    assert other_ev.event_sources[0].source_id != curated_id
    assert other_ev.event_sources[0].source.owner_id == second_user.id


def test_osa_import_fallback_link_only_normalizes_and_guards_distinct_media(
    db, regular_user, conflict
):
    """Link-only OSA fallback matches normalized URL preferring v1+, never merges differing
    media hashes on URL alone, and treats multi-media URL matches as ambiguous."""
    img1_bytes, img1_sha = image_bytes((30, 90, 200), "PNG")
    img2_bytes, img2_sha = image_bytes((200, 90, 30), "PNG")
    t0 = datetime(2026, 4, 1, 10, 0, tzinfo=UTC)

    v0_link = Source(
        owner_id=regular_user.id,
        version_no=0,
        title="Draft link",
        created_at=t0,
        links=[SourceLink(url="http://example.com/osa-link/77")],
    )
    v1_link = Source(
        owner_id=regular_user.id,
        version_no=1,
        title="Curated link head",
        created_at=t0 + timedelta(hours=1),
        links=[SourceLink(url="https://www.Example.COM/osa-link/77/")],
    )
    media_a = Source(
        owner_id=regular_user.id,
        version_no=1,
        title="Album photo 1",
        links=[SourceLink(url="https://t.me/osa_album/5")],
        media=Media(
            storage_url="https://cdn.example/osa-album-1.png",
            kind="image",
            sha256=img1_sha,
            mime="image/png",
        ),
    )
    db.add_all([v0_link, v1_link, media_a])
    db.commit()
    v1_link_id, media_a_id = v1_link.id, media_a.id

    # 1) Link-only OSA import reuses v1_link by normalized URL without overwriting its title.
    ev1_id, src1_id = str(uuid.uuid4()), str(uuid.uuid4())
    ts = "2026-06-11T12:00:00Z"
    link_doc = osa_doc(
        created_at=ts,
        events=[event_entry(ev1_id, [src1_id], title="Link-only OSA reuse", updated_at=ts)],
        sources=[
            source_entry(
                src1_id,
                "https://example.com/osa-link/77",
                title="Incoming link title",
            )
        ],
    )
    osa.validate(link_doc)
    r1 = client.post(
        "/api/v1/osa/import",
        params={"conflict_id": str(conflict.id)},
        json=link_doc,
        headers=login_as(client, regular_user),
    )
    assert r1.status_code == 200, r1.text
    assert r1.json()["sources"] == {"created": 0, "reused": 1}
    db.expire_all()
    ev1 = (
        db.query(Event)
        .filter(Event.owner_id == regular_user.id, Event.osa_id == uuid.UUID(ev1_id))
        .one()
    )
    assert [es.source_id for es in ev1.event_sources] == [v1_link_id]
    assert db.get(Source, v1_link_id).title == "Curated link head"

    # 2) OSA candidate with different media at https://t.me/osa_album/5 creates a new source.
    ev2_id, src2_id = str(uuid.uuid4()), str(uuid.uuid4())
    diff_media_doc = osa_doc(
        created_at=ts,
        events=[
            event_entry(
                ev2_id, [src2_id], title="Album photo 2 event", updated_at=ts, lat=48.7, lng=35.3
            )
        ],
        sources=[
            source_entry(
                src2_id,
                "https://t.me/osa_album/5",
                title="Album photo 2",
                media=media_entry(img2_sha, "photo2.png", "image/png"),
            )
        ],
    )
    osa.validate(diff_media_doc)
    r2 = client.post(
        "/api/v1/osa/import",
        params={"conflict_id": str(conflict.id)},
        files={
            "file": (
                "album2.osa.zip",
                build_osa_zip(diff_media_doc, {img2_sha: (img2_bytes, "image/png")}),
                "application/zip",
            )
        },
        headers=login_as(client, regular_user),
    )
    assert r2.status_code == 200, r2.text
    assert r2.json()["sources"] == {"created": 1, "reused": 0}
    ev2 = (
        db.query(Event)
        .filter(Event.owner_id == regular_user.id, Event.osa_id == uuid.UUID(ev2_id))
        .one()
    )
    media_b_id = ev2.event_sources[0].source_id
    assert media_b_id != media_a_id

    # 3) Link-only OSA import at https://t.me/osa_album/5 now sees two distinct media hashes
    # and treats the match as ambiguous (creates a new source instead of auto-reusing).
    ev3_id, src3_id = str(uuid.uuid4()), str(uuid.uuid4())
    ambig_doc = osa_doc(
        created_at=ts,
        events=[
            event_entry(
                ev3_id, [src3_id], title="Ambiguous album link", updated_at=ts, lat=48.8, lng=35.4
            )
        ],
        sources=[source_entry(src3_id, "https://t.me/osa_album/5", title="Album link only")],
    )
    osa.validate(ambig_doc)
    r3 = client.post(
        "/api/v1/osa/import",
        params={"conflict_id": str(conflict.id)},
        json=ambig_doc,
        headers=login_as(client, regular_user),
    )
    assert r3.status_code == 200, r3.text
    assert r3.json()["sources"] == {"created": 1, "reused": 0}
    ev3 = (
        db.query(Event)
        .filter(Event.owner_id == regular_user.id, Event.osa_id == uuid.UUID(ev3_id))
        .one()
    )
    assert ev3.event_sources[0].source_id not in {media_a_id, media_b_id}
    client.cookies.clear()


def test_osa_import_export_preserves_cited_source_clips(client, db, regular_user, conflict):
    ts = "2026-12-23T12:00:00Z"
    ev_id, src_id = str(uuid.uuid4()), str(uuid.uuid4())
    clips = [{"start_s": 3.5, "end_s": 8.0}, {"start_s": 14.2, "end_s": 19.0}]
    ev = event_entry(ev_id, [src_id], title="Compilation strike 1", updated_at=ts)
    ev["sources"][0]["clips"] = clips
    doc = osa_doc(
        created_at=ts,
        events=[ev],
        sources=[source_entry(src_id, "https://t.me/clip_channel/77", title="Compilation")],
    )
    osa.validate(doc)

    headers = login_as(client, regular_user)
    imp = client.post(
        "/api/v1/osa/import",
        params={"conflict_id": str(conflict.id)},
        json=doc,
        headers=headers,
    )
    assert imp.status_code == 200, imp.text
    imported_id = imp.json()["draft_event_ids"][0]

    detail = client.get(f"/api/v1/events/{imported_id}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["sources"][0]["clips"] == clips

    exp = client.get(f"/api/v1/events/{imported_id}/osa", headers=headers)
    assert exp.status_code == 200, exp.text
    exported = exp.json()
    osa.validate(exported)
    assert exported["events"][0]["sources"][0]["clips"] == clips
    client.cookies.clear()

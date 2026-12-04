"""Tests for the generic external geolocation assist integration."""

from __future__ import annotations

import hashlib
import io
import json
import uuid
import zipfile
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import osa
import pytest
from pydantic import ValidationError

from app.config import Settings, settings
from app.models.assist_run import AssistRun
from app.models.media import Media
from app.models.source import Source, SourceLink
from app.services import assist_client
from app.services.osa import read_osa_zip_bytes
from app.services.osa.export import OSA_DOCUMENT_SCHEMA, PRODUCER_TOOL, PRODUCER_VERSION
from app.services.storage import get_storage, store, upload_source_bytes
from tests._fixtures import (
    TINY_JPEG,
    error_code,
    mock_http_client_factory,
    stored_bytes,
    stored_keys,
)
from tests.conftest import login_as


def _enable_assist(
    monkeypatch,
    *,
    url: str = "http://assist.internal:8000",
    secret: str = "shared-secret",
    allowed_usernames: str = "",
    geolocate_limit: int = 2,
    prove_limit: int = 5,
    global_cap: int = 100,
) -> None:
    monkeypatch.setattr(settings, "geolocation_assist_url", url)
    monkeypatch.setattr(settings, "geolocation_assist_secret", secret)
    monkeypatch.setattr(settings, "geolocation_assist_allowed_usernames", allowed_usernames)
    monkeypatch.setattr(settings, "geolocation_assist_daily_geolocate_limit", geolocate_limit)
    monkeypatch.setattr(settings, "geolocation_assist_daily_prove_limit", prove_limit)
    monkeypatch.setattr(settings, "geolocation_assist_global_daily_cap", global_cap)


def _stage_image_upload(client, user) -> str:
    resp = client.post(
        "/api/v1/uploads",
        files={"file": ("clip.jpg", TINY_JPEG, "image/jpeg")},
        data={"purpose": "source"},
        headers=login_as(client, user),
    )
    assert resp.status_code == 201, resp.text
    return resp.json()[0]["id"]


def _make_osa_document(
    *,
    with_event: bool = False,
    media_bytes: bytes | None = None,
    proof_image_bytes: bytes | None = None,
    title: str = "Bridge crossing",
    source_url: str = "https://example.com/post/42",
) -> tuple[dict[str, Any], dict[str, bytes]]:
    src_id = str(uuid.uuid4())
    files: dict[str, bytes] = {}
    source: dict[str, Any] = {
        "id": src_id,
        "links": [{"url": source_url}],
        "title": "Clip source",
    }
    if media_bytes is not None:
        digest = hashlib.sha256(media_bytes).hexdigest()
        source["media"] = {"sha256": digest, "mime": "image/jpeg", "filename": "clip.jpg"}
        files[f"files/{digest}.jpg"] = media_bytes

    events: list[dict[str, Any]] = []
    if with_event:
        proof: dict[str, Any] = {
            "text": "Matched the arched bridge piers and eastern treeline.",
            "points": [
                {
                    "lat": 48.1001,
                    "lng": 37.2002,
                    "role": "camera",
                    "source": src_id,
                    "label": "Filming spot",
                    "confidence": "probable",
                },
                {
                    "lat": 48.1015,
                    "lng": 37.2025,
                    "role": "landmark",
                    "label": "Water tower",
                    "confidence": "certain",
                },
                {
                    "lat": 48.102,
                    "lng": 37.203,
                    "role": "landmark",
                    "label": "Red barn roof",
                },
            ],
        }
        if proof_image_bytes is not None:
            p_digest = hashlib.sha256(proof_image_bytes).hexdigest()
            proof["media"] = [{"sha256": p_digest, "mime": "image/jpeg", "filename": "proof.jpg"}]
            files[f"files/{p_digest}.jpg"] = proof_image_bytes

        events.append(
            {
                "id": str(uuid.uuid4()),
                "title": title,
                "location": {
                    "lat": 48.101,
                    "lng": 37.201,
                    "radius_m": 25,
                    "confidence": "certain",
                },
                "sources": [{"id": src_id, "role": "direct"}],
                "authors": [{"name": "assist-provider"}],
                "updated_at": "2026-12-03T15:00:00Z",
                "proof": proof,
            }
        )

    doc: dict[str, Any] = {
        "$schema": OSA_DOCUMENT_SCHEMA,
        "producer": {"tool": PRODUCER_TOOL, "version": PRODUCER_VERSION},
        "created_at": "2026-12-03T15:00:00Z",
        "events": events,
        "sources": [source],
    }
    osa.validate(doc)
    return doc, files


def _build_osa_zip(doc: dict[str, Any], files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr(
            osa.PACKAGE_DOCUMENT,
            (json.dumps(doc, indent=2) + "\n").encode("utf-8"),
            compress_type=zipfile.ZIP_DEFLATED,
        )
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


def test_settings_reject_half_configured_assist():
    with pytest.raises(ValidationError, match="GEOLOCATION_ASSIST_URL"):
        Settings(
            geolocation_assist_url="http://assist.internal:8000",
            geolocation_assist_secret="",
        )
    with pytest.raises(ValidationError, match="GEOLOCATION_ASSIST_SECRET"):
        Settings(
            geolocation_assist_url="",
            geolocation_assist_secret="some-secret",
        )
    ok = Settings(
        geolocation_assist_url="http://assist.internal:8000",
        geolocation_assist_secret="some-secret",
    )
    assert ok.geolocation_assist_url == "http://assist.internal:8000"


def test_unconfigured_assist_returns_disabled_and_503(client, regular_user, monkeypatch):
    monkeypatch.setattr(settings, "geolocation_assist_url", "")
    monkeypatch.setattr(settings, "geolocation_assist_secret", "")

    anon_cfg = client.get("/api/v1/assist/config")
    assert anon_cfg.status_code == 200
    assert anon_cfg.json() == {"enabled": False, "modes": [], "quota": None}

    headers = login_as(client, regular_user)
    auth_cfg = client.get("/api/v1/assist/config")
    assert auth_cfg.status_code == 200
    assert auth_cfg.json() == {"enabled": False, "modes": [], "quota": None}

    create_resp = client.post(
        "/api/v1/assist/runs",
        json={"mode": "geolocate", "source_kind": "link"},
        headers=headers,
    )
    assert create_resp.status_code == 503
    assert error_code(create_resp) == "assist_not_configured"


def test_config_reports_modes_and_quota_when_enabled(client, regular_user, monkeypatch):
    _enable_assist(monkeypatch, geolocate_limit=2, prove_limit=5)

    anon_cfg = client.get("/api/v1/assist/config")
    assert anon_cfg.status_code == 200
    assert anon_cfg.json() == {
        "enabled": True,
        "modes": ["geolocate", "prove"],
        "quota": None,
    }

    login_as(client, regular_user)
    auth_cfg = client.get("/api/v1/assist/config")
    assert auth_cfg.status_code == 200
    body = auth_cfg.json()
    assert body["enabled"] is True
    assert body["modes"] == ["geolocate", "prove"]
    assert body["quota"]["geolocate_used"] == 0
    assert body["quota"]["geolocate_limit"] == 2
    assert body["quota"]["prove_used"] == 0
    assert body["quota"]["prove_limit"] == 5
    assert body["quota"]["has_active_run"] is False
    assert body["quota"]["resets_at"].endswith("T00:00:00Z") or body["quota"]["resets_at"].endswith(
        "T00:00:00+00:00"
    )


def test_settings_assist_allowlist_parsing():
    empty = Settings(geolocation_assist_allowed_usernames="")
    assert empty.geolocation_assist_allowlist == frozenset()

    whitespace_only = Settings(geolocation_assist_allowed_usernames=" ,  , ")
    assert whitespace_only.geolocation_assist_allowlist == frozenset()

    parsed = Settings(geolocation_assist_allowed_usernames=" alice , , Bob , CAROL ")
    assert parsed.geolocation_assist_allowlist == frozenset({"alice", "bob", "carol"})


def test_allowlist_empty_allows_regular_user(client, regular_user, second_user, db, monkeypatch):
    _enable_assist(monkeypatch, allowed_usernames="")
    upload_id = _stage_image_upload(client, regular_user)
    monkeypatch.setattr(
        assist_client,
        "submit_job",
        lambda *_a, **_kw: assist_client.ProviderSubmitResponse(
            job_id="prov-open-1",
            mode="geolocate",
            status="queued",
            created_at=datetime.now(UTC),
        ),
    )
    monkeypatch.setattr(
        assist_client,
        "get_job",
        lambda _job_id: (_ for _ in ()).throw(assist_client.AssistProviderError("offline")),
    )

    headers = login_as(client, regular_user)
    cfg = client.get("/api/v1/assist/config")
    assert cfg.status_code == 200
    assert cfg.json()["enabled"] is True

    created = client.post(
        "/api/v1/assist/runs",
        json={"mode": "geolocate", "source_kind": "link", "upload_id": upload_id},
        headers=headers,
    )
    assert created.status_code == 201
    run_id = created.json()["id"]

    doc, files = _make_osa_document(with_event=True, media_bytes=TINY_JPEG)
    osa_zip = _build_osa_zip(doc, files)
    place_run_id = uuid.uuid4()
    osa_key = f"assist/{place_run_id}/result.osa.zip"
    store(get_storage(), osa_zip, osa_key, "application/zip")
    db.add(
        AssistRun(
            id=place_run_id,
            user_id=regular_user.id,
            mode="geolocate",
            status="succeeded",
            outcome="place",
            source_kind="link",
            result_osa_key=osa_key,
        )
    )
    db.commit()

    # In open mode, both anonymous visitors and any signed-in user can read list, detail, and OSA.
    client.cookies.clear()
    for actor_headers in ({}, login_as(client, second_user)):
        list_resp = client.get("/api/v1/assist/runs", headers=actor_headers)
        assert list_resp.status_code == 200
        assert {item["id"] for item in list_resp.json()} >= {run_id, str(place_run_id)}

        detail_resp = client.get(f"/api/v1/assist/runs/{run_id}", headers=actor_headers)
        assert detail_resp.status_code == 200
        assert detail_resp.json()["id"] == run_id

        osa_resp = client.get(f"/api/v1/assist/runs/{place_run_id}/osa", headers=actor_headers)
        assert osa_resp.status_code == 200
        assert osa_resp.content == osa_zip
        client.cookies.clear()


def test_allowlist_restricts_config_creation_and_reads(
    client, make_user, admin_user, db, monkeypatch
):
    _enable_assist(monkeypatch, allowed_usernames="alice, Bob")
    alice = make_user(username="alice")
    bob = make_user(username="bob")
    carol = make_user(username="carol")

    counter = 0

    def fake_submit(req_payload: dict[str, Any], _zip: bytes, **_kw):
        nonlocal counter
        counter += 1
        return assist_client.ProviderSubmitResponse(
            job_id=f"prov-allow-{counter}",
            mode=req_payload["mode"],
            status="queued",
            created_at=datetime.now(UTC),
        )

    monkeypatch.setattr(assist_client, "submit_job", fake_submit)

    # Anonymous visitor sees enabled=False in /config when an allowlist is active.
    client.cookies.clear()
    anon_cfg = client.get("/api/v1/assist/config")
    assert anon_cfg.status_code == 200
    assert anon_cfg.json() == {"enabled": False, "modes": [], "quota": None}

    # Admin outside the allowlist sees enabled=True and can create a run.
    h_admin = login_as(client, admin_user)
    adm_cfg = client.get("/api/v1/assist/config")
    assert adm_cfg.status_code == 200
    assert adm_cfg.json()["enabled"] is True
    assert adm_cfg.json()["quota"] is not None
    adm_upload = _stage_image_upload(client, admin_user)
    adm_create = client.post(
        "/api/v1/assist/runs",
        json={"mode": "geolocate", "source_kind": "link", "upload_id": adm_upload},
        headers=h_admin,
    )
    assert adm_create.status_code == 201

    # Listed users (matched case-insensitively) see enabled=True and can create runs.
    created_run_ids: list[str] = [adm_create.json()["id"]]
    for allowed_user in (alice, bob):
        headers = login_as(client, allowed_user)
        cfg = client.get("/api/v1/assist/config")
        assert cfg.status_code == 200
        assert cfg.json()["enabled"] is True
        assert cfg.json()["modes"] == ["geolocate", "prove"]
        assert cfg.json()["quota"] is not None
        upload_id = _stage_image_upload(client, allowed_user)
        resp = client.post(
            "/api/v1/assist/runs",
            json={"mode": "geolocate", "source_kind": "link", "upload_id": upload_id},
            headers=headers,
        )
        assert resp.status_code == 201
        created_run_ids.append(resp.json()["id"])

    # Unlisted non-admin user sees enabled=False and receives 403 assist_access_denied on POST /runs.
    carol_upload = _stage_image_upload(client, carol)
    h_carol = login_as(client, carol)
    carol_cfg = client.get("/api/v1/assist/config")
    assert carol_cfg.status_code == 200
    assert carol_cfg.json() == {"enabled": False, "modes": [], "quota": None}
    carol_create = client.post(
        "/api/v1/assist/runs",
        json={"mode": "geolocate", "source_kind": "link", "upload_id": carol_upload},
        headers=h_carol,
    )
    assert carol_create.status_code == 403
    assert error_code(carol_create) == "assist_access_denied"

    doc, files = _make_osa_document(with_event=True, media_bytes=TINY_JPEG)
    osa_zip = _build_osa_zip(doc, files)
    place_run_id = uuid.uuid4()
    osa_key = f"assist/{place_run_id}/result.osa.zip"
    store(get_storage(), osa_zip, osa_key, "application/zip")
    place_run = AssistRun(
        id=place_run_id,
        user_id=alice.id,
        mode="geolocate",
        status="succeeded",
        outcome="place",
        source_kind="link",
        result_osa_key=osa_key,
    )
    db.add(place_run)
    db.commit()

    monkeypatch.setattr(
        assist_client,
        "get_job",
        lambda _job_id: (_ for _ in ()).throw(assist_client.AssistProviderError("offline")),
    )

    # Anonymous visitors and unlisted users get [] on list and 404 on detail and OSA.
    client.cookies.clear()
    for denied_headers in ({}, h_carol):
        denied_list = client.get("/api/v1/assist/runs", headers=denied_headers)
        assert denied_list.status_code == 200
        assert denied_list.json() == []

        denied_author_list = client.get(
            f"/api/v1/assist/runs?author={alice.username}", headers=denied_headers
        )
        assert denied_author_list.status_code == 200
        assert denied_author_list.json() == []

        denied_detail = client.get(
            f"/api/v1/assist/runs/{created_run_ids[0]}", headers=denied_headers
        )
        assert denied_detail.status_code == 404
        assert error_code(denied_detail) == "assist_run_not_found"

        denied_osa = client.get(f"/api/v1/assist/runs/{place_run.id}/osa", headers=denied_headers)
        assert denied_osa.status_code == 404
        assert error_code(denied_osa) == "assist_run_not_found"
        client.cookies.clear()

    # Admins and allowlisted users can read list, detail, and .osa.zip normally.
    for allowed_user in (admin_user, alice):
        allowed_headers = login_as(client, allowed_user)
        allowed_list = client.get("/api/v1/assist/runs", headers=allowed_headers)
        assert allowed_list.status_code == 200
        assert {item["id"] for item in allowed_list.json()} >= set(created_run_ids)

        allowed_detail = client.get(
            f"/api/v1/assist/runs/{created_run_ids[0]}", headers=allowed_headers
        )
        assert allowed_detail.status_code == 200
        assert allowed_detail.json()["id"] == created_run_ids[0]

        allowed_osa = client.get(f"/api/v1/assist/runs/{place_run.id}/osa", headers=allowed_headers)
        assert allowed_osa.status_code == 200
        assert allowed_osa.content == osa_zip


def test_create_geolocate_circle_from_link_upload(client, regular_user, monkeypatch):
    _enable_assist(monkeypatch)
    upload_id = _stage_image_upload(client, regular_user)

    submitted: list[tuple[dict[str, Any], bytes]] = []

    def fake_submit(req_payload: dict[str, Any], osa_zip: bytes, **_kw):
        submitted.append((req_payload, osa_zip))
        return assist_client.ProviderSubmitResponse(
            job_id="prov-job-1",
            mode="geolocate",
            status="queued",
            created_at=datetime.now(UTC),
        )

    monkeypatch.setattr(assist_client, "submit_job", fake_submit)

    headers = login_as(client, regular_user)
    resp = client.post(
        "/api/v1/assist/runs",
        json={
            "mode": "geolocate",
            "source_kind": "link",
            "upload_id": upload_id,
            "source_url": "https://example.com/post/101",
            "context": "Filmed near a river bend.",
            "search_area": {
                "kind": "circle",
                "lat": 48.5,
                "lng": 37.5,
                "radius_m": 2500,
            },
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["mode"] == "geolocate"
    assert body["status"] == "queued"
    assert body["source_kind"] == "link"
    assert body["source_url"] == "https://example.com/post/101"
    assert body["search_area"] == {
        "kind": "circle",
        "lat": 48.5,
        "lng": 37.5,
        "radius_m": 2500.0,
    }
    assert body["thumbnail_url"] is not None
    assert body["can_cancel"] is True
    assert body["has_osa_archive"] is False
    assert body["author"]["username"] == regular_user.username

    assert len(submitted) == 1
    req_payload, osa_zip = submitted[0]
    assert req_payload["mode"] == "geolocate"
    assert req_payload["context"] == "Filmed near a river bend."
    assert req_payload["search_area"]["kind"] == "circle"

    parsed = read_osa_zip_bytes(osa_zip)
    assert len(parsed.document["sources"]) == 1
    src = parsed.document["sources"][0]
    assert src["links"] == [{"url": "https://example.com/post/101"}]
    assert src["media"]["sha256"] in parsed.files
    assert f"assist/{body['id']}/thumb.jpg" in stored_keys()


def test_create_geolocate_polygon_from_osa_archive_and_json(client, regular_user, db, monkeypatch):
    _enable_assist(monkeypatch)
    submitted: list[tuple[dict[str, Any], bytes]] = []

    def fake_submit(req_payload: dict[str, Any], osa_zip: bytes, **_kw):
        submitted.append((req_payload, osa_zip))
        return assist_client.ProviderSubmitResponse(
            job_id=f"prov-job-{len(submitted)}",
            mode="geolocate",
            status="queued",
            created_at=datetime.now(UTC),
        )

    monkeypatch.setattr(assist_client, "submit_job", fake_submit)

    doc, files = _make_osa_document(with_event=False, media_bytes=TINY_JPEG)
    zip_payload = _build_osa_zip(doc, files)
    polygon = {
        "kind": "polygon",
        "coordinates": [[[37.0, 48.0], [37.5, 48.0], [37.5, 48.5], [37.0, 48.5], [37.0, 48.0]]],
    }

    headers = login_as(client, regular_user)
    resp = client.post(
        "/api/v1/assist/runs",
        data={
            "request": json.dumps(
                {
                    "mode": "geolocate",
                    "source_kind": "osa",
                    "search_area": polygon,
                }
            )
        },
        files={"file": ("input.osa.zip", zip_payload, "application/zip")},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["source_kind"] == "osa"
    assert body["title"] == "Clip source"
    assert body["source_url"] == "https://example.com/post/42"
    assert body["search_area"] == polygon
    assert body["thumbnail_url"] is not None

    # Finish first run so the user can submit a second run with raw .osa.json.
    row = db.get(AssistRun, uuid.UUID(body["id"]))
    assert row is not None
    row.status = "succeeded"
    row.outcome = "none"
    db.commit()

    json_doc, _ = _make_osa_document(with_event=False, media_bytes=None)
    resp2 = client.post(
        "/api/v1/assist/runs",
        data={"request": json.dumps({"mode": "geolocate", "source_kind": "osa"})},
        files={
            "file": (
                "input.osa.json",
                json.dumps(json_doc).encode("utf-8"),
                "application/json",
            )
        },
        headers=headers,
    )
    assert resp2.status_code == 201, resp2.text
    parsed_wrapped = read_osa_zip_bytes(submitted[1][1])
    assert len(parsed_wrapped.document["sources"]) == 1


def test_create_prove_from_existing_vidit_source(client, regular_user, db, monkeypatch):
    _enable_assist(monkeypatch)
    uploaded = upload_source_bytes(TINY_JPEG, "image/jpeg")
    src = Source(
        owner_id=regular_user.id,
        is_standalone=True,
        title="Existing Vidit clip",
        links=[SourceLink(url="https://example.com/video/77")],
        media=Media(
            sha256=uploaded.sha256,
            storage_url=uploaded.url,
            kind="image",
            mime="image/jpeg",
        ),
    )
    db.add(src)
    db.commit()

    captured: list[tuple[dict[str, Any], bytes]] = []

    def fake_submit(req_payload: dict[str, Any], osa_zip: bytes, **_kw):
        captured.append((req_payload, osa_zip))
        return assist_client.ProviderSubmitResponse(
            job_id="prov-prove-1",
            mode="prove",
            status="queued",
            created_at=datetime.now(UTC),
        )

    monkeypatch.setattr(assist_client, "submit_job", fake_submit)

    headers = login_as(client, regular_user)
    resp = client.post(
        "/api/v1/assist/runs",
        json={
            "mode": "prove",
            "source_kind": "source",
            "source_id": str(src.id),
            "target": {"lat": 14.224, "lng": -4.4922},
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["mode"] == "prove"
    assert body["source_kind"] == "source"
    assert body["source_id"] == str(src.id)
    assert body["target_lat"] == pytest.approx(14.224)
    assert body["target_lng"] == pytest.approx(-4.4922)
    assert body["title"] == "Existing Vidit clip"
    assert body["thumbnail_url"] is not None

    req_payload, osa_zip = captured[0]
    assert req_payload == {"mode": "prove", "target": {"lat": 14.224, "lng": -4.4922}}
    parsed = read_osa_zip_bytes(osa_zip)
    assert len(parsed.document["sources"]) == 1
    assert uploaded.sha256 in parsed.files


def test_create_validation_and_submit_failure_cleanup(client, regular_user, db, monkeypatch):
    _enable_assist(monkeypatch)
    headers = login_as(client, regular_user)

    # prove without target
    r1 = client.post(
        "/api/v1/assist/runs",
        json={"mode": "prove", "source_kind": "link"},
        headers=headers,
    )
    assert r1.status_code == 422
    assert error_code(r1) == "assist_invalid_input"

    # geolocate with target
    r2 = client.post(
        "/api/v1/assist/runs",
        json={
            "mode": "geolocate",
            "source_kind": "link",
            "target": {"lat": 10.0, "lng": 20.0},
        },
        headers=headers,
    )
    assert r2.status_code == 422
    assert error_code(r2) == "assist_invalid_input"

    # Provider submit error releases slot and cleans thumbnail
    upload_id = _stage_image_upload(client, regular_user)
    monkeypatch.setattr(
        assist_client,
        "submit_job",
        lambda *_a, **_kw: (_ for _ in ()).throw(assist_client.AssistProviderError("down")),
    )
    r3 = client.post(
        "/api/v1/assist/runs",
        json={"mode": "geolocate", "source_kind": "link", "upload_id": upload_id},
        headers=headers,
    )
    assert r3.status_code == 502
    assert error_code(r3) == "assist_provider_error"
    assert db.query(AssistRun).filter(AssistRun.user_id == regular_user.id).count() == 0
    assert not any(k.startswith("assist/") for k in stored_keys())


def test_quotas_active_run_and_global_cap(
    client, regular_user, second_user, admin_user, db, monkeypatch
):
    _enable_assist(monkeypatch, geolocate_limit=1, prove_limit=1, global_cap=3)
    upload_u1 = _stage_image_upload(client, regular_user)
    upload_u2 = _stage_image_upload(client, second_user)
    upload_adm = _stage_image_upload(client, admin_user)

    counter = 0

    def fake_submit(req_payload: dict[str, Any], _zip: bytes, **_kw):
        nonlocal counter
        counter += 1
        return assist_client.ProviderSubmitResponse(
            job_id=f"job-{counter}",
            mode=req_payload["mode"],
            status="queued",
            created_at=datetime.now(UTC),
        )

    monkeypatch.setattr(assist_client, "submit_job", fake_submit)

    h1 = login_as(client, regular_user)
    first = client.post(
        "/api/v1/assist/runs",
        json={"mode": "geolocate", "source_kind": "link", "upload_id": upload_u1},
        headers=h1,
    )
    assert first.status_code == 201

    # 1 active run per user -> 409
    active_block = client.post(
        "/api/v1/assist/runs",
        json={
            "mode": "prove",
            "source_kind": "link",
            "upload_id": upload_u1,
            "target": {"lat": 1.0, "lng": 2.0},
        },
        headers=h1,
    )
    assert active_block.status_code == 409
    assert error_code(active_block) == "assist_active_run_exists"

    # Mark first run finished -> daily geolocate limit (1) now blocks another geolocate
    run1 = db.get(AssistRun, uuid.UUID(first.json()["id"]))
    assert run1 is not None
    run1.status = "succeeded"
    run1.outcome = "none"
    db.commit()

    quota_block = client.post(
        "/api/v1/assist/runs",
        json={"mode": "geolocate", "source_kind": "link", "upload_id": upload_u1},
        headers=h1,
    )
    assert quota_block.status_code == 429
    assert error_code(quota_block) == "assist_quota_exceeded"

    # Yesterday's runs do not count toward today's cap; admin bypasses per-user limit up to global cap.
    h_adm = login_as(client, admin_user)
    for _ in range(2):
        r = client.post(
            "/api/v1/assist/runs",
            json={"mode": "geolocate", "source_kind": "link", "upload_id": upload_adm},
            headers=h_adm,
        )
        assert r.status_code == 201
        row = db.get(AssistRun, uuid.UUID(r.json()["id"]))
        assert row is not None
        row.status = "succeeded"
        row.outcome = "none"
        db.commit()

    # Global daily cap is 3 (1 by regular_user + 2 by admin_user) -> second_user is blocked with 429
    h2 = login_as(client, second_user)
    global_block = client.post(
        "/api/v1/assist/runs",
        json={"mode": "geolocate", "source_kind": "link", "upload_id": upload_u2},
        headers=h2,
    )
    assert global_block.status_code == 429
    assert error_code(global_block) == "assist_quota_exceeded"

    # Backdating one run before 00:00 UTC frees global capacity.
    run1.created_at = datetime.now(UTC) - timedelta(days=2)
    db.commit()
    ok_after_reset = client.post(
        "/api/v1/assist/runs",
        json={"mode": "geolocate", "source_kind": "link", "upload_id": upload_u2},
        headers=h2,
    )
    assert ok_after_reset.status_code == 201


def test_sync_place_result_public_read_list_and_osa_download(
    client, regular_user, second_user, db, monkeypatch
):
    _enable_assist(monkeypatch)
    run = AssistRun(
        user_id=regular_user.id,
        mode="geolocate",
        status="running",
        stage="search",
        stage_detail="Scanning satellite tiles",
        progress=0.5,
        provider_job_id="prov-place-1",
        source_kind="link",
        source_url="https://example.com/post/99",
    )
    other_run = AssistRun(
        user_id=second_user.id,
        mode="prove",
        status="succeeded",
        outcome="none",
        title="Other user run",
        source_kind="link",
    )
    db.add_all([run, other_run])
    db.commit()

    # Provider temporarily unreachable during poll returns last known DB state cleanly.
    monkeypatch.setattr(
        assist_client,
        "get_job",
        lambda _job_id: (_ for _ in ()).throw(assist_client.AssistProviderError("timeout")),
    )
    res_unreachable = client.get(f"/api/v1/assist/runs/{run.id}")
    assert res_unreachable.status_code == 200
    assert res_unreachable.json()["status"] == "running"
    assert res_unreachable.json()["stage"] == "search"
    assert res_unreachable.json()["can_cancel"] is False

    # Now provider reports succeeded + place .osa.zip with proof image & landmarks.
    doc, files = _make_osa_document(
        with_event=True,
        media_bytes=TINY_JPEG,
        proof_image_bytes=TINY_JPEG,
        title="River bridge crossing",
    )
    result_zip = _build_osa_zip(doc, files)

    monkeypatch.setattr(
        assist_client,
        "get_job",
        lambda _job_id: assist_client.ProviderJobStatus(
            job_id="prov-place-1",
            mode="geolocate",
            status="succeeded",
            stage="prove",
            stage_detail="Proof ready",
            progress=1.0,
            outcome="place",
            created_at=datetime.now(UTC),
            started_at=datetime.now(UTC),
            finished_at=datetime.now(UTC),
            duration_s=87.4,
            error=None,
        ),
    )
    monkeypatch.setattr(
        assist_client,
        "get_job_result",
        lambda _job_id: assist_client.ProviderJobResult(
            outcome="place",
            raw_bytes=result_zip,
        ),
    )

    # Anonymous public read triggers sync and persists archive + proof image + summary.
    res = client.get(f"/api/v1/assist/runs/{run.id}")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "succeeded"
    assert body["outcome"] == "place"
    assert body["title"] == "River bridge crossing"
    assert body["duration_s"] == pytest.approx(87.4)
    assert body["has_osa_archive"] is True
    assert body["proof_image_url"] is not None
    assert body["thumbnail_url"] is not None
    assert body["can_cancel"] is False
    summary = body["result_summary"]
    assert summary["location"] == {
        "lat": 48.101,
        "lng": 37.201,
        "radius_m": 25.0,
        "confidence": "certain",
    }
    assert summary["camera"]["lat"] == pytest.approx(48.1001)
    assert summary["camera"]["label"] == "Filming spot"
    assert len(summary["landmarks"]) == 2
    assert summary["landmarks"][0]["label"] == "Water tower"
    assert summary["proof_text"] == "Matched the arched bridge piers and eastern treeline."

    # Verify stored proof image exists in storage.
    proof_key = get_storage().key_from_url(body["proof_image_url"])
    assert proof_key is not None
    assert len(stored_bytes(proof_key)) > 0

    # Public .osa.zip download works anonymously.
    osa_resp = client.get(f"/api/v1/assist/runs/{run.id}/osa")
    assert osa_resp.status_code == 200
    assert osa_resp.headers["content-type"] == "application/zip"
    assert f'filename="assist-{run.id}.osa.zip"' in osa_resp.headers["content-disposition"]
    assert osa_resp.content == result_zip

    # Non-place run has no OSA archive -> 409.
    no_osa = client.get(f"/api/v1/assist/runs/{other_run.id}/osa")
    assert no_osa.status_code == 409
    assert error_code(no_osa) == "assist_result_unavailable"

    # Public list and author filter work anonymously.
    all_list = client.get("/api/v1/assist/runs")
    assert all_list.status_code == 200
    assert {item["id"] for item in all_list.json()} >= {str(run.id), str(other_run.id)}

    filtered = client.get(f"/api/v1/assist/runs?author={regular_user.username}")
    assert filtered.status_code == 200
    ids = [item["id"] for item in filtered.json()]
    assert str(run.id) in ids
    assert str(other_run.id) not in ids


def test_sync_area_result_and_failed_run(client, regular_user, db, monkeypatch):
    _enable_assist(monkeypatch)
    area_run = AssistRun(
        user_id=regular_user.id,
        mode="geolocate",
        status="running",
        provider_job_id="prov-area-1",
        source_kind="link",
    )
    failed_run = AssistRun(
        user_id=regular_user.id,
        mode="geolocate",
        status="running",
        provider_job_id="prov-fail-1",
        source_kind="link",
    )
    db.add_all([area_run, failed_run])
    db.commit()

    def fake_get_job(job_id: str):
        if job_id == "prov-area-1":
            return assist_client.ProviderJobStatus(
                job_id=job_id,
                mode="geolocate",
                status="succeeded",
                stage="verify",
                stage_detail=None,
                progress=1.0,
                outcome="area",
                created_at=datetime.now(UTC),
                started_at=datetime.now(UTC),
                finished_at=datetime.now(UTC),
                duration_s=45.0,
                error=None,
            )
        return assist_client.ProviderJobStatus(
            job_id=job_id,
            mode="geolocate",
            status="failed",
            stage="search",
            stage_detail=None,
            progress=0.3,
            outcome=None,
            created_at=datetime.now(UTC),
            started_at=datetime.now(UTC),
            finished_at=datetime.now(UTC),
            duration_s=12.0,
            error="Insufficient visual cues.",
        )

    monkeypatch.setattr(assist_client, "get_job", fake_get_job)
    monkeypatch.setattr(
        assist_client,
        "get_job_result",
        lambda _job_id: assist_client.ProviderJobResult(
            outcome="area",
            json_body={
                "outcome": "area",
                "text": "Narrowed to the northern valley; no single structure proven.",
                "area": {"lat": 14.224, "lng": -4.4922, "radius_m": 1500},
                "candidates": [
                    {
                        "lat": 14.2265,
                        "lng": -4.4913,
                        "label": "Walled compound north of village",
                    }
                ],
            },
        ),
    )

    r_area = client.get(f"/api/v1/assist/runs/{area_run.id}")
    assert r_area.status_code == 200
    body = r_area.json()
    assert body["status"] == "succeeded"
    assert body["outcome"] == "area"
    assert body["has_osa_archive"] is False
    assert body["result_summary"]["area"] == {"lat": 14.224, "lng": -4.4922, "radius_m": 1500.0}
    assert len(body["result_summary"]["candidates"]) == 1
    assert body["result_summary"]["candidates"][0]["label"] == "Walled compound north of village"

    r_fail = client.get(f"/api/v1/assist/runs/{failed_run.id}")
    assert r_fail.status_code == 200
    fail_body = r_fail.json()
    assert fail_body["status"] == "failed"
    assert fail_body["error_message"] == "Insufficient visual cues."


def test_cancel_run_owner_and_admin_only(
    client, regular_user, second_user, admin_user, db, monkeypatch
):
    _enable_assist(monkeypatch)
    run = AssistRun(
        user_id=regular_user.id,
        mode="geolocate",
        status="running",
        provider_job_id="prov-cancel-1",
        source_kind="link",
    )
    db.add(run)
    db.commit()

    cancelled_ids: list[str] = []
    monkeypatch.setattr(
        assist_client,
        "cancel_job",
        lambda job_id: (
            cancelled_ids.append(job_id)
            or assist_client.ProviderCancelResponse(job_id=job_id, status="cancelled")
        ),
    )

    # Non-owner gets 403
    h_other = login_as(client, second_user)
    forbidden = client.delete(f"/api/v1/assist/runs/{run.id}", headers=h_other)
    assert forbidden.status_code == 403
    assert error_code(forbidden) == "not_authorized"
    assert cancelled_ids == []

    # Owner gets 200 and cancels at provider
    h_owner = login_as(client, regular_user)
    ok = client.delete(f"/api/v1/assist/runs/{run.id}", headers=h_owner)
    assert ok.status_code == 200
    assert ok.json()["status"] == "cancelled"
    assert ok.json()["can_cancel"] is False
    assert cancelled_ids == ["prov-cancel-1"]

    # Admin can cancel another user's active run
    run2 = AssistRun(
        user_id=regular_user.id,
        mode="prove",
        status="queued",
        provider_job_id="prov-cancel-2",
        source_kind="link",
    )
    db.add(run2)
    db.commit()

    h_admin = login_as(client, admin_user)
    ok_admin = client.delete(f"/api/v1/assist/runs/{run2.id}", headers=h_admin)
    assert ok_admin.status_code == 200
    assert ok_admin.json()["status"] == "cancelled"
    assert cancelled_ids == ["prov-cancel-1", "prov-cancel-2"]

    # Unknown run returns 404
    missing = client.get(f"/api/v1/assist/runs/{uuid.uuid4()}")
    assert missing.status_code == 404
    assert error_code(missing) == "assist_run_not_found"


def test_assist_client_http_wire_contract(monkeypatch):
    _enable_assist(monkeypatch, url="http://assist.internal:8000", secret="secret-xyz")
    seen_auth: list[str | None] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen_auth.append(req.headers.get("authorization"))
        if req.method == "POST" and req.url.path == "/v1/jobs":
            assert b"osa_archive" in req.content
            assert b"geolocate" in req.content
            return httpx.Response(
                202,
                json={
                    "job_id": "job-wire-1",
                    "mode": "geolocate",
                    "status": "queued",
                    "created_at": "2026-12-03T15:45:00Z",
                },
            )
        if req.method == "GET" and req.url.path == "/v1/jobs/job-wire-1":
            return httpx.Response(
                200,
                json={
                    "job_id": "job-wire-1",
                    "mode": "geolocate",
                    "status": "succeeded",
                    "stage": "prove",
                    "stage_detail": "Done",
                    "progress": 1.0,
                    "outcome": "place",
                    "created_at": "2026-12-03T15:45:00Z",
                    "started_at": "2026-12-03T15:45:02Z",
                    "finished_at": "2026-12-03T15:47:00Z",
                    "duration_s": 118.0,
                    "error": None,
                },
            )
        if req.method == "GET" and req.url.path == "/v1/jobs/job-wire-1/result":
            return httpx.Response(
                200,
                content=b"PK\x03\x04zipbytes",
                headers={"Content-Type": "application/zip", "X-Assist-Outcome": "place"},
            )
        if req.method == "DELETE" and req.url.path == "/v1/jobs/job-wire-1":
            return httpx.Response(200, json={"job_id": "job-wire-1", "status": "cancelled"})
        return httpx.Response(404)

    monkeypatch.setattr(httpx, "Client", mock_http_client_factory(handler))

    receipt = assist_client.submit_job({"mode": "geolocate"}, b"PK\x03\x04dummy")
    assert receipt.job_id == "job-wire-1"
    status_resp = assist_client.get_job("job-wire-1")
    assert status_resp.status == "succeeded"
    assert status_resp.duration_s == pytest.approx(118.0)
    result_resp = assist_client.get_job_result("job-wire-1")
    assert result_resp.outcome == "place"
    assert result_resp.raw_bytes == b"PK\x03\x04zipbytes"
    cancel_resp = assist_client.cancel_job("job-wire-1")
    assert cancel_resp.status == "cancelled"
    assert seen_auth == ["Bearer secret-xyz"] * 4

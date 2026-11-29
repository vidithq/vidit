"""Standalone sources: CRUD, visibility, probe, citations, reports, OSA export, and search."""

from __future__ import annotations

import io
import uuid
from datetime import UTC, datetime

import osa
from geoalchemy2.shape import from_shape
from shapely.geometry import Polygon
from sqlalchemy import func as safunc
from sqlalchemy import text as satext

from app.models.case import Case, CaseSource
from app.models.event import STATUS_DETECTED, STATUS_GEOLOCATED
from app.models.site import Site, SiteContour
from app.models.source import EventSource, Source, SourceLink
from app.models.tag import Tag
from app.services import search as search_service
from app.services.events.sources import delete_orphan_sources
from app.services.search import HIGHLIGHT_START, HIGHLIGHT_STOP
from app.services.storage import get_storage
from tests._fixtures import (
    TINY_JPEG,
    case_description,
    client,
    error_code,
    make_event,
    stored_path,
)
from tests.conftest import login_as


def _stage_jpeg(user) -> dict:
    resp = client.post(
        "/api/v1/uploads",
        files={"file": ("clip.jpg", io.BytesIO(TINY_JPEG), "image/jpeg")},
        headers=login_as(client, user),
    )
    assert resp.status_code == 201, resp.text
    client.cookies.clear()
    return resp.json()[0]


def _create_source(user, **payload) -> dict:
    resp = client.post("/api/v1/sources", json=payload, headers=login_as(client, user))
    assert resp.status_code == 201, resp.text
    client.cookies.clear()
    return resp.json()


def _tag(db, name: str) -> Tag:
    existing = db.query(Tag).filter(Tag.name == name).first()
    if existing is not None:
        return existing
    row = Tag(name=name)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def test_create_read_update_delete_standalone_source(db, make_user):
    alice = make_user("srcalice")
    bob = make_user("srcbob")
    tag = _tag(db, f"srctag-{uuid.uuid4().hex[:8]}")

    # Anonymous create is refused; empty link+upload create raises typed 400.
    assert client.post("/api/v1/sources", json={"title": "Anon"}).status_code == 401
    empty = client.post("/api/v1/sources", json={"title": "Empty"}, headers=login_as(client, alice))
    assert empty.status_code == 400
    assert error_code(empty) == "source_link_required"
    client.cookies.clear()

    upload = _stage_jpeg(alice)
    created = _create_source(
        alice,
        title="Thermal drone footage",
        capture_device="drone",
        captured_at="2026-06-01T09:30:00Z",
        capture_position={"lat": 48.02, "lng": 37.79},
        is_graphic=False,
        links=[
            {
                "url": "https://t.me/channel/9001",
                "snapshot_url": "https://archive.ph/AbCd1",
            }
        ],
        tag_ids=[str(tag.id)],
        upload_id=upload["id"],
    )
    src_id = created["id"]
    assert created["is_standalone"] is True
    assert created["owner"]["username"] == alice.username
    assert created["can_edit"] is True
    assert created["can_delete"] is True
    assert created["media"]["sha256"] == upload["sha256"]
    assert created["links"][0]["archived"]["provider"] == "archive_today"
    assert [t["name"] for t in created["tags"]] == [tag.name]
    assert created["cited_events"] == []
    assert created["cited_cases"] == []

    # Public read works anonymously and marks can_edit/can_delete false.
    anon_detail = client.get(f"/api/v1/sources/{src_id}")
    assert anon_detail.status_code == 200
    assert anon_detail.json()["can_edit"] is False
    assert anon_detail.json()["can_delete"] is False

    # Standalone OSA export works with zero events and zero cases.
    osa_resp = client.get(f"/api/v1/sources/{src_id}/osa")
    assert osa_resp.status_code == 200, osa_resp.text
    osa_doc = osa_resp.json()
    osa.validate(osa_doc)
    assert osa_doc["events"] == []
    assert len(osa_doc["sources"]) == 1
    assert client.get(f"/api/v1/sources/{src_id}/osa?format=zip").status_code == 200

    # Non-owner cannot edit or delete.
    for method in ("patch", "delete"):
        kwargs = {"json": {"title": "Hijack"}} if method == "patch" else {}
        resp = getattr(client, method)(
            f"/api/v1/sources/{src_id}", headers=login_as(client, bob), **kwargs
        )
        assert resp.status_code == 403
    client.cookies.clear()

    # Owner can edit, ratchet is_graphic, and remove media while keeping a link.
    old_key = get_storage().key_from_url(created["media"]["storage_url"])
    patched = client.patch(
        f"/api/v1/sources/{src_id}",
        json={"title": "Updated drone footage", "is_graphic": True, "remove_media": True},
        headers=login_as(client, alice),
    )
    assert patched.status_code == 200, patched.text
    body = patched.json()
    assert body["title"] == "Updated drone footage"
    assert body["is_graphic"] is True
    assert body["media"] is None
    if old_key is not None:
        assert not stored_path(old_key).exists()

    # Graphic flag ratchets and cannot be cleared by owner; removing last link without media 400s.
    ratchet = client.patch(
        f"/api/v1/sources/{src_id}",
        json={"is_graphic": False},
        headers=login_as(client, alice),
    )
    assert ratchet.status_code == 200
    assert ratchet.json()["is_graphic"] is True

    no_content = client.patch(
        f"/api/v1/sources/{src_id}",
        json={"links": []},
        headers=login_as(client, alice),
    )
    assert no_content.status_code == 400
    assert error_code(no_content) == "source_link_required"

    # Owner deletes uncited standalone source.
    deleted = client.delete(f"/api/v1/sources/{src_id}", headers=login_as(client, alice))
    assert deleted.status_code == 204
    client.cookies.clear()
    assert client.get(f"/api/v1/sources/{src_id}").status_code == 404


def test_cited_source_cannot_be_deleted_and_orphan_sweep_keeps_standalone(db, make_user):
    alice = make_user("citealice")
    created = _create_source(
        alice,
        title="Shared source",
        links=[{"url": "https://example.com/shared-citation"}],
    )
    src_uuid = uuid.UUID(created["id"])

    # Standalone source survives delete_orphan_sources even with zero links.
    delete_orphan_sources(db, [src_uuid])
    db.commit()
    assert db.get(Source, src_uuid) is not None

    # Attach to a live event and a case.
    ev = make_event(db, author=alice, title="Citing event")
    db.add(EventSource(event_id=ev.id, source_id=src_uuid, role="context", position=1))
    case = Case(
        owner_id=alice.id,
        title="Citing case",
        **case_description("Case citing standalone source."),
    )
    db.add(case)
    db.flush()
    db.add(CaseSource(case_id=case.id, source_id=src_uuid, position=0))
    db.commit()

    detail = client.get(f"/api/v1/sources/{src_uuid}", headers=login_as(client, alice)).json()
    assert detail["can_edit"] is True
    assert detail["can_delete"] is False
    assert [e["id"] for e in detail["cited_events"]] == [str(ev.id)]
    assert [c["id"] for c in detail["cited_cases"]] == [str(case.id)]
    assert detail["event_citation_count"] == 1
    assert detail["case_citation_count"] == 1

    # Deleting while cited by a live event fails with 409 source_in_use.
    refused = client.delete(f"/api/v1/sources/{src_uuid}", headers=login_as(client, alice))
    assert refused.status_code == 409
    assert error_code(refused) == "source_in_use"
    client.cookies.clear()

    # Detaching from the event allows deleting (cascading case_sources).
    db.query(EventSource).filter(EventSource.source_id == src_uuid).delete()
    db.commit()
    ok = client.delete(f"/api/v1/sources/{src_uuid}", headers=login_as(client, alice))
    assert ok.status_code == 204
    client.cookies.clear()


def test_probe_and_matching_copies_match_normalized_url_and_sha256(db, make_user):
    alice = make_user("probealice")
    bob = make_user("probebob")
    token = uuid.uuid4().hex[:10]

    upload_a = _stage_jpeg(alice)
    src_a = _create_source(
        alice,
        title=f"Original {token}",
        links=[{"url": f"https://www.Example.COM/post/{token}/"}],
        upload_id=upload_a["id"],
    )

    # Probe with variant URL spelling finds src_a.
    url_probe = client.post(
        "/api/v1/sources/probe",
        json={"urls": [f"http://example.com/post/{token}"]},
        headers=login_as(client, bob),
    )
    assert url_probe.status_code == 200, url_probe.text
    matches = url_probe.json()["matches"]
    assert [m["id"] for m in matches] == [src_a["id"]]
    assert matches[0]["match_reason"] == "Same source URL"
    assert matches[0]["host"] == "example.com"

    # Probe with same file upload finds src_a by SHA-256 and respects exclude_source_id.
    upload_b = _stage_jpeg(bob)
    sha_probe = client.post(
        "/api/v1/sources/probe",
        json={"urls": [], "upload_id": upload_b["id"]},
        headers=login_as(client, bob),
    )
    assert sha_probe.status_code == 200
    assert any(
        m["id"] == src_a["id"] and m["match_reason"] == "Same media file (SHA-256)"
        for m in sha_probe.json()["matches"]
    )
    excluded = client.post(
        "/api/v1/sources/probe",
        json={"urls": [f"https://example.com/post/{token}"], "exclude_source_id": src_a["id"]},
        headers=login_as(client, alice),
    )
    assert src_a["id"] not in [m["id"] for m in excluded.json()["matches"]]
    client.cookies.clear()

    # Creating a second copy links both through matching_copies on GET /sources/{id}.
    src_b = _create_source(
        bob,
        title=f"Mirror {token}",
        links=[{"url": f"https://example.com/post/{token}"}],
        upload_id=upload_b["id"],
    )
    detail_b = client.get(f"/api/v1/sources/{src_b['id']}").json()
    assert any(m["id"] == src_a["id"] for m in detail_b["matching_copies"])
    assert all(m["id"] != src_b["id"] for m in detail_b["matching_copies"])


def test_list_sources_scopes_ranking_profile_cursor_and_excludes_site_sources(db, make_user):
    alice = make_user("listalice")
    bob = make_user("listbob")
    token = uuid.uuid4().hex[:10]

    s_alice = _create_source(
        alice,
        title=f"Alice {token}",
        capture_device="drone",
        links=[{"url": f"https://t.me/{token}/1"}],
    )
    s_bob = _create_source(
        bob,
        title=f"Bob {token}",
        capture_device="smartphone",
        links=[{"url": f"https://t.me/{token}/2"}],
    )
    # Site source must stay out of /sources and /sources/{id}.
    site = Site(owner_id=alice.id, name=f"Site {token}", kind="airbase")
    db.add(site)
    db.flush()
    site_src = Source(
        site_id=site.id,
        author_id=alice.id,
        capture_device="satellite",
        captured_at=datetime(2026, 5, 1, tzinfo=UTC),
        title=f"Satellite {token}",
        links=[SourceLink(url=f"https://example.com/site/{token}")],
    )
    db.add(site_src)
    db.flush()
    sq = Polygon([(30.0, 10.0), (30.01, 10.0), (30.01, 10.01), (30.0, 10.01)])
    db.add(SiteContour(site_id=site.id, source_id=site_src.id, zone=from_shape(sq, srid=4326)))
    db.commit()

    assert client.get(f"/api/v1/sources/{site_src.id}").status_code == 404

    # scope=mine requires auth and returns only caller's non-site sources.
    assert client.get("/api/v1/sources?scope=mine").status_code == 401
    mine = client.get(
        f"/api/v1/sources?scope=mine&q={token}", headers=login_as(client, alice)
    ).json()
    assert [item["id"] for item in mine["items"]] == [s_alice["id"]]
    assert mine["total"] == 1

    # scope=public ranks signed-in caller's own sources ahead of newer sources by others.
    public_as_alice = client.get(
        f"/api/v1/sources?scope=public&q={token}", headers=login_as(client, alice)
    ).json()
    assert [item["id"] for item in public_as_alice["items"]] == [s_alice["id"], s_bob["id"]]
    client.cookies.clear()

    # Profile endpoint supports cursor pagination.
    s_alice_2 = _create_source(
        alice,
        title=f"Alice second {token}",
        links=[{"url": f"https://t.me/{token}/3"}],
    )
    page1 = client.get(f"/api/v1/users/{alice.username}/sources?limit=1")
    assert page1.status_code == 200
    assert [item["id"] for item in page1.json()] == [s_alice_2["id"]]
    assert "next" in page1.headers.get("link", "")
    next_url = page1.headers["link"].split("<", 1)[1].split(">", 1)[0]
    page2 = client.get(next_url)
    assert page2.status_code == 200
    assert [item["id"] for item in page2.json()] == [s_alice["id"]]


def test_source_content_report_and_admin_moderation(db, make_user):
    alice = make_user("repalice")
    admin = make_user("repadmin", is_admin=True)
    created = _create_source(
        alice,
        title="Reported footage",
        links=[{"url": "https://example.com/reported-source"}],
    )
    src_id = created["id"]

    # Anonymous reader reports the source.
    rep = client.post(
        "/api/v1/reports",
        json={"kind": "source", "target_id": src_id, "reason": "graphic_not_flagged"},
    )
    assert rep.status_code == 201, rep.text
    report_id = rep.json()["id"]
    assert rep.json()["source"]["id"] == src_id

    # Admin marks graphic, then hides via a second report.
    admin_headers = login_as(client, admin)
    res1 = client.post(
        f"/api/v1/admin/reports/{report_id}/resolve",
        json={"resolution": "marked_graphic"},
        headers=admin_headers,
    )
    assert res1.status_code == 200, res1.text
    assert client.get(f"/api/v1/sources/{src_id}").json()["is_graphic"] is True
    client.cookies.clear()

    rep2 = client.post(
        "/api/v1/reports",
        json={"kind": "source", "target_id": src_id, "reason": "illegal_content"},
    )
    assert rep2.status_code == 201
    res2 = client.post(
        f"/api/v1/admin/reports/{rep2.json()['id']}/resolve",
        json={"resolution": "hidden"},
        headers=login_as(client, admin),
    )
    assert res2.status_code == 200
    client.cookies.clear()

    # Hidden source disappears from public reads and search, remains visible to admin.
    assert client.get(f"/api/v1/sources/{src_id}").status_code == 404
    admin_read = client.get(f"/api/v1/sources/{src_id}", headers=login_as(client, admin))
    assert admin_read.status_code == 200
    assert admin_read.json()["hidden_at"] is not None
    client.cookies.clear()


def test_search_sources_by_title_url_filters_and_browse_uses_gin_index(db, make_user):
    alice = make_user("srchalice")
    bob = make_user("srchbob")
    token = f"vidsrc{uuid.uuid4().hex[:8]}"
    tag = _tag(db, f"tag-{token}")

    upload = _stage_jpeg(alice)
    mine = _create_source(
        alice,
        title=f"Thermal {token} convoy",
        capture_device="drone",
        links=[{"url": f"https://t.me/{token}/10"}],
        tag_ids=[str(tag.id)],
        upload_id=upload["id"],
    )
    theirs = _create_source(
        bob,
        title=f"Ground {token} clip",
        capture_device="smartphone",
        links=[{"url": f"https://example.com/{token}/20"}],
    )
    # Source on a private detected event stays out of public search.
    det = make_event(
        db,
        author=alice,
        title="Private detection",
        status=STATUS_DETECTED,
        source_url=f"https://t.me/{token}/private",
    )
    det_src = det.event_sources[0].source
    det_src.title = f"Private {token}"
    db.commit()

    # Title FTS + highlight + URL substring + filters.
    by_title = client.get("/api/v1/search", params={"q": token, "type": "source"}).json()
    assert {h["id"] for h in by_title["hits"]} == {mine["id"], theirs["id"]}
    mine_hit = next(h for h in by_title["hits"] if h["id"] == mine["id"])
    assert f"{HIGHLIGHT_START}{token}{HIGHLIGHT_STOP}" in mine_hit["title_highlight"]

    by_url = client.get("/api/v1/search", params={"q": f"t.me/{token}/10", "type": "source"}).json()
    assert [h["id"] for h in by_url["hits"]] == [mine["id"]]

    by_filters = client.get(
        "/api/v1/search",
        params={
            "q": token,
            "type": "source",
            "author": alice.username,
            "tag": tag.name,
            "capture_device": "drone",
            "media": "image",
        },
    ).json()
    assert [h["id"] for h in by_filters["hits"]] == [mine["id"]]

    # Conflict filter does not apply to sources, so type=source returns empty.
    assert (
        client.get(
            "/api/v1/search",
            params={"q": token, "type": "source", "conflict": "Yemen"},
        ).json()["hits"]
        == []
    )

    # Empty-query browse on type=source lists public sources, while empty query across all types stays empty.
    browsed = client.get("/api/v1/search", params={"type": "source", "limit": 50}).json()
    assert {mine["id"], theirs["id"]} <= {h["id"] for h in browsed["hits"]}
    assert client.get("/api/v1/search", params={"q": ""}).json()["hits"] == []

    # Sections endpoint includes "source" section.
    sections = client.get("/api/v1/search/sections", params={"q": token}).json()["sections"]
    assert "source" in [s["type"] for s in sections]

    # Public geolocated event source is also searchable when its title matches.
    geo = make_event(db, author=alice, title="Plain geo", status=STATUS_GEOLOCATED)
    geo.event_sources[0].source.title = f"EventSrc {token}"
    db.commit()
    with_geo = client.get(
        "/api/v1/search", params={"q": f"EventSrc {token}", "type": "source"}
    ).json()
    assert [h["id"] for h in with_geo["hits"]] == [str(geo.event_sources[0].source_id)]

    # Verify GIN index is used by Postgres planner.
    tsquery = safunc.plainto_tsquery(search_service._TS_CONFIG, "depot")
    stmt = db.query(Source.id).filter(search_service._source_tsvector().op("@@")(tsquery))
    compiled = stmt.statement.compile(db.get_bind(), compile_kwargs={"literal_binds": True})
    db.execute(satext("SET enable_seqscan = off"))
    try:
        plan = "\n".join(row[0] for row in db.execute(satext(f"EXPLAIN {compiled}")))
    finally:
        db.execute(satext("RESET enable_seqscan"))
    assert "ix_sources_search_fts" in plan, plan

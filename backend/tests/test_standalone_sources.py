"""Standalone sources: CRUD, visibility, probe, citations, reports, OSA export, and search."""

from __future__ import annotations

import io
import uuid
from datetime import UTC, datetime

import osa
from geoalchemy2.shape import from_shape
from shapely.geometry import Polygon

from app.cache import points_cache
from app.models.case import Case, CaseSource
from app.models.event import STATUS_DRAFT, STATUS_GEOLOCATED, EventVersion
from app.models.site import Site, SiteContour
from app.models.source import EventSource, Source, SourceLink
from app.services.events.sources import delete_orphan_sources
from app.services.search import HIGHLIGHT_START, HIGHLIGHT_STOP
from tests._fixtures import (
    TINY_JPEG,
    case_description,
    client,
    error_code,
    make_event,
    storage_key,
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


def test_create_read_update_delete_standalone_source(db, make_user, make_tag):
    alice = make_user("srcalice")
    bob = make_user("srcbob")
    tag = make_tag("srctag")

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
    assert "is_standalone" not in created
    assert created["version_no"] == 1
    assert created["is_draft"] is False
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
    old_key = storage_key(created["media"]["storage_url"])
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
    assert [(v["version_no"], v["event_citation_count"]) for v in body["versions"]] == [
        (2, 0),
        (1, 0),
    ]
    assert stored_path(old_key).exists()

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

    # Owner deletes uncited standalone source with every version and the file version 1 held.
    deleted = client.delete(f"/api/v1/sources/{src_id}", headers=login_as(client, alice))
    assert deleted.status_code == 204
    client.cookies.clear()
    assert client.get(f"/api/v1/sources/{src_id}").status_code == 404
    db.expire_all()
    assert db.query(Source).filter(Source.head_id == uuid.UUID(src_id)).count() == 0
    assert not stored_path(old_key).exists()


def test_cited_source_cannot_be_deleted_and_draft_only_sweep_keeps_v1(db, make_user):
    alice = make_user("citealice")
    created = _create_source(
        alice,
        title="Shared source",
        links=[{"url": "https://example.com/shared-citation"}],
    )
    src_uuid = uuid.UUID(created["id"])

    # Validated v1+ sources survive draft_only orphan sweeps even with zero links.
    delete_orphan_sources(db, [src_uuid], owner_id=alice.id, draft_only=True)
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


def test_probe_matches_public_sources_across_analysts_with_owner_and_ranking(db, make_user):
    alice = make_user("probealice")
    bob = make_user("probebob")
    gone = make_user("probegone")
    token = uuid.uuid4().hex[:10]

    upload_a = _stage_jpeg(alice)
    src_a = _create_source(
        alice,
        title=f"Original {token}",
        capture_device="drone",
        is_graphic=True,
        links=[{"url": f"https://www.Example.COM/post/{token}/"}],
        upload_id=upload_a["id"],
    )

    # Probe searches all public sources: Bob sees Alice's public source with owner metadata.
    bob_url_probe = client.post(
        "/api/v1/sources/probe",
        json={"urls": [f"http://example.com/post/{token}"]},
        headers=login_as(client, bob),
    )
    assert bob_url_probe.status_code == 200, bob_url_probe.text
    bob_matches = bob_url_probe.json()["matches"]
    assert [m["id"] for m in bob_matches] == [src_a["id"]]
    assert bob_matches[0]["owner"]["username"] == alice.username
    assert bob_matches[0]["is_draft"] is False
    assert bob_matches[0]["match_reason"] == "Same source URL"
    assert bob_matches[0]["capture_device"] == "drone"
    assert bob_matches[0]["is_graphic"] is True
    assert bob_matches[0]["media"]["sha256"] == upload_a["sha256"]

    upload_b = _stage_jpeg(bob)
    bob_sha_probe = client.post(
        "/api/v1/sources/probe",
        json={"urls": [], "upload_id": upload_b["id"]},
        headers=login_as(client, bob),
    )
    assert bob_sha_probe.status_code == 200
    assert any(
        m["id"] == src_a["id"]
        and m["owner"]["username"] == alice.username
        and m["match_reason"] == "Same media file (SHA-256)"
        for m in bob_sha_probe.json()["matches"]
    )
    client.cookies.clear()

    # Alice probing her own URL and SHA-256 matches src_a and respects exclude_source_id.
    url_probe = client.post(
        "/api/v1/sources/probe",
        json={"urls": [f"http://example.com/post/{token}"]},
        headers=login_as(client, alice),
    )
    assert url_probe.status_code == 200, url_probe.text
    matches = url_probe.json()["matches"]
    assert [m["id"] for m in matches] == [src_a["id"]]
    assert matches[0]["owner"]["username"] == alice.username

    excluded = client.post(
        "/api/v1/sources/probe",
        json={"urls": [f"https://example.com/post/{token}"], "exclude_source_id": src_a["id"]},
        headers=login_as(client, alice),
    )
    assert src_a["id"] not in [m["id"] for m in excluded.json()["matches"]]
    client.cookies.clear()

    # Ranking: caller's own sources first (v1+ before v0), then other analysts (v1+ before v0).
    src_b = _create_source(
        bob,
        title=f"Bob published {token}",
        links=[{"url": f"https://example.com/post/{token}"}],
        upload_id=upload_b["id"],
    )
    bob_v0 = Source(
        owner_id=bob.id,
        version_no=0,
        title=f"Bob draft {token}",
        links=[SourceLink(url=f"https://example.com/post/{token}")],
    )
    alice_v0 = Source(
        owner_id=alice.id,
        version_no=0,
        title=f"Alice draft {token}",
        links=[SourceLink(url=f"https://example.com/post/{token}")],
    )
    # Exclusions: withheld, soft-deleted, superseded version, site source, deleted owner.
    withheld = Source(
        owner_id=alice.id,
        version_no=1,
        hidden_at=datetime.now(UTC),
        links=[SourceLink(url=f"https://example.com/post/{token}")],
    )
    soft_deleted = Source(
        owner_id=alice.id,
        version_no=1,
        deleted_at=datetime.now(UTC),
        links=[SourceLink(url=f"https://example.com/post/{token}")],
    )
    superseded = Source(
        owner_id=alice.id,
        version_no=1,
        head_id=uuid.UUID(src_a["id"]),
        links=[SourceLink(url=f"https://example.com/post/{token}")],
    )
    site = Site(owner_id=alice.id, name=f"Probe site {token}", kind="airbase")
    db.add(site)
    db.flush()
    site_src = Source(
        site_id=site.id,
        author_id=alice.id,
        capture_device="satellite",
        captured_at=datetime(2026, 5, 1, tzinfo=UTC),
        title=f"Site {token}",
        links=[SourceLink(url=f"https://example.com/post/{token}")],
    )
    gone_src = Source(
        owner_id=gone.id,
        version_no=1,
        title=f"Gone {token}",
        links=[SourceLink(url=f"https://example.com/post/{token}")],
    )
    gone.deleted_at = datetime.now(UTC)
    db.add_all([bob_v0, alice_v0, withheld, soft_deleted, superseded, site_src, gone_src])
    db.commit()

    ranked = client.post(
        "/api/v1/sources/probe",
        json={"urls": [f"https://example.com/post/{token}"]},
        headers=login_as(client, bob),
    )
    assert ranked.status_code == 200, ranked.text
    ranked_matches = ranked.json()["matches"]
    assert [m["id"] for m in ranked_matches] == [
        src_b["id"],
        str(bob_v0.id),
        src_a["id"],
        str(alice_v0.id),
    ]
    assert [(m["owner"]["username"], m["is_draft"]) for m in ranked_matches] == [
        (bob.username, False),
        (bob.username, True),
        (alice.username, False),
        (alice.username, True),
    ]
    client.cookies.clear()

    # The source detail page still carries no matching_copies field.
    assert "matching_copies" not in client.get(f"/api/v1/sources/{src_b['id']}").json()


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
    page2 = client.get(page1.links["next"]["url"])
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
        json={
            "kind": "source",
            "target_id": src_id,
            "reason": "illegal_content",
            "details": "Illegal footage that must be withheld.",
            "reporter_name": "Jane Doe",
            "reporter_email": "jane@example.org",
            "good_faith_confirmed": True,
        },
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


def test_search_sources_by_title_url_and_filters(db, make_user, make_tag):
    alice = make_user("srchalice")
    bob = make_user("srchbob")
    token = f"vidsrc{uuid.uuid4().hex[:8]}"
    tag = make_tag(f"tag-{token}")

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
    # Draft event source (v0) is public and included by default in search.
    det = make_event(
        db,
        author=alice,
        title="Draft detection",
        status=STATUS_DRAFT,
        source_url=f"https://t.me/{token}/draft",
    )
    det_src = det.event_sources[0].source
    det_src.title = f"Draft {token}"
    db.commit()
    det_src_id = str(det_src.id)

    # Title FTS + highlight + URL substring + filters (drafts included by default).
    by_title = client.get("/api/v1/search", params={"q": token, "type": "source"}).json()
    assert {h["id"] for h in by_title["hits"]} == {mine["id"], theirs["id"], det_src_id}
    mine_hit = next(h for h in by_title["hits"] if h["id"] == mine["id"])
    det_hit = next(h for h in by_title["hits"] if h["id"] == det_src_id)
    assert f"{HIGHLIGHT_START}{token}{HIGHLIGHT_STOP}" in mine_hit["title_highlight"]
    assert mine_hit["is_draft"] is False
    assert det_hit["is_draft"] is True

    # source_status filter isolates drafts or published sources.
    only_drafts = client.get(
        "/api/v1/search", params={"q": token, "type": "source", "source_status": "draft"}
    ).json()
    assert [h["id"] for h in only_drafts["hits"]] == [det_src_id]
    only_published = client.get(
        "/api/v1/search", params={"q": token, "type": "source", "source_status": "published"}
    ).json()
    assert {h["id"] for h in only_published["hits"]} == {mine["id"], theirs["id"]}
    bad_status = client.get("/api/v1/search", params={"q": token, "source_status": "unknown"})
    assert bad_status.status_code == 422

    # GET /sources supports is_draft filter (all by default).
    listed_all = client.get("/api/v1/sources", params={"q": token}).json()["items"]
    assert {item["id"] for item in listed_all} == {mine["id"], theirs["id"], det_src_id}
    listed_draft = client.get("/api/v1/sources", params={"q": token, "is_draft": "true"}).json()[
        "items"
    ]
    assert [item["id"] for item in listed_draft] == [det_src_id]
    listed_pub = client.get("/api/v1/sources", params={"q": token, "is_draft": "false"}).json()[
        "items"
    ]
    assert {item["id"] for item in listed_pub} == {mine["id"], theirs["id"]}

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


_CLIP_LINK = {"url": "https://t.me/reuse/1", "snapshot_url": "https://archive.ph/Reuse1"}


def _clip_source(owner, tag) -> dict:
    return _create_source(
        owner,
        title="Alice drone clip",
        capture_device="drone",
        captured_at="2026-06-01T09:30:00Z",
        capture_position={"lat": 48.02, "lng": 37.79},
        is_graphic=False,
        links=[_CLIP_LINK],
        tag_ids=[str(tag.id)],
        upload_id=_stage_jpeg(owner)["id"],
    )


def _clip_form(clip: dict, tag, **overrides) -> dict:
    """The source form an editor posts back for ``clip`` unchanged, with ``overrides`` applied."""
    form = {
        "title": "Alice drone clip",
        "role": "direct",
        "capture_device": "drone",
        "captured_at": "2026-06-01T09:30:00Z",
        "capture_position": {"lat": 48.02, "lng": 37.79},
        "is_graphic": False,
        "links": [_CLIP_LINK],
        "tag_ids": [str(tag.id)],
        "media_id": clip["media"]["id"],
    }
    return {**form, **overrides}


def _event_body(conflict, title: str, lat: float, lng: float, occurred_date: str, sources, **extra):
    return {
        "title": title,
        "lat": lat,
        "lng": lng,
        "occurred_date": occurred_date,
        "conflict_ids": [str(conflict.id)],
        "sources": sources,
        **extra,
    }


def test_event_source_reuse_single_owner_minimal_full_edit_and_cross_owner(
    db, make_user, make_tag, conflict
):
    """Attaching an existing source on events cites it with zero duplication, whoever owns it, and
    writes the source when its owner's form edits it."""
    from tests.events._helpers import staged_proof

    alice = make_user("reusealice")
    bob = make_user("reusebob")
    tag = make_tag("reusetag")

    alice_src = _clip_source(alice, tag)
    alice_src_id = alice_src["id"]
    alice_media_url = alice_src["media"]["storage_url"]
    orig_archived_at = alice_src["links"][0]["archived"]["archived_at"]

    # 1) Minimal API payload attaching own source satisfies publish floor with zero duplication.
    ev1 = client.post(
        "/api/v1/events",
        json=_event_body(
            conflict,
            "Event 1 minimal attach",
            48.5,
            37.8,
            "2026-06-01",
            [{"source_id": alice_src_id, "role": "direct"}],
            proof=staged_proof(alice),
        ),
        headers=login_as(client, alice),
    )
    assert ev1.status_code == 201, ev1.text
    ev1_src = ev1.json()["sources"][0]
    assert ev1_src["id"] == alice_src_id
    assert ev1_src["title"] == "Alice drone clip"
    assert ev1_src["media"]["id"] == alice_src["media"]["id"]
    assert ev1_src["links"][0]["archived"]["archived_at"] == orig_archived_at

    # 2) Full form payload unchanged also reuses alice_src with zero duplication.
    unchanged = _clip_form(
        alice_src,
        tag,
        id=None,
        source_id=alice_src_id,
        role="indirect",
        links=[{**_CLIP_LINK, "posted_at": None, "posted_at_precision": "instant"}],
        upload_id=None,
    )
    ev2 = client.post(
        "/api/v1/events",
        json=_event_body(
            conflict,
            "Event 2 full form unchanged",
            48.6,
            37.9,
            "2026-06-02",
            [unchanged],
            proof=staged_proof(alice),
        ),
        headers=login_as(client, alice),
    )
    assert ev2.status_code == 201, ev2.text
    assert ev2.json()["sources"][0]["id"] == alice_src_id

    # 3) Full form payload with an edit writes alice_src: the published events that cite it keep
    #    the version they cite.
    ev3 = client.post(
        "/api/v1/events",
        json=_event_body(
            conflict,
            "Event 3 edited attach",
            48.7,
            37.7,
            "2026-06-03",
            [_clip_form(alice_src, tag, source_id=alice_src_id, title="Alice drone clip cropped")],
            proof=staged_proof(alice),
        ),
        headers=login_as(client, alice),
    )
    assert ev3.status_code == 201, ev3.text
    ev3_src = ev3.json()["sources"][0]
    assert ev3_src["id"] == alice_src_id
    assert ev3_src["title"] == "Alice drone clip cropped"
    assert ev3_src["version_no"] == 2
    assert ev3_src["media"]["id"] == alice_src["media"]["id"]
    client.cookies.clear()
    for pinned_event in (ev1, ev2):
        [pinned] = client.get(f"/api/v1/events/{pinned_event.json()['id']}").json()["sources"]
        assert (pinned["head_id"], pinned["version_no"]) == (alice_src_id, 1)
        assert pinned["title"] == "Alice drone clip"
        assert pinned["media"]["storage_url"] == alice_media_url
    db.expire_all()
    assert db.get(Source, uuid.UUID(alice_src_id)).version_no == 2
    assert db.query(Source).filter(Source.duplicated_from_source_id.isnot(None)).count() == 0

    # 4) Another analyst attaching alice_src cites the same row.
    bob_ev = client.post(
        "/api/v1/events",
        json=_event_body(
            conflict,
            "Bob event reusing Alice source",
            48.8,
            37.6,
            "2026-06-04",
            [{"source_id": alice_src_id, "role": "direct"}],
            proof=staged_proof(bob),
        ),
        headers=login_as(client, bob),
    )
    assert bob_ev.status_code == 201, bob_ev.text
    bob_src = bob_ev.json()["sources"][0]
    assert bob_src["id"] == alice_src_id
    assert bob_src["media"]["id"] == alice_src["media"]["id"]
    assert bob_src["owner"]["username"] == alice.username
    db.expire_all()
    assert db.query(Source).filter(Source.duplicated_from_source_id.isnot(None)).count() == 0
    client.cookies.clear()


def test_event_source_reuse_on_events_and_versions(db, make_user, make_tag, conflict):
    """An event create and a version save accept a reused source and detect it as a change,
    including a swap for a twin with identical content."""
    from tests.events._helpers import staged_proof

    alice = make_user("reusealice")
    tag = make_tag("reusetag")

    alice_src = _clip_source(alice, tag)
    alice_src_id = alice_src["id"]
    ev1 = client.post(
        "/api/v1/events",
        json=_event_body(
            conflict,
            "Event 1 minimal attach",
            48.5,
            37.8,
            "2026-06-01",
            [{"source_id": alice_src_id, "role": "direct"}],
            proof=staged_proof(alice),
        ),
        headers=login_as(client, alice),
    )
    assert ev1.status_code == 201, ev1.text

    extra_alice_src = _create_source(
        alice,
        title="Second angle",
        links=[{"url": "https://t.me/reuse/2"}],
    )
    two_sources = [
        _clip_form(alice_src, tag, id=alice_src_id),
        {"source_id": extra_alice_src["id"], "role": "context"},
    ]

    # Attaching a source on POST /events/{id}/versions is recognized as a real change.
    ver_resp = client.post(
        f"/api/v1/events/{ev1.json()['id']}/versions",
        json=_event_body(
            conflict,
            "Event 1 minimal attach",
            48.5,
            37.8,
            "2026-06-01",
            two_sources,
            version_no=1,
        ),
        headers=login_as(client, alice),
    )
    assert ver_resp.status_code == 200, ver_resp.text
    assert [s["id"] for s in ver_resp.json()["sources"]] == [alice_src_id, extra_alice_src["id"]]

    # Replacing a source with a different source_id that holds identical content is still a change.
    twin_src = _create_source(
        alice,
        title="Alice drone clip",
        capture_device="drone",
        captured_at="2026-06-01T09:30:00Z",
        capture_position={"lat": 48.02, "lng": 37.79},
        links=[{"url": "https://t.me/reuse/1"}],
        tag_ids=[str(tag.id)],
        upload_id=_stage_jpeg(alice)["id"],
    )
    swap_resp = client.post(
        f"/api/v1/events/{ev1.json()['id']}/versions",
        json=_event_body(
            conflict,
            "Event 1 minimal attach",
            48.5,
            37.8,
            "2026-06-01",
            [{"source_id": twin_src["id"], "role": "direct"}],
            version_no=2,
        ),
        headers=login_as(client, alice),
    )
    assert swap_resp.status_code == 200, swap_resp.text
    assert [s["id"] for s in swap_resp.json()["sources"]] == [twin_src["id"]]
    client.cookies.clear()


def test_event_source_reuse_rejections_and_visibility(db, make_user, conflict):
    """Rejects both id and source_id, duplicate source_id, duplicate against id on geo, wrong
    media_id, site sources, hidden sources, deleted sources, and other analysts' private drafts."""
    from tests.events._helpers import staged_proof

    alice = make_user("rej_alice")
    bob = make_user("rej_bob")
    upload = _stage_jpeg(alice)
    alice_src = _create_source(
        alice,
        title="Valid source",
        links=[{"url": "https://t.me/rej/1"}],
        upload_id=upload["id"],
    )
    alice_src_id = alice_src["id"]

    # Both id and source_id rejected at schema layer (422).
    both_resp = client.post(
        "/api/v1/events",
        json=_event_body(
            conflict,
            "Invalid both",
            48.5,
            37.8,
            "2026-06-01",
            [{"id": alice_src_id, "source_id": alice_src_id, "role": "direct"}],
            proof=staged_proof(alice),
        ),
        headers=login_as(client, alice),
    )
    assert both_resp.status_code == 422

    # Duplicate source_id on one event rejected.
    dup_resp = client.post(
        "/api/v1/events",
        json=_event_body(
            conflict,
            "Duplicate attach",
            48.5,
            37.8,
            "2026-06-01",
            [
                {"source_id": alice_src_id, "role": "direct"},
                {"source_id": alice_src_id, "role": "context"},
            ],
            proof=staged_proof(alice),
        ),
        headers=login_as(client, alice),
    )
    assert dup_resp.status_code == 400
    assert error_code(dup_resp) == "source_not_found"

    # Duplicate against already-attached id on geo rejected.
    base_ev = client.post(
        "/api/v1/events",
        json={
            "title": "Base event",
            "lat": 48.5,
            "lng": 37.8,
            "occurred_date": "2026-06-01",
            "proof": staged_proof(alice),
            "conflict_ids": [str(conflict.id)],
            "sources": [{"source_id": alice_src_id, "role": "direct"}],
        },
        headers=login_as(client, alice),
    ).json()
    dup_on_edit = client.post(
        f"/api/v1/events/{base_ev['id']}/versions",
        json={
            "title": "Dup on edit",
            "lat": 48.5,
            "lng": 37.8,
            "occurred_date": "2026-06-01",
            "version_no": 1,
            "conflict_ids": [str(conflict.id)],
            "sources": [
                {
                    "id": alice_src_id,
                    "title": "Valid source",
                    "role": "direct",
                    "links": [{"url": "https://t.me/rej/1"}],
                    "media_id": alice_src["media"]["id"],
                },
                {"source_id": alice_src_id, "role": "context"},
            ],
        },
        headers=login_as(client, alice),
    )
    assert dup_on_edit.status_code == 400
    assert error_code(dup_on_edit) == "source_not_found"

    # Bogus media_id on attached source rejected with source_media_not_found.
    bad_media = client.post(
        "/api/v1/events",
        json=_event_body(
            conflict,
            "Bad media",
            48.5,
            37.8,
            "2026-06-01",
            [
                {
                    "source_id": alice_src_id,
                    "role": "direct",
                    "links": [{"url": "https://t.me/rej/1"}],
                    "media_id": str(uuid.uuid4()),
                }
            ],
            proof=staged_proof(alice),
        ),
        headers=login_as(client, alice),
    )
    assert bad_media.status_code == 400
    assert error_code(bad_media) == "source_media_not_found"
    client.cookies.clear()

    # Draft v0 source is public and attachable by another analyst; hidden, deleted, and site sources are rejected.
    det = make_event(
        db,
        author=alice,
        title="Public draft",
        status=STATUS_DRAFT,
        source_url="https://t.me/rej/draft",
        with_media=True,
    )
    draft_src_id = det.event_sources[0].source_id
    hidden_src = Source(
        owner_id=alice.id,
        hidden_at=datetime.now(UTC),
        title="Hidden",
        links=[SourceLink(url="https://t.me/rej/hidden")],
    )
    deleted_src = Source(
        owner_id=alice.id,
        deleted_at=datetime.now(UTC),
        title="Deleted",
        links=[SourceLink(url="https://t.me/rej/deleted")],
    )
    site = Site(owner_id=alice.id, name="Site rej", kind="airbase")
    db.add_all([hidden_src, deleted_src, site])
    db.flush()
    site_src = Source(
        site_id=site.id,
        author_id=alice.id,
        capture_device="satellite",
        captured_at=datetime(2026, 5, 1, tzinfo=UTC),
        title="Sat",
        links=[SourceLink(url="https://example.com/sat-rej")],
    )
    db.add(site_src)
    db.flush()
    sq = Polygon([(30.0, 10.0), (30.1, 10.0), (30.1, 10.1), (30.0, 10.1)])
    db.add(SiteContour(site_id=site.id, source_id=site_src.id, zone=from_shape(sq, srid=4326)))
    db.commit()

    bob_headers = login_as(client, bob)
    bob_proof = staged_proof(bob)
    for bad_id in (hidden_src.id, deleted_src.id, site_src.id):
        resp = client.post(
            "/api/v1/events",
            json=_event_body(
                conflict,
                "Unattachable",
                48.5,
                37.8,
                "2026-06-01",
                [{"source_id": str(bad_id), "role": "direct"}],
                proof=bob_proof,
            ),
            headers=bob_headers,
        )
        assert resp.status_code == 400
        assert error_code(resp) == "source_not_found"

    # Bob can attach Alice's v0 draft source to a geolocated event.
    attached = client.post(
        "/api/v1/events",
        json=_event_body(
            conflict,
            "Attaches draft source",
            48.5,
            37.8,
            "2026-06-01",
            [{"source_id": str(draft_src_id), "role": "direct"}],
            proof=bob_proof,
        ),
        headers=bob_headers,
    )
    assert attached.status_code == 201, attached.text
    assert attached.json()["sources"][0]["id"] == str(draft_src_id)
    assert attached.json()["sources"][0]["version_no"] == 0
    assert attached.json()["sources"][0]["is_draft"] is True
    client.cookies.clear()


def test_event_write_publish_event_ids_advances_selected_events_and_requires_note(
    db, make_user, make_tag, conflict
):
    from tests.events._helpers import staged_proof

    alice = make_user("pubalice")
    tag = make_tag("pubtag")
    src = _clip_source(alice, tag)
    src_id = src["id"]

    def create_citing_event(title: str) -> dict:
        resp = client.post(
            "/api/v1/events",
            json=_event_body(
                conflict,
                title,
                48.5,
                37.8,
                "2026-06-01",
                [{"source_id": src_id, "role": "direct"}],
                proof=staged_proof(alice),
            ),
            headers=login_as(client, alice),
        )
        assert resp.status_code == 201, resp.text
        client.cookies.clear()
        return resp.json()

    ev1 = create_citing_event("Event 1")
    ev2 = create_citing_event("Event 2")
    ev3 = create_citing_event("Event 3")

    updated_links_v2 = [{**_CLIP_LINK, "posted_at": "2026-06-01T10:00:00Z"}]

    # Passing publish_event_ids without a note (or blank note) returns 400 version_note_required.
    for note_kwargs in ({}, {"note": "   "}):
        missing_note = client.post(
            f"/api/v1/events/{ev1['id']}/versions",
            json=_event_body(
                conflict,
                "Event 1",
                48.5,
                37.8,
                "2026-06-01",
                [
                    _clip_form(
                        src,
                        tag,
                        id=src_id,
                        links=updated_links_v2,
                        publish_event_ids=[ev2["id"]],
                    )
                ],
                version_no=1,
                **note_kwargs,
            ),
            headers=login_as(client, alice),
        )
        assert missing_note.status_code == 400
        assert error_code(missing_note) == "version_note_required"
    assert client.get(f"/api/v1/sources/{src_id}").json()["version_no"] == 1
    assert client.get(f"/api/v1/events/{ev1['id']}").json()["version_no"] == 1

    # Editing the shared owned source on ev1 with publish_event_ids=[ev2] advances ev1 and ev2
    # while leaving unchecked ev3 on the superseded version.
    edited = client.post(
        f"/api/v1/events/{ev1['id']}/versions",
        json=_event_body(
            conflict,
            "Event 1",
            48.5,
            37.8,
            "2026-06-01",
            [
                _clip_form(
                    src,
                    tag,
                    id=src_id,
                    links=updated_links_v2,
                    publish_event_ids=[ev2["id"]],
                )
            ],
            version_no=1,
            note="Fix posted date",
        ),
        headers=login_as(client, alice),
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["version_no"] == 2
    assert edited.json()["sources"][0]["id"] == src_id
    assert edited.json()["sources"][0]["version_no"] == 2
    assert edited.json()["sources"][0]["links"][0]["posted_at"] == "2026-06-01T10:00:00Z"

    ev2_after = client.get(f"/api/v1/events/{ev2['id']}").json()
    assert ev2_after["version_no"] == 2
    assert ev2_after["sources"][0]["id"] == src_id
    assert ev2_after["sources"][0]["version_no"] == 2
    assert ev2_after["sources"][0]["links"][0]["posted_at"] == "2026-06-01T10:00:00Z"
    ev2_versions = (
        db.query(EventVersion)
        .filter(EventVersion.event_id == uuid.UUID(ev2["id"]))
        .order_by(EventVersion.version_no)
        .all()
    )
    assert [(v.version_no, v.note) for v in ev2_versions] == [(1, "Fix posted date")]

    ev3_after = client.get(f"/api/v1/events/{ev3['id']}").json()
    assert ev3_after["version_no"] == 1
    assert ev3_after["sources"][0]["head_id"] == src_id
    assert ev3_after["sources"][0]["version_no"] == 1
    assert ev3_after["sources"][0]["links"][0]["posted_at"] is None

    # Attaching and editing the shared owned source via POST /events with publish_event_ids=[ev3]
    # and note creates ev4 and publishes a new version of ev3.
    missing_submit_note = client.post(
        "/api/v1/events",
        json=_event_body(
            conflict,
            "Event 4 missing note",
            48.6,
            37.9,
            "2026-06-02",
            [
                _clip_form(
                    src,
                    tag,
                    source_id=src_id,
                    title="Alice drone clip v3",
                    links=updated_links_v2,
                    publish_event_ids=[ev3["id"]],
                )
            ],
            proof=staged_proof(alice),
        ),
        headers=login_as(client, alice),
    )
    assert missing_submit_note.status_code == 400
    assert error_code(missing_submit_note) == "version_note_required"

    ev4 = client.post(
        "/api/v1/events",
        json=_event_body(
            conflict,
            "Event 4",
            48.6,
            37.9,
            "2026-06-02",
            [
                _clip_form(
                    src,
                    tag,
                    source_id=src_id,
                    title="Alice drone clip v3",
                    links=updated_links_v2,
                    publish_event_ids=[ev3["id"]],
                )
            ],
            proof=staged_proof(alice),
            note="Add date",
        ),
        headers=login_as(client, alice),
    )
    assert ev4.status_code == 201, ev4.text
    assert ev4.json()["sources"][0]["version_no"] == 3
    assert ev4.json()["sources"][0]["title"] == "Alice drone clip v3"

    ev3_published = client.get(f"/api/v1/events/{ev3['id']}").json()
    assert ev3_published["version_no"] == 2
    assert ev3_published["sources"][0]["id"] == src_id
    assert ev3_published["sources"][0]["version_no"] == 3
    assert ev3_published["sources"][0]["title"] == "Alice drone clip v3"
    ev3_versions = (
        db.query(EventVersion)
        .filter(EventVersion.event_id == uuid.UUID(ev3["id"]))
        .order_by(EventVersion.version_no)
        .all()
    )
    assert [(v.version_no, v.note) for v in ev3_versions] == [(1, "Add date")]

    # Event write that publishes an existing published event invalidates points_cache.
    points_cache.set("points:stale", b"[]")
    pub_resp = client.post(
        "/api/v1/events",
        json=_event_body(
            conflict,
            "Event updating shared source",
            48.5,
            37.8,
            "2026-06-05",
            [
                _clip_form(
                    src,
                    tag,
                    source_id=src_id,
                    title="Alice drone clip v4",
                    links=updated_links_v2,
                    publish_event_ids=[ev1["id"]],
                )
            ],
            proof=staged_proof(alice),
            note="Refine clip title",
        ),
        headers=login_as(client, alice),
    )
    assert pub_resp.status_code == 201, pub_resp.text
    assert points_cache.get("points:stale") is None
    assert client.get(f"/api/v1/events/{ev1['id']}").json()["version_no"] == 3
    client.cookies.clear()


def test_event_write_publish_event_ids_two_sources_file_one_version(
    db, make_user, make_tag, conflict
):
    from tests.events._helpers import staged_proof

    alice = make_user("twoalice")
    tag = make_tag("twotag")
    src1 = _clip_source(alice, tag)
    link2 = {"url": "https://t.me/reuse/2", "snapshot_url": "https://archive.ph/Reuse2"}
    src2 = _create_source(
        alice,
        title="Alice second clip",
        capture_device="smartphone",
        links=[link2],
        tag_ids=[str(tag.id)],
        upload_id=_stage_jpeg(alice)["id"],
    )

    def create_pair_event(title: str) -> dict:
        resp = client.post(
            "/api/v1/events",
            json=_event_body(
                conflict,
                title,
                48.5,
                37.8,
                "2026-06-01",
                [
                    {"source_id": src1["id"], "role": "direct"},
                    {"source_id": src2["id"], "role": "indirect"},
                ],
                proof=staged_proof(alice),
            ),
            headers=login_as(client, alice),
        )
        assert resp.status_code == 201, resp.text
        client.cookies.clear()
        return resp.json()

    ev1 = create_pair_event("Pair event 1")
    ev2 = create_pair_event("Pair event 2")

    edited = client.post(
        f"/api/v1/events/{ev1['id']}/versions",
        json=_event_body(
            conflict,
            "Pair event 1",
            48.5,
            37.8,
            "2026-06-01",
            [
                _clip_form(
                    src1,
                    tag,
                    id=src1["id"],
                    title="Updated clip 1",
                    publish_event_ids=[ev2["id"]],
                ),
                {
                    "id": src2["id"],
                    "title": "Updated clip 2",
                    "role": "indirect",
                    "capture_device": "smartphone",
                    "is_graphic": False,
                    "links": [link2],
                    "tag_ids": [str(tag.id)],
                    "media_id": src2["media"]["id"],
                    "publish_event_ids": [ev2["id"]],
                },
            ],
            version_no=1,
            note="Update both shared sources",
        ),
        headers=login_as(client, alice),
    )
    assert edited.status_code == 200, edited.text

    ev2_after = client.get(f"/api/v1/events/{ev2['id']}").json()
    assert ev2_after["version_no"] == 2
    assert [(s["id"], s["title"], s["version_no"]) for s in ev2_after["sources"]] == [
        (src1["id"], "Updated clip 1", 2),
        (src2["id"], "Updated clip 2", 2),
    ]
    ev2_versions = (
        db.query(EventVersion)
        .filter(EventVersion.event_id == uuid.UUID(ev2["id"]))
        .order_by(EventVersion.version_no)
        .all()
    )
    assert [(v.version_no, v.note) for v in ev2_versions] == [(1, "Update both shared sources")]
    client.cookies.clear()


def test_event_write_replaces_draft_source_id_deletes_unshared_v0_only(db, make_user, conflict):
    from tests.events._helpers import staged_proof

    alice = make_user("repdraftalice")
    bob = make_user("repdraftbob")
    token = uuid.uuid4().hex[:8]

    bob_v1 = _create_source(
        bob,
        title=f"Bob canonical 1 {token}",
        capture_device="drone",
        links=[{"url": f"https://t.me/rep/{token}/bob1"}],
        upload_id=_stage_jpeg(bob)["id"],
    )
    bob_v1_2 = _create_source(
        bob,
        title=f"Bob canonical 2 {token}",
        links=[{"url": f"https://t.me/rep/{token}/bob2"}],
    )
    bob_v1_3 = _create_source(
        bob,
        title=f"Bob canonical 3 {token}",
        links=[{"url": f"https://t.me/rep/{token}/bob3"}],
    )
    bob_v1_4 = _create_source(
        bob,
        title=f"Bob canonical 4 {token}",
        links=[{"url": f"https://t.me/rep/{token}/bob4"}],
    )
    alice_v1 = _create_source(
        alice,
        title=f"Alice canonical {token}",
        capture_device="smartphone",
        links=[{"url": f"https://t.me/rep/{token}/alice-v1"}],
        upload_id=_stage_jpeg(alice)["id"],
    )
    bob_v0 = Source(
        owner_id=bob.id,
        version_no=0,
        links=[SourceLink(url=f"https://t.me/rep/{token}/bob-v0")],
    )
    db.add(bob_v0)
    db.commit()
    bob_v0_id = bob_v0.id

    # Draft event holding an unshared v0 source, a shared v0 source, and Alice's v1 source.
    draft_ev = make_event(
        db,
        author=alice,
        title="Draft to review",
        status=STATUS_DRAFT,
        source_url=f"https://t.me/rep/{token}/unshared-v0",
    )
    v0_unshared = draft_ev.event_sources[0].source
    v0_unshared.version_no = 0
    v0_shared = Source(
        owner_id=alice.id,
        version_no=0,
        links=[SourceLink(url=f"https://t.me/rep/{token}/shared-v0")],
    )
    db.add(v0_shared)
    db.flush()
    db.add(EventSource(event_id=draft_ev.id, source_id=v0_shared.id, role="indirect", position=1))
    db.add(
        EventSource(
            event_id=draft_ev.id,
            source_id=uuid.UUID(alice_v1["id"]),
            role="direct",
            position=2,
        )
    )
    sibling_ev = make_event(
        db,
        author=alice,
        title="Other event citing shared v0",
        status=STATUS_DRAFT,
        source_url=None,
        sources=[EventSource(role="direct", position=0, source=v0_shared)],
    )
    db.commit()
    v0_unshared_id, v0_shared_id, sibling_ev_id = v0_unshared.id, v0_shared.id, sibling_ev.id

    # Validation: replaces_draft_source_id without source_id is rejected with 422.
    bad = client.post(
        f"/api/v1/events/{draft_ev.id}/versions",
        json=_event_body(
            conflict,
            "Invalid replace",
            48.5,
            37.8,
            "2026-06-01",
            [
                {
                    "role": "direct",
                    "links": [{"url": f"https://t.me/rep/{token}/new"}],
                    "replaces_draft_source_id": str(v0_unshared_id),
                }
            ],
            proof=staged_proof(alice),
            version_no=0,
        ),
        headers=login_as(client, alice),
    )
    assert bad.status_code == 422
    client.cookies.clear()

    # Publish the draft event replacing v0_unshared with bob_v1 and also attempting to pass
    # v0_shared, alice_v1, and bob_v0 in replaces_draft_source_id across slots.
    published = client.post(
        f"/api/v1/events/{draft_ev.id}/versions",
        json=_event_body(
            conflict,
            "Reviewed draft event",
            48.5,
            37.8,
            "2026-06-01",
            [
                {
                    "source_id": bob_v1["id"],
                    "role": "direct",
                    "replaces_draft_source_id": str(v0_unshared_id),
                },
                {
                    "source_id": bob_v1_2["id"],
                    "role": "indirect",
                    "replaces_draft_source_id": str(v0_shared_id),
                },
                {
                    "source_id": bob_v1_3["id"],
                    "role": "indirect",
                    "replaces_draft_source_id": alice_v1["id"],
                },
                {
                    "source_id": bob_v1_4["id"],
                    "role": "indirect",
                    "replaces_draft_source_id": str(bob_v0_id),
                },
            ],
            proof=staged_proof(alice),
            version_no=0,
        ),
        headers=login_as(client, alice),
    )
    assert published.status_code == 200, published.text
    assert [s["id"] for s in published.json()["sources"]] == [
        bob_v1["id"],
        bob_v1_2["id"],
        bob_v1_3["id"],
        bob_v1_4["id"],
    ]
    client.cookies.clear()

    db.expire_all()
    # Unshared owner v0 source was deleted atomically; shared v0, v1+, and foreign v0 survived.
    assert db.get(Source, v0_unshared_id) is None
    assert db.get(Source, v0_shared_id) is not None
    assert db.get(Source, uuid.UUID(alice_v1["id"])) is not None
    assert db.get(Source, bob_v0_id) is not None
    assert db.get(EventSource, (sibling_ev_id, v0_shared_id)) is not None

    # The v0 event version history snapshot stays readable.
    versions_resp = client.get(f"/api/v1/events/{draft_ev.id}/versions")
    assert versions_resp.status_code == 200, versions_resp.text
    assert len(versions_resp.json()["items"]) == 1

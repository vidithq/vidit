"""Source impact preview on ``GET /events/{id}/close-preview`` and optional unused-source
deletion on ``POST /events/{id}/close``."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from app.models.case import CaseSource
from app.models.event import (
    STATUS_CLOSED,
    STATUS_DRAFT,
    STATUS_GEOLOCATED,
    Event,
    EventGeolocator,
)
from app.models.media import Media
from app.models.source import EventSource, Source, SourceLink
from app.services.storage import get_storage
from tests._fixtures import (
    TINY_JPEG,
    client,
    error_code,
    fake_sha256,
    make_case,
    make_detection,
    make_event,
    storage_key,
    stored_path,
)
from tests.conftest import login_as
from tests.events._helpers import source_spec, sources_field, stage_file, staged_proof


def _create_source_via_api(
    user,
    *,
    title: str,
    url: str,
    with_file: bool = False,
) -> dict:
    payload: dict = {"title": title, "links": [{"url": url}]}
    if with_file:
        payload["upload_id"] = stage_file(user)
    resp = client.post("/api/v1/sources", json=payload, headers=login_as(client, user))
    assert resp.status_code == 201, resp.text
    client.cookies.clear()
    return resp.json()


def _create_event_with_sources(user, conflict, *, title: str, specs: list[dict]) -> dict:
    resp = client.post(
        "/api/v1/events",
        json={
            "title": title,
            "lat": 48.5,
            "lng": 37.5,
            "occurred_date": "2026-06-01",
            "proof": staged_proof(user),
            "conflict_ids": [str(conflict.id)],
            "sources": specs,
        },
        headers=login_as(client, user),
    )
    assert resp.status_code == 201, resp.text
    client.cookies.clear()
    return resp.json()


def test_close_preview_auth_and_state_guards(db, author, second_user):
    geo = make_event(db, author=author)
    geo_id = geo.id

    # Unauthenticated -> 401.
    assert client.get(f"/api/v1/events/{geo_id}/close-preview").status_code == 401

    # Unknown id -> 404.
    resp = client.get(
        f"/api/v1/events/{uuid.uuid4()}/close-preview", headers=login_as(client, author)
    )
    assert resp.status_code == 404

    # Non-owner (including an active co-geolocator) -> 403.
    db.add(
        EventGeolocator(
            event_id=geo_id,
            user_id=second_user.id,
            state="active",
            joined_at=datetime.now(UTC),
        )
    )
    db.commit()
    resp = client.get(
        f"/api/v1/events/{geo_id}/close-preview", headers=login_as(client, second_user)
    )
    assert resp.status_code == 403

    # Soft-deleted or withheld event -> 404.
    soft_deleted = make_detection(db, author, deleted=True)
    assert (
        client.get(
            f"/api/v1/events/{soft_deleted.id}/close-preview", headers=login_as(client, author)
        ).status_code
        == 404
    )
    withheld = make_detection(db, author, hidden=True)
    assert (
        client.get(
            f"/api/v1/events/{withheld.id}/close-preview", headers=login_as(client, author)
        ).status_code
        == 404
    )

    # Already closed -> 409 invalid_state.
    closed_resp = client.post(
        f"/api/v1/events/{geo_id}/close",
        json={"close_reason": "Retracted"},
        headers=login_as(client, author),
    )
    assert closed_resp.status_code == 200
    preview_closed = client.get(
        f"/api/v1/events/{geo_id}/close-preview", headers=login_as(client, author)
    )
    assert preview_closed.status_code == 409
    assert error_code(preview_closed) == "invalid_state"


def test_close_preview_classifies_unused_shared_foreign_and_hidden_citations(
    db, author, second_user
):
    unused_v0 = Source(
        owner_id=author.id,
        version_no=0,
        title="Draft footage",
        links=[SourceLink(url="https://t.me/channel/101")],
    )
    unused_v1 = Source(
        owner_id=author.id,
        version_no=1,
        title="",
        links=[SourceLink(url="https://t.me/channel/102")],
    )
    shared_event_src = Source(
        owner_id=author.id,
        version_no=1,
        title="Shared with closed event",
        links=[SourceLink(url="https://t.me/channel/103")],
    )
    shared_case_src = Source(
        owner_id=author.id,
        version_no=1,
        title="In dossier",
        links=[SourceLink(url="https://t.me/channel/104")],
    )
    foreign_src = Source(
        owner_id=second_user.id,
        version_no=1,
        title="Bob clip",
        links=[SourceLink(url="https://t.me/channel/105")],
    )
    hidden_cited_src = Source(
        owner_id=author.id,
        version_no=1,
        title="Cited by hidden event",
        links=[SourceLink(url="https://t.me/channel/106")],
    )
    withheld_src = Source(
        owner_id=author.id,
        version_no=1,
        title="Withheld evidence",
        hidden_at=datetime.now(UTC),
        links=[SourceLink(url="https://t.me/channel/107")],
    )
    db.add_all(
        [
            unused_v0,
            unused_v1,
            shared_event_src,
            shared_case_src,
            foreign_src,
            hidden_cited_src,
            withheld_src,
        ]
    )
    db.flush()

    target = make_event(
        db,
        author=author,
        status=STATUS_DRAFT,
        title="Target draft",
        sources=[
            unused_v0,
            unused_v1,
            shared_event_src,
            shared_case_src,
            foreign_src,
            hidden_cited_src,
            withheld_src,
        ],
    )
    closed_sibling = make_event(
        db,
        author=author,
        status=STATUS_CLOSED,
        before_closed_status=STATUS_GEOLOCATED,
        title="Closed sibling",
        sources=[shared_event_src],
    )
    hidden_sibling = make_event(
        db,
        author=second_user,
        status=STATUS_GEOLOCATED,
        hidden=True,
        title="Secret withheld event",
        sources=[hidden_cited_src],
    )
    dossier = make_case(db, owner=second_user, title="Port dossier")
    db.add(CaseSource(case_id=dossier.id, source_id=shared_case_src.id, position=0))
    db.commit()

    resp = client.get(f"/api/v1/events/{target.id}/close-preview", headers=login_as(client, author))
    assert resp.status_code == 200, resp.text
    body = resp.json()

    # Unused preserves source order and omits withheld source for non-admin.
    assert [
        (s["id"], s["title"], s["links"][0]["url"], s["is_draft"]) for s in body["unused_sources"]
    ] == [
        (str(unused_v0.id), "Draft footage", "https://t.me/channel/101", True),
        (str(unused_v1.id), "", "https://t.me/channel/102", False),
    ]
    assert all(s["created_at"] for s in body["unused_sources"])

    kept_by_id = {row["source"]["id"]: row for row in body["kept_sources"]}
    assert set(kept_by_id) == {
        str(shared_event_src.id),
        str(shared_case_src.id),
        str(foreign_src.id),
        str(hidden_cited_src.id),
    }

    # Closed sibling event keeps source and is visible.
    assert kept_by_id[str(shared_event_src.id)]["is_foreign"] is False
    assert [
        (ev["id"], ev["title"], ev["status"])
        for ev in kept_by_id[str(shared_event_src.id)]["citing_events"]
    ] == [(str(closed_sibling.id), "Closed sibling", "closed")]
    assert kept_by_id[str(shared_event_src.id)]["citing_cases"] == []

    # Case citation keeps source.
    assert kept_by_id[str(shared_case_src.id)]["is_foreign"] is False
    assert kept_by_id[str(shared_case_src.id)]["citing_events"] == []
    assert [
        (c["id"], c["title"], c["owner"]["username"])
        for c in kept_by_id[str(shared_case_src.id)]["citing_cases"]
    ] == [(str(dossier.id), "Port dossier", second_user.username)]

    # Foreign source stays even with zero other citations.
    assert kept_by_id[str(foreign_src.id)]["is_foreign"] is True
    assert kept_by_id[str(foreign_src.id)]["source"]["owner"]["username"] == second_user.username
    assert kept_by_id[str(foreign_src.id)]["citing_events"] == []
    assert kept_by_id[str(foreign_src.id)]["citing_cases"] == []

    # Withheld citing event is counted without leaking its title or id.
    assert kept_by_id[str(hidden_cited_src.id)]["citing_events"] == []
    assert kept_by_id[str(hidden_cited_src.id)]["hidden_event_count"] == 1
    assert str(hidden_sibling.id) not in resp.text
    assert "Secret withheld event" not in resp.text


def test_close_preview_detects_cross_version_citations(db, author):
    head = Source(
        owner_id=author.id,
        version_no=2,
        title="Versioned source",
        links=[SourceLink(url="https://t.me/channel/201")],
    )
    db.add(head)
    db.flush()
    superseded = Source(
        owner_id=author.id,
        head_id=head.id,
        version_no=1,
        title="Versioned source v1",
        links=[SourceLink(url="https://t.me/channel/201")],
    )
    db.add(superseded)
    db.flush()

    target = make_event(db, author=author, title="Event on head", sources=[head])
    other = make_event(db, author=author, title="Event on v1", sources=[superseded])
    db.commit()

    resp = client.get(f"/api/v1/events/{target.id}/close-preview", headers=login_as(client, author))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["unused_sources"] == []
    assert len(body["kept_sources"]) == 1
    assert body["kept_sources"][0]["source"]["id"] == str(head.id)
    assert [
        (ev["id"], ev["title"], ev["status"]) for ev in body["kept_sources"][0]["citing_events"]
    ] == [(str(other.id), "Event on v1", "geolocated")]


def test_close_with_empty_delete_source_ids_keeps_all_sources(db, author):
    draft = make_detection(db, author, with_media=True)
    [src] = draft.sources
    src_id = src.id

    resp = client.post(
        f"/api/v1/events/{draft.id}/close",
        json={"close_reason": "Duplicate detection", "delete_source_ids": []},
        headers=login_as(client, author),
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == STATUS_CLOSED
    assert [s["id"] for s in resp.json()["sources"]] == [str(src_id)]

    db.expire_all()
    assert db.get(Source, src_id) is not None


def test_close_draft_with_delete_source_ids_deletes_selected_unused_only_and_sweeps_files(
    db, author, second_user
):
    storage = get_storage()
    unused_key = f"uploads/{uuid.uuid4()}/unused.jpg"
    kept_unused_key = f"uploads/{uuid.uuid4()}/kept-unused.jpg"
    shared_key = f"uploads/{uuid.uuid4()}/shared.jpg"
    foreign_key = f"uploads/{uuid.uuid4()}/foreign.jpg"
    storage.put(TINY_JPEG, unused_key, "image/jpeg")
    storage.put(TINY_JPEG, kept_unused_key, "image/jpeg")
    storage.put(TINY_JPEG, shared_key, "image/jpeg")
    storage.put(TINY_JPEG, foreign_key, "image/jpeg")
    unused_url = storage.public_url(unused_key)
    kept_unused_url = storage.public_url(kept_unused_key)
    shared_url = storage.public_url(shared_key)
    foreign_url = storage.public_url(foreign_key)

    unused_v0 = Source(
        owner_id=author.id,
        version_no=0,
        title="Unused draft clip",
        links=[SourceLink(url="https://t.me/channel/301")],
        media=Media(sha256=fake_sha256(), storage_url=unused_url, kind="image"),
    )
    kept_unused_v0 = Source(
        owner_id=author.id,
        version_no=0,
        title="Unselected draft clip",
        links=[SourceLink(url="https://t.me/channel/301b")],
        media=Media(sha256=fake_sha256(), storage_url=kept_unused_url, kind="image"),
    )
    unrelated_src = Source(
        owner_id=author.id,
        version_no=0,
        title="Unrelated owner source",
        links=[SourceLink(url="https://t.me/channel/301c")],
    )
    shared_src = Source(
        owner_id=author.id,
        version_no=1,
        title="Shared clip",
        links=[SourceLink(url="https://t.me/channel/302")],
        media=Media(sha256=fake_sha256(), storage_url=shared_url, kind="image"),
    )
    case_src = Source(
        owner_id=author.id,
        version_no=0,
        title="In owner case",
        links=[SourceLink(url="https://t.me/channel/303")],
    )
    foreign_src = Source(
        owner_id=second_user.id,
        version_no=1,
        title="Other analyst clip",
        links=[SourceLink(url="https://t.me/channel/304")],
        media=Media(sha256=fake_sha256(), storage_url=foreign_url, kind="image"),
    )
    withheld_src = Source(
        owner_id=author.id,
        version_no=1,
        title="Withheld clip",
        hidden_at=datetime.now(UTC),
        links=[SourceLink(url="https://t.me/channel/305")],
    )
    db.add_all(
        [
            unused_v0,
            kept_unused_v0,
            unrelated_src,
            shared_src,
            case_src,
            foreign_src,
            withheld_src,
        ]
    )
    db.flush()

    draft = make_event(
        db,
        author=author,
        status=STATUS_DRAFT,
        title="Draft to discard",
        sources=[unused_v0, kept_unused_v0, shared_src, case_src, foreign_src, withheld_src],
    )
    sibling = make_event(db, author=author, title="Live sibling", sources=[shared_src])
    dossier = make_case(db, owner=author, title="Owner case")
    db.add(CaseSource(case_id=dossier.id, source_id=case_src.id, position=0))
    db.commit()

    unused_id, kept_unused_id, unrelated_id, shared_id, case_src_id, foreign_id, withheld_id = (
        unused_v0.id,
        kept_unused_v0.id,
        unrelated_src.id,
        shared_src.id,
        case_src.id,
        foreign_src.id,
        withheld_src.id,
    )
    assert stored_path(unused_key).exists()
    assert stored_path(kept_unused_key).exists()
    assert stored_path(shared_key).exists()
    assert stored_path(foreign_key).exists()

    # Pass the selected unused source along with non-eligible and unrelated ids: only the selected
    # unused source cited by this event is deleted.
    resp = client.post(
        f"/api/v1/events/{draft.id}/close",
        json={
            "close_reason": "False positive",
            "delete_source_ids": [
                str(unused_id),
                str(unrelated_id),
                str(shared_id),
                str(case_src_id),
                str(foreign_id),
                str(withheld_id),
            ],
        },
        headers=login_as(client, author),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == STATUS_CLOSED
    assert body["before_closed_status"] == STATUS_DRAFT
    # Selected unused source is deleted; unselected unused, shared, case-cited, and foreign stay.
    assert [s["id"] for s in body["sources"]] == [
        str(kept_unused_id),
        str(shared_id),
        str(case_src_id),
        str(foreign_id),
    ]

    db.expire_all()
    assert db.get(Source, unused_id) is None
    assert db.get(Source, kept_unused_id) is not None
    assert db.get(Source, unrelated_id) is not None
    assert db.get(Source, shared_id) is not None
    assert db.get(Source, case_src_id) is not None
    assert db.get(Source, foreign_id) is not None
    # Non-admin close never deletes a withheld source.
    assert db.get(Source, withheld_id) is not None
    # Sibling still cites its shared source.
    assert (
        db.query(EventSource)
        .filter(EventSource.event_id == sibling.id, EventSource.source_id == shared_id)
        .one_or_none()
        is not None
    )
    # Unreferenced stored file of deleted source is swept; kept files remain.
    assert not stored_path(unused_key).exists()
    assert stored_path(kept_unused_key).exists()
    assert stored_path(shared_key).exists()
    assert stored_path(foreign_key).exists()


def test_close_geolocated_with_delete_source_ids_deletes_unused_and_superseded_versions(
    db, author, conflict
):
    src = _create_source_via_api(
        author,
        title="Sole footage",
        url="https://t.me/channel/401",
        with_file=True,
    )
    key = storage_key(src["media"]["storage_url"])
    assert stored_path(key).exists()

    created = _create_event_with_sources(
        author,
        conflict,
        title="Published event",
        specs=sources_field(source_spec(url=None, source_id=src["id"], role="direct")),
    )
    event_id = created["id"]

    # Edit the standalone source so a superseded v1 row exists while the event pins v1.
    patched = client.patch(
        f"/api/v1/sources/{src['id']}",
        json={"title": "Sole footage v2"},
        headers=login_as(client, author),
    )
    assert patched.status_code == 200, patched.text

    # Preview still sees the head as unused because only this event cites any version of it.
    preview = client.get(
        f"/api/v1/events/{event_id}/close-preview", headers=login_as(client, author)
    )
    assert preview.status_code == 200, preview.text
    assert [s["id"] for s in preview.json()["unused_sources"]] == [src["id"]]
    assert preview.json()["kept_sources"] == []

    # Closing with the head id in delete_source_ids deletes the head, its superseded v1, and sweeps the file.
    closed = client.post(
        f"/api/v1/events/{event_id}/close",
        json={"close_reason": "Wrong coordinates", "delete_source_ids": [src["id"]]},
        headers=login_as(client, author),
    )
    assert closed.status_code == 200, closed.text
    assert closed.json()["status"] == STATUS_CLOSED
    assert closed.json()["before_closed_status"] == STATUS_GEOLOCATED
    assert closed.json()["sources"] == []

    db.expire_all()
    assert db.get(Source, uuid.UUID(src["id"])) is None
    assert db.query(Source).filter(Source.head_id == uuid.UUID(src["id"])).count() == 0
    assert not stored_path(key).exists()
    assert db.get(Event, uuid.UUID(event_id)).status == STATUS_CLOSED

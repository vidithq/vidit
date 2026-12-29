"""Source versions: a public source moves on with each content change, and a published event
keeps the content it cites."""

from __future__ import annotations

import io
import time
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import osa
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.cache import points_cache
from app.database import engine
from app.models.case import CaseSource
from app.models.event import (
    STATUS_CLOSED,
    STATUS_DRAFT,
    Event,
    EventGeolocator,
    EventVersion,
)
from app.models.media import Media
from app.models.notification import Notification
from app.models.source import EventSource, Source, SourceLink
from app.models.user_preferences import UserPreferences
from app.services import cases, notification_delivery
from app.services.events.errors import EventSourceNotFoundError
from app.services.events.sources import cited_sources_still_exist, delete_orphan_sources
from app.services.osa.extensions import EXTENSION_SCHEMA_URL, VERSION_NO_FIELD
from app.services.sources import SourceNotFoundError, build_source_detail
from tests._fixtures import (
    case_description,
    client,
    error_code,
    make_case,
    make_event,
    storage_key,
    stored_keys,
    stored_path,
)
from tests._osa import DEFAULT_TS, build_osa_zip, image_bytes
from tests.conftest import login_as
from tests.events._helpers import stage_file, staged_proof


def _create_source(user, **payload) -> dict:
    payload.setdefault("upload_id", stage_file(user))
    resp = client.post("/api/v1/sources", json=payload, headers=login_as(client, user))
    assert resp.status_code == 201, resp.text
    client.cookies.clear()
    return resp.json()


def _publish(user, conflict, sources: list[dict], title: str = "Published event") -> dict:
    resp = client.post(
        "/api/v1/events",
        json={
            "title": title,
            "lat": 48.5,
            "lng": 37.8,
            "occurred_date": "2026-06-01",
            "conflict_ids": [str(conflict.id)],
            "sources": sources,
            "proof": staged_proof(user),
        },
        headers=login_as(client, user),
    )
    assert resp.status_code == 201, resp.text
    client.cookies.clear()
    return resp.json()


def _attach(source: dict, role: str = "direct") -> dict:
    return {"source_id": source["id"], "role": role}


def _event(event_id: str, user=None) -> dict:
    headers = login_as(client, user) if user is not None else {}
    resp = client.get(f"/api/v1/events/{event_id}", headers=headers)
    assert resp.status_code == 200, resp.text
    client.cookies.clear()
    return resp.json()


def _source(source_id: str, user=None):
    headers = login_as(client, user) if user is not None else {}
    resp = client.get(f"/api/v1/sources/{source_id}", headers=headers)
    client.cookies.clear()
    return resp


def _patch(source_id: str, user, **body):
    resp = client.patch(f"/api/v1/sources/{source_id}", json=body, headers=login_as(client, user))
    client.cookies.clear()
    return resp


def _shown(sources: list[dict]) -> list[dict]:
    """What a reader sees of each source: its content, without the row ids that name it."""
    shown = []
    for source in sources:
        content = {
            k: v for k, v in source.items() if k not in ("id", "head_id", "current_version_no")
        }
        if content["media"] is not None:
            content["media"] = {k: v for k, v in content["media"].items() if k != "id"}
        shown.append(content)
    return shown


def _stored_form(source: dict, **overrides: Any) -> dict:
    """A stored source of an event as its edit form posts it back, with ``overrides`` applied."""
    form = {
        "id": source["id"],
        "title": source["title"],
        "role": source["role"],
        "capture_device": source["capture_device"],
        "captured_at": source["captured_at"],
        "capture_position": source["capture_position"],
        "is_graphic": source["is_graphic"],
        "links": [
            {
                "url": link["url"],
                "posted_at": link["posted_at"],
                "posted_at_precision": link["posted_at_precision"],
                "snapshot_url": link["archived"]["url"] if link["archived"] else None,
            }
            for link in source["links"]
        ],
        "tag_ids": [tag["id"] for tag in source["tags"]],
        "media_id": source["media"]["id"] if source["media"] else None,
    }
    return {**form, **overrides}


def _save(event: dict, user, conflict, sources: list[dict], **overrides: Any):
    coords = event["coords"]
    resp = client.post(
        f"/api/v1/events/{event['id']}/versions",
        json={
            "title": event["title"],
            **({"lat": coords["lat"], "lng": coords["lng"]} if coords else {}),
            "occurred_date": event["occurred_date"],
            "conflict_ids": [str(conflict.id)],
            "sources": sources,
            "version_no": event["version_no"],
            **overrides,
        },
        headers=login_as(client, user),
    )
    client.cookies.clear()
    return resp


def _updated_at(db, event_id: str):
    db.expire_all()
    return db.get(Event, uuid.UUID(event_id)).updated_at


def _superseded(db, head_id: str) -> list[Source]:
    db.expire_all()
    return (
        db.query(Source)
        .filter(Source.head_id == uuid.UUID(head_id))
        .order_by(Source.version_no)
        .all()
    )


def _filed(db, event_id: str) -> list[EventVersion]:
    return (
        db.query(EventVersion)
        .filter(EventVersion.event_id == uuid.UUID(event_id))
        .order_by(EventVersion.version_no)
        .all()
    )


def test_a_patch_pins_the_published_event_and_moves_the_detection_and_the_case(
    db, make_user, conflict
):
    alice = make_user("veralice")
    bob = make_user("verbob")
    links = [{"url": f"https://t.me/versions/1{n}"} for n in range(6)]
    src = _create_source(alice, title="Clip", links=links)
    assert (src["version_no"], src["head_id"]) == (1, None)

    published = _publish(alice, conflict, [_attach(src)])
    detection = make_event(db, author=alice, status=STATUS_DRAFT, source_url=None)
    db.add(
        EventSource(
            event_id=detection.id, source_id=uuid.UUID(src["id"]), role="direct", position=0
        )
    )
    db.commit()
    case = client.post(
        "/api/v1/cases",
        json={
            "title": "Case",
            "description": case_description()["description"],
            "source_ids": [src["id"]],
        },
        headers=login_as(client, alice),
    )
    assert case.status_code == 201, case.text
    approval = client.post(
        f"/api/v1/events/{published['id']}/approvals",
        json={"version_no": 1},
        headers=login_as(client, bob),
    )
    assert approval.status_code == 201, approval.text
    client.cookies.clear()
    before = _event(published["id"])
    updated_at = _updated_at(db, published["id"])

    patched = _patch(src["id"], alice, title="Clip, corrected")
    assert patched.status_code == 200, patched.text
    head = patched.json()
    assert (head["id"], head["title"]) == (src["id"], "Clip, corrected")
    assert (head["version_no"], head["head_id"]) == (2, None)

    after = _event(published["id"])
    assert after["version_no"] == 1
    assert _updated_at(db, published["id"]) == updated_at
    assert _shown(after["sources"]) == _shown(before["sources"])
    [pinned] = after["sources"]
    assert pinned["id"] != src["id"]
    assert (pinned["version_no"], pinned["head_id"], pinned["title"]) == (1, src["id"], "Clip")
    assert _filed(db, published["id"]) == []
    approvals = client.get(f"/api/v1/events/{published['id']}/approvals").json()["items"]
    assert [(a["id"], a["current"]) for a in approvals] == [(approval.json()["id"], True)]

    [detected] = _event(str(detection.id), alice)["sources"]
    assert (detected["id"], detected["title"]) == (src["id"], "Clip, corrected")
    [collected] = client.get(f"/api/v1/cases/{case.json()['id']}").json()["sources"]
    assert (collected["id"], collected["title"]) == (src["id"], "Clip, corrected")

    # No published event cites the head now: the next write still files version 2.
    again = _patch(src["id"], alice, title="Clip, corrected twice")
    assert again.status_code == 200, again.text
    assert again.json()["version_no"] == 3
    assert [row.title for row in _superseded(db, src["id"])] == ["Clip", "Clip, corrected"]
    assert _event(published["id"])["sources"][0]["title"] == "Clip"


def test_a_patch_that_changes_nothing_files_no_version(db, make_user, conflict):
    alice = make_user("veralice")
    src = _create_source(alice, title="Clip", links=[{"url": "https://t.me/versions/noop"}])
    published = _publish(alice, conflict, [_attach(src)])

    same = _patch(src["id"], alice, title="Clip", links=[{"url": "https://t.me/versions/noop"}])
    assert same.status_code == 200, same.text
    assert same.json()["version_no"] == 1
    assert _superseded(db, src["id"]) == []
    assert _event(published["id"])["sources"][0]["id"] == src["id"]


def test_recording_an_archived_copy_on_a_cited_link_is_a_new_version(db, make_user, conflict):
    alice = make_user("veralice")
    url = "https://t.me/versions/archive"
    src = _create_source(alice, title="Clip", links=[{"url": url}])
    published = _publish(alice, conflict, [_attach(src)])

    patched = _patch(
        src["id"], alice, links=[{"url": url, "snapshot_url": "https://archive.ph/Vers1"}]
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["version_no"] == 2
    assert patched.json()["links"][0]["archived"]["provider"] == "archive_today"
    [pinned] = _event(published["id"])["sources"]
    assert pinned["head_id"] == src["id"]
    assert pinned["links"][0]["archived"] is None


def test_a_source_at_the_version_ceiling_takes_only_archived_copies(db, make_user):
    alice = make_user("veralice")
    url = "https://t.me/versions/ceiling"
    src = _create_source(alice, title="Clip", links=[{"url": url}])
    db.get(Source, uuid.UUID(src["id"])).version_no = 100
    db.commit()

    refused = _patch(src["id"], alice, title="Clip, corrected")
    assert (refused.status_code, error_code(refused)) == (409, "version_limit")
    archived = _patch(
        src["id"], alice, links=[{"url": url, "snapshot_url": "https://archive.ph/Ceil1"}]
    )
    assert archived.status_code == 200, archived.text
    assert archived.json()["version_no"] == 101


def test_an_event_form_edit_moves_its_event_and_pins_the_other(db, make_user, conflict):
    alice = make_user("veralice")
    src = _create_source(alice, title="Shared clip", links=[{"url": "https://t.me/versions/2"}])
    editing = _publish(alice, conflict, [_attach(src)], title="Editing event")
    other = _publish(alice, conflict, [_attach(src)], title="Other event")
    other_before = _event(other["id"])
    updated_at = _updated_at(db, other["id"])

    saved = _save(
        editing,
        alice,
        conflict,
        [_stored_form(editing["sources"][0], title="Shared clip, cropped")],
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["version_no"] == 2
    [moved] = body["sources"]
    assert (moved["id"], moved["title"]) == (src["id"], "Shared clip, cropped")
    assert (moved["version_no"], moved["head_id"]) == (2, None)
    [filed] = _filed(db, editing["id"])
    assert filed.version_no == 1
    assert [s["title"] for s in filed.snapshot["sources"]] == ["Shared clip"]

    other_after = _event(other["id"])
    assert other_after["version_no"] == 1
    assert _updated_at(db, other["id"]) == updated_at
    assert _shown(other_after["sources"]) == _shown(other_before["sources"])
    assert other_after["sources"][0]["head_id"] == src["id"]
    assert _filed(db, other["id"]) == []
    assert len(_superseded(db, src["id"])) == 1


def test_an_attached_source_edited_in_a_form_writes_its_head(db, make_user, conflict):
    alice = make_user("veralice")
    src = _create_source(alice, title="Attached clip", links=[{"url": "https://t.me/versions/3"}])
    first = _publish(alice, conflict, [_attach(src)])

    second = _publish(
        alice,
        conflict,
        [
            {
                **_stored_form({**src, "role": "direct"}, title="Attached clip, renamed"),
                "id": None,
                "source_id": src["id"],
            }
        ],
    )
    [attached] = second["sources"]
    assert (attached["id"], attached["title"]) == (src["id"], "Attached clip, renamed")
    assert attached["version_no"] == 2
    [pinned] = _event(first["id"])["sources"]
    assert (pinned["head_id"], pinned["title"]) == (src["id"], "Attached clip")
    assert (
        db.query(Source).filter(Source.duplicated_from_source_id == uuid.UUID(src["id"])).all()
        == []
    )


def test_a_source_edit_fails_fast_while_another_citing_event_is_being_written(
    db, make_user, conflict
):
    alice = make_user("veralice")
    src = _create_source(alice, title="Shared clip", links=[{"url": "https://t.me/versions/11"}])
    editing = _publish(alice, conflict, [_attach(src)], title="Editing event")
    other = _publish(alice, conflict, [_attach(src)], title="Other event")

    with engine.connect() as holder, holder.begin():
        holder.execute(text("SELECT id FROM events WHERE id = :id FOR UPDATE"), {"id": other["id"]})
        refused = _save(
            editing,
            alice,
            conflict,
            [_stored_form(editing["sources"][0], title="Shared clip, cropped")],
        )
    assert (refused.status_code, error_code(refused)) == (409, "lock_timeout")
    assert _source(src["id"]).json()["title"] == "Shared clip"
    assert _event(editing["id"])["version_no"] == 1


def test_a_patch_checks_the_owner_before_it_locks_an_event(db, make_user, conflict):
    alice = make_user("veralice")
    bob = make_user("verbob")
    src = _create_source(alice, title="Shared clip", links=[{"url": "https://t.me/versions/12"}])
    event = _publish(alice, conflict, [_attach(src)])

    with engine.connect() as holder, holder.begin():
        holder.execute(text("SELECT id FROM events WHERE id = :id FOR UPDATE"), {"id": event["id"]})
        foreign = _patch(
            src["id"], bob, title="Taken", publish_event_ids=[event["id"]], version_note="Mine"
        )
        busy = _patch(src["id"], alice, title="Shared clip, cropped")
    assert (foreign.status_code, error_code(foreign)) == (403, "not_authorized")
    assert (busy.status_code, error_code(busy)) == (409, "lock_timeout")
    assert _source(src["id"]).json()["title"] == "Shared clip"


def test_a_source_a_published_event_cites_moves_on_with_each_change(db, make_user, conflict):
    alice = make_user("veralice")
    published = _publish(
        alice,
        conflict,
        [
            {
                "role": "direct",
                "title": "Published clip",
                "links": [{"url": "https://t.me/versions/4"}],
                "upload_id": stage_file(alice),
            }
        ],
    )
    assert _source(published["sources"][0]["id"], alice).json()["next_version_no"] == 2

    # The event's own correction moves the source on and files version 1.
    corrected = _save(
        published,
        alice,
        conflict,
        [_stored_form(published["sources"][0], title="Published clip, corrected")],
    )
    assert corrected.status_code == 200, corrected.text
    [source] = corrected.json()["sources"]
    assert (source["version_no"], source["head_id"]) == (2, None)
    assert [row.version_no for row in _superseded(db, source["id"])] == [1]

    again = _save(
        corrected.json(),
        alice,
        conflict,
        [_stored_form(source, title="Published clip, second pass")],
    )
    assert again.status_code == 200, again.text
    [source] = again.json()["sources"]
    assert (source["version_no"], source["head_id"]) == (3, None)
    assert [row.version_no for row in _superseded(db, source["id"])] == [1, 2]


def test_an_uncited_standalone_source_moves_on_with_each_content_change(db, make_user):
    alice = make_user("veralice")
    src = _create_source(alice, title="Clip", links=[{"url": "https://t.me/versions/alone"}])
    assert _source(src["id"], alice).json()["next_version_no"] == 2

    patched = _patch(src["id"], alice, title="Clip, corrected")
    assert patched.status_code == 200, patched.text
    assert (patched.json()["version_no"], patched.json()["next_version_no"]) == (2, 3)
    assert [(v["version_no"], v["event_citation_count"]) for v in patched.json()["versions"]] == [
        (2, 0),
        (1, 0),
    ]
    [first] = _superseded(db, src["id"])
    assert (first.version_no, first.title) == (1, "Clip")

    flagged = _patch(src["id"], alice, is_graphic=True)
    assert flagged.status_code == 200, flagged.text
    assert (flagged.json()["is_graphic"], flagged.json()["version_no"]) == (True, 2)
    assert flagged.json()["next_version_no"] == 3


def test_three_edits_store_versions_one_to_three_and_the_detail_lists_them(db, make_user):
    alice = make_user("veralice")
    src = _create_source(alice, title="Clip v1", links=[{"url": "https://t.me/versions/three"}])
    for title in ("Clip v2", "Clip v3", "Clip v4"):
        assert _patch(src["id"], alice, title=title).status_code == 200

    assert [(row.version_no, row.title) for row in _superseded(db, src["id"])] == [
        (1, "Clip v1"),
        (2, "Clip v2"),
        (3, "Clip v3"),
    ]
    detail = _source(src["id"]).json()
    assert [(v["version_no"], v["event_citation_count"]) for v in detail["versions"]] == [
        (4, 0),
        (3, 0),
        (2, 0),
        (1, 0),
    ]


def test_an_uncited_version_reads_as_its_head_reads(db, make_user, admin_user, conflict):
    alice = make_user("veralice")
    bob = make_user("verbob")
    draft = make_event(db, author=alice, status=STATUS_DRAFT, with_media=True)
    [source_id] = [str(es.source_id) for es in draft.event_sources]
    published = _publish(alice, conflict, [{"source_id": source_id, "role": "direct"}])
    assert _patch(source_id, alice, title="Clip, v2").status_code == 200
    assert _patch(source_id, alice, title="Clip, v3").status_code == 200
    uncited = next(row for row in _superseded(db, source_id) if row.version_no == 1)
    assert _source(str(uncited.id), bob).json()["version_no"] == 1

    # Closing the citing event does not hide a live source or its versions.
    pub_row = db.get(Event, uuid.UUID(published["id"]))
    pub_row.status = STATUS_CLOSED
    pub_row.closed_at = datetime.now(UTC)
    db.commit()
    for reader in (None, bob, alice):
        assert _source(source_id, reader).status_code == 200
        assert _source(str(uncited.id), reader).status_code == 200

    # Withholding the head hides both the head and its uncited versions from non-admins.
    head_row = db.get(Source, uuid.UUID(source_id))
    head_row.hidden_at = datetime.now(UTC)
    db.commit()
    for reader in (None, bob, alice):
        assert _source(source_id, reader).status_code == 404
        assert _source(str(uncited.id), reader).status_code == 404
    assert _source(str(uncited.id), admin_user).status_code == 200


def test_a_v0_draft_source_validates_on_first_save_or_event_publish(db, make_user, conflict):
    alice = make_user("veralice")
    bob = make_user("verbob")

    # 1) A v0 source on a draft event is public and shows the draft in cited_events.
    draft = make_event(db, author=alice, status=STATUS_DRAFT, with_media=True)
    [source_id] = [str(es.source_id) for es in draft.event_sources]
    initial = _source(source_id).json()
    assert (initial["version_no"], initial["is_draft"], initial["next_version_no"]) == (0, True, 1)
    assert initial["event_citation_count"] == 1
    assert [(e["id"], e["cited_version_no"]) for e in initial["cited_events"]] == [
        (str(draft.id), 0)
    ]

    # Publishing the draft event advances its uncited-by-geolocated v0 source to v1 with no
    # superseded v0 row.
    event = _event(str(draft.id), alice)
    published = _save(
        event,
        alice,
        conflict,
        [_stored_form(event["sources"][0], title="Published clip")],
        proof=staged_proof(alice),
    )
    assert published.status_code == 200, published.text
    assert published.json()["version_no"] == 1
    [source] = published.json()["sources"]
    assert (source["id"], source["title"], source["version_no"], source["is_draft"]) == (
        source_id,
        "Published clip",
        1,
        False,
    )
    assert _superseded(db, source_id) == []
    assert _source(source_id, alice).json()["next_version_no"] == 2

    # 2) First human PATCH on a v0 source with no field changes promotes v0 to v1 without a note.
    draft_unchanged = make_event(db, author=alice, status=STATUS_DRAFT, with_media=True)
    [unchanged_id] = [str(es.source_id) for es in draft_unchanged.event_sources]
    promoted = _patch(unchanged_id, alice)
    assert promoted.status_code == 200, promoted.text
    assert (
        promoted.json()["version_no"],
        promoted.json()["is_draft"],
        promoted.json()["next_version_no"],
    ) == (1, False, 2)
    assert _superseded(db, unchanged_id) == []

    # 3) First human PATCH with edits on an unpinned v0 source promotes v0 to v1 with no archive.
    draft_edited = make_event(db, author=alice, status=STATUS_DRAFT, with_media=True)
    [edited_id] = [str(es.source_id) for es in draft_edited.event_sources]
    corrected = _patch(edited_id, alice, title="Draft clip, corrected")
    assert corrected.status_code == 200, corrected.text
    assert (
        corrected.json()["version_no"],
        corrected.json()["is_draft"],
        corrected.json()["next_version_no"],
    ) == (1, False, 2)
    assert _superseded(db, edited_id) == []

    # 4) A v0 source cited by another analyst's geolocated event archives v0 on edit and notifies.
    draft_pinned = make_event(db, author=alice, status=STATUS_DRAFT, with_media=True)
    [pinned_id] = [str(es.source_id) for es in draft_pinned.event_sources]
    bob_event = _publish(bob, conflict, [{"source_id": pinned_id, "role": "direct"}])
    assert bob_event["sources"][0]["version_no"] == 0

    advanced = _patch(pinned_id, alice, title="Alice verified clip")
    assert advanced.status_code == 200, advanced.text
    assert (advanced.json()["version_no"], advanced.json()["is_draft"]) == (1, False)
    superseded_rows = _superseded(db, pinned_id)
    assert [row.version_no for row in superseded_rows] == [0]
    bob_after = _event(bob_event["id"], bob)
    assert (bob_after["sources"][0]["head_id"], bob_after["sources"][0]["version_no"]) == (
        pinned_id,
        0,
    )
    notifs = (
        db.query(Notification)
        .filter(Notification.user_id == bob.id, Notification.kind == "source_version_published")
        .all()
    )
    assert len(notifs) == 1

    # 5) Detaching a source in an event form does not delete the source.
    replacement = _create_source(
        alice, title="Replacement clip", links=[{"url": "https://t.me/versions/repl"}]
    )
    detached_event = _event(published.json()["id"], alice)
    replaced = _save(
        detached_event,
        alice,
        conflict,
        [_attach(replacement)],
        version_no=1,
    )
    assert replaced.status_code == 200, replaced.text
    assert _source(source_id).status_code == 200


def test_a_superseded_version_refuses_every_write(db, make_user, conflict):
    alice = make_user("veralice")
    src = _create_source(alice, title="Clip", links=[{"url": "https://t.me/versions/5"}])
    published = _publish(alice, conflict, [_attach(src)])
    assert _patch(src["id"], alice, title="Clip, corrected").status_code == 200
    event = _event(published["id"], alice)
    [pinned] = event["sources"]

    refused = _patch(pinned["id"], alice, title="Rewritten history")
    assert (refused.status_code, error_code(refused)) == (409, "source_version_superseded")
    deleted = client.delete(f"/api/v1/sources/{pinned['id']}", headers=login_as(client, alice))
    assert (deleted.status_code, error_code(deleted)) == (409, "source_version_superseded")

    # The head is cited through its superseded version, so it cannot be deleted either.
    in_use = client.delete(f"/api/v1/sources/{src['id']}", headers=login_as(client, alice))
    assert (in_use.status_code, error_code(in_use)) == (409, "source_in_use")
    client.cookies.clear()

    form_edit = _save(event, alice, conflict, [_stored_form(pinned, title="Rewritten history")])
    assert (form_edit.status_code, error_code(form_edit)) == (409, "source_version_superseded")

    # Posted back unchanged, it stays cited: the event's own fields and the source's role move.
    kept = _save(
        event, alice, conflict, [_stored_form(pinned, role="indirect")], title="Renamed event"
    )
    assert kept.status_code == 200, kept.text
    assert [(s["id"], s["role"]) for s in kept.json()["sources"]] == [(pinned["id"], "indirect")]

    # A superseded version is no source to attach.
    attach = client.post(
        "/api/v1/events",
        json={
            "title": "Attach superseded",
            "lat": 48.5,
            "lng": 37.8,
            "occurred_date": "2026-06-01",
            "conflict_ids": [str(conflict.id)],
            "sources": [_attach(pinned)],
            "proof": staged_proof(alice),
        },
        headers=login_as(client, alice),
    )
    assert (attach.status_code, error_code(attach)) == (400, "source_not_found")


def test_reads_list_heads_and_count_the_events_citing_any_version(db, make_user, conflict):
    alice = make_user("veralice")
    token = f"versrc{uuid.uuid4().hex[:8]}"
    url = f"https://t.me/{token}/1"
    src = _create_source(alice, title=f"Clip {token}", links=[{"url": url}])
    twin = _create_source(alice, title="Twin", links=[{"url": url}], upload_id=None)
    published = _publish(alice, conflict, [_attach(src)])
    assert _patch(src["id"], alice, title=f"Clip {token} corrected").status_code == 200
    [pinned] = _event(published["id"])["sources"]

    headers = login_as(client, alice)
    mine = client.get(f"/api/v1/sources?scope=mine&q={token}", headers=headers).json()
    assert {item["id"]: item["event_citation_count"] for item in mine["items"]} == {
        src["id"]: 1,
        twin["id"]: 0,
    }
    probe = client.post("/api/v1/sources/probe", json={"urls": [url]}, headers=headers).json()
    assert {m["id"] for m in probe["matches"]} == {src["id"], twin["id"]}
    client.cookies.clear()
    public = client.get(f"/api/v1/sources?scope=public&q={token}").json()
    assert {item["id"] for item in public["items"]} == {src["id"], twin["id"]}
    profile = client.get(f"/api/v1/users/{alice.username}/sources").json()
    assert pinned["id"] not in [item["id"] for item in profile]
    search = client.get(f"/api/v1/search?type=source&q={token}").json()
    found = [hit["id"] for hit in search["hits"]]
    assert src["id"] in found and pinned["id"] not in found

    head = _source(src["id"], alice).json()
    assert [(e["id"], e["cited_version_no"]) for e in head["cited_events"]] == [
        (published["id"], 1)
    ]
    assert (head["event_citation_count"], head["can_edit"], head["can_delete"]) == (1, True, False)

    version = _source(pinned["id"], alice).json()
    assert (version["head_id"], version["version_no"]) == (src["id"], 1)
    assert version["title"] == f"Clip {token}"
    assert [(e["id"], e["cited_version_no"]) for e in version["cited_events"]] == [
        (published["id"], 1)
    ]
    assert (version["can_edit"], version["can_delete"]) == (False, False)
    assert "matching_copies" not in version


def test_a_replaced_file_stays_readable_on_the_pinned_event_and_is_stored_once(
    db, make_user, conflict
):
    alice = make_user("veralice")
    src = _create_source(alice, title="Clip", links=[{"url": "https://t.me/versions/6"}])
    old_url = src["media"]["storage_url"]
    published = _publish(alice, conflict, [_attach(src)])

    replaced = _patch(src["id"], alice, upload_id=stage_file(alice, filename="recut.jpg"))
    assert replaced.status_code == 200, replaced.text
    new_url = replaced.json()["media"]["storage_url"]
    assert new_url != old_url

    [pinned] = _event(published["id"])["sources"]
    assert pinned["media"]["storage_url"] == old_url
    assert pinned["media"]["sha256"] == src["media"]["sha256"]
    assert stored_path(storage_key(old_url)).exists()
    assert stored_path(storage_key(new_url)).exists()
    db.expire_all()
    [old_row] = db.query(Media).filter(Media.storage_url == old_url).all()
    assert str(old_row.source_id) == pinned["id"]

    # Removing the head's file later keeps it on version 2, and leaves the pinned one alone.
    assert _patch(src["id"], alice, remove_media=True).status_code == 200
    assert stored_path(storage_key(new_url)).exists()
    assert stored_path(storage_key(old_url)).exists()
    db.expire_all()
    assert [row.source_id for row in db.query(Media).filter(Media.storage_url == new_url)] == [
        _superseded(db, src["id"])[1].id
    ]


def test_moderation_applies_to_every_version(db, make_user, conflict):
    alice = make_user("veralice")
    admin = make_user("veradmin", is_admin=True)
    src = _create_source(alice, title="Clip", links=[{"url": "https://t.me/versions/7"}])
    published = _publish(alice, conflict, [_attach(src)])
    assert _patch(src["id"], alice, title="Clip, corrected").status_code == 200
    [pinned] = _event(published["id"])["sources"]

    def resolve(target_id: str, reason: str, resolution: str) -> None:
        payload: dict[str, object] = {"kind": "source", "target_id": target_id, "reason": reason}
        if reason != "graphic_not_flagged":
            payload.update(
                {
                    "details": "Takedown report for moderation test.",
                    "reporter_name": "Jane Doe",
                    "reporter_email": "jane@example.org",
                    "good_faith_confirmed": True,
                }
            )
        report = client.post("/api/v1/reports", json=payload)
        assert report.status_code == 201, report.text
        resolved = client.post(
            f"/api/v1/admin/reports/{report.json()['id']}/resolve",
            json={"resolution": resolution},
            headers=login_as(client, admin),
        )
        assert resolved.status_code == 200, resolved.text
        client.cookies.clear()

    written_at = _superseded(db, src["id"])[0].updated_at

    # A verdict on the superseded version reaches the head, and one on the head reaches it.
    resolve(pinned["id"], "graphic_not_flagged", "marked_graphic")
    assert _source(src["id"]).json()["is_graphic"] is True
    assert _event(published["id"])["sources"][0]["is_graphic"] is True
    assert _event(published["id"])["version_no"] == 1

    resolve(src["id"], "illegal_content", "hidden")
    assert _source(src["id"]).status_code == 404
    assert _source(pinned["id"]).status_code == 404
    assert _source(pinned["id"], admin).json()["hidden_at"] is not None
    assert _superseded(db, src["id"])[0].updated_at == written_at


def test_a_graphic_flag_alone_reaches_every_version_without_a_new_one(db, make_user, conflict):
    alice = make_user("veralice")
    src = _create_source(alice, title="Clip", links=[{"url": "https://t.me/versions/8"}])
    published = _publish(alice, conflict, [_attach(src)])
    assert _patch(src["id"], alice, title="Clip, corrected").status_code == 200

    flagged = _patch(src["id"], alice, is_graphic=True)
    assert flagged.status_code == 200, flagged.text
    assert (flagged.json()["is_graphic"], flagged.json()["version_no"]) == (True, 2)
    [pinned] = _event(published["id"])["sources"]
    assert (pinned["is_graphic"], pinned["version_no"]) == (True, 1)
    assert len(_superseded(db, src["id"])) == 1


def test_an_osa_import_files_the_content_as_it_stood_and_pins_the_other_event(
    db, make_user, conflict
):
    alice = make_user("veralice")
    src = _create_source(alice, title="Imported clip", links=[{"url": "https://t.me/versions/9"}])
    imported = _publish(alice, conflict, [_attach(src)], title="Imported event")
    other = _publish(alice, conflict, [_attach(src)], title="Other event")
    other_before = _event(other["id"])
    updated_at = _updated_at(db, other["id"])

    headers = login_as(client, alice)
    doc = client.get(f"/api/v1/events/{imported['id']}/osa", headers=headers).json()
    [source_doc] = doc["sources"]
    assert source_doc["id"] == src["id"]
    source_doc["title"] = "Imported clip, rewritten"
    doc["events"][0]["updated_at"] = "2099-01-01T00:00:00Z"
    doc["created_at"] = DEFAULT_TS
    result = client.post("/api/v1/osa/import", json=doc, headers=headers)
    assert result.status_code == 200, result.text
    assert result.json()["events"]["updated"] == 1
    client.cookies.clear()

    after = _event(imported["id"])
    assert after["version_no"] == 2
    [moved] = after["sources"]
    assert (moved["id"], moved["title"]) == (src["id"], "Imported clip, rewritten")
    assert moved["version_no"] == 2
    [filed] = _filed(db, imported["id"])
    assert [s["title"] for s in filed.snapshot["sources"]] == ["Imported clip"]

    other_after = _event(other["id"])
    assert other_after["version_no"] == 1
    assert _updated_at(db, other["id"]) == updated_at
    assert _shown(other_after["sources"]) == _shown(other_before["sources"])
    assert other_after["sources"][0]["head_id"] == src["id"]
    assert _filed(db, other["id"]) == []


def test_an_osa_import_never_writes_another_analysts_source(db, make_user, conflict):
    alice = make_user("veralice")
    bob = make_user("verbob")
    src = _create_source(alice, title="Alice clip", links=[{"url": "https://t.me/versions/18"}])
    cited = _publish(bob, conflict, [_attach(src)], title="Bob's event")

    headers = login_as(client, bob)
    doc = client.get(f"/api/v1/events/{cited['id']}/osa", headers=headers).json()
    [source_doc] = doc["sources"]
    assert source_doc["id"] == src["id"]
    source_doc["title"] = "Bob's reading"
    doc["events"][0]["updated_at"] = "2099-01-01T00:00:00Z"
    doc["created_at"] = DEFAULT_TS
    result = client.post("/api/v1/osa/import", json=doc, headers=headers)
    assert result.status_code == 200, result.text
    client.cookies.clear()

    fresh = _source(src["id"]).json()
    assert (fresh["title"], fresh["version_no"]) == ("Alice clip", 1)
    [imported] = _event(cited["id"])["sources"]
    assert imported["id"] != src["id"]
    assert (imported["title"], imported["owner"]["username"]) == ("Bob's reading", bob.username)


def _versioned(alice, conflict, url: str) -> tuple[dict, dict]:
    """A source at version 3 and a published event pinned to its version 2."""
    src = _create_source(alice, title="Clip v1", links=[{"url": url}])
    assert _patch(src["id"], alice, title="Clip v2").status_code == 200
    pinned = _publish(alice, conflict, [_attach(src)], title="Pinned event")
    assert _patch(src["id"], alice, title="Clip v3").status_code == 200
    return src, pinned


def _osa(path: str, user) -> dict:
    resp = client.get(f"/api/v1{path}", headers=login_as(client, user))
    client.cookies.clear()
    assert resp.status_code == 200, resp.text
    doc = resp.json()
    osa.validate(doc)
    return doc


def test_an_event_exports_the_version_it_cites_under_the_lineage_id(db, make_user, conflict):
    alice = make_user("veralice")
    src, pinned = _versioned(alice, conflict, "https://t.me/versions/30")

    doc = _osa(f"/events/{pinned['id']}/osa", alice)
    [entry] = doc["sources"]
    assert (entry["id"], entry["title"], entry[VERSION_NO_FIELD]) == (src["id"], "Clip v2", 2)
    [citation] = doc["events"][0]["sources"]
    assert (citation["id"], citation[VERSION_NO_FIELD]) == (src["id"], 2)
    assert doc["extensions"] == [EXTENSION_SCHEMA_URL]


def test_one_entry_per_source_holds_the_latest_version_the_events_cite(db, make_user, conflict):
    alice = make_user("veralice")
    src, pinned = _versioned(alice, conflict, "https://t.me/versions/31")
    current = _publish(alice, conflict, [_attach(src)], title="Current event")

    doc = _osa(f"/events/osa?ids={pinned['id']}&ids={current['id']}", alice)
    [entry] = doc["sources"]
    assert (entry["id"], entry["title"], entry[VERSION_NO_FIELD]) == (src["id"], "Clip v3", 3)
    cited = {event["title"]: event["sources"] for event in doc["events"]}
    assert cited["Pinned event"] == [{"id": src["id"], "role": "direct", VERSION_NO_FIELD: 2}]
    assert cited["Current event"] == [{"id": src["id"], "role": "direct", VERSION_NO_FIELD: 3}]


def test_a_case_exports_the_head_unless_an_event_of_the_document_cites_the_source(
    db, make_user, conflict
):
    alice = make_user("veralice")
    src, pinned = _versioned(alice, conflict, "https://t.me/versions/32")
    case = client.post(
        "/api/v1/cases",
        json={
            "title": "Case",
            "description": case_description()["description"],
            "source_ids": [src["id"]],
        },
        headers=login_as(client, alice),
    )
    assert case.status_code == 201, case.text
    case_id = case.json()["id"]
    client.cookies.clear()

    [entry] = _osa(f"/cases/{case_id}/osa", alice)["sources"]
    assert (entry["id"], entry["title"], entry[VERSION_NO_FIELD]) == (src["id"], "Clip v3", 3)

    shelved = client.put(
        f"/api/v1/cases/{case_id}/events/{pinned['id']}", headers=login_as(client, alice)
    )
    client.cookies.clear()
    assert shelved.status_code == 204, shelved.text
    doc = _osa(f"/cases/{case_id}/osa", alice)
    [entry] = doc["sources"]
    assert (entry["id"], entry["title"], entry[VERSION_NO_FIELD]) == (src["id"], "Clip v2", 2)
    assert doc["cases"][0]["sources"] == [{"id": src["id"]}]


def _source_count(db) -> int:
    db.expire_all()
    return db.query(Source).count()


def _import(doc: dict, user, *, newer: bool = True):
    """Import ``doc`` as ``user``, each event made newer than the stored one when ``newer``."""
    if newer:
        for event in doc["events"]:
            event["updated_at"] = "2099-01-01T00:00:00Z"
    resp = client.post("/api/v1/osa/import", json=doc, headers=login_as(client, user))
    client.cookies.clear()
    assert resp.status_code == 200, resp.text
    return resp.json()


def _head(db, source_id: str) -> Source:
    db.expire_all()
    return db.get(Source, uuid.UUID(source_id))


def test_an_owners_export_imported_back_changes_nothing(db, make_user, conflict):
    alice = make_user("veralice")
    src, pinned = _versioned(alice, conflict, "https://t.me/versions/33")
    current = _publish(alice, conflict, [_attach(src)], title="Current event")
    events_doc = _osa(f"/events/osa?ids={pinned['id']}&ids={current['id']}", alice)
    source_doc = _osa(f"/sources/{src['id']}/osa", alice)
    count = _source_count(db)

    result = _import(events_doc, alice, newer=False)
    assert (result["events"]["skipped"], result["sources"]["reused"]) == (2, 1)
    result = _import(source_doc, alice, newer=False)
    assert result["sources"] == {"created": 0, "reused": 1}

    assert _source_count(db) == count
    assert _head(db, src["id"]).version_no == 3
    assert [row.version_no for row in _superseded(db, src["id"])] == [1, 2]
    assert _filed(db, pinned["id"]) == [] and _filed(db, current["id"]) == []
    assert _event(pinned["id"])["sources"][0]["version_no"] == 2


def test_an_import_that_changes_a_public_source_moves_only_the_documents_events(
    db, make_user, conflict
):
    alice = make_user("veralice")
    src = _create_source(alice, title="Clip", links=[{"url": "https://t.me/versions/34"}])
    first = _publish(alice, conflict, [_attach(src)], title="First event")
    second = _publish(alice, conflict, [_attach(src)], title="Second event")
    third = _publish(alice, conflict, [_attach(src)], title="Third event")
    doc = _osa(f"/events/osa?ids={first['id']}&ids={second['id']}", alice)
    doc["sources"][0]["title"] = "Clip, corrected"
    doc["sources"][0][VERSION_NO_FIELD] = 7
    count = _source_count(db)

    assert _import(doc, alice)["events"]["updated"] == 2

    head = _head(db, src["id"])
    assert (head.title, head.version_no) == ("Clip, corrected", 2)
    assert VERSION_NO_FIELD not in (head.osa_extensions or {})
    [kept] = _superseded(db, src["id"])
    assert (kept.title, kept.version_no) == ("Clip", 1)
    assert _source_count(db) == count + 1
    for moved in (first, second):
        after = _event(moved["id"])
        assert after["version_no"] == 2
        assert (after["sources"][0]["id"], after["sources"][0]["version_no"]) == (src["id"], 2)
    assert _event(third["id"])["version_no"] == 1
    assert _event(third["id"])["sources"][0]["id"] == str(kept.id)
    assert _filed(db, third["id"]) == []


def test_an_owners_import_reuses_their_source_that_another_analyst_cites(db, make_user, conflict):
    alice = make_user("veralice")
    bob = make_user("verbob")
    src = _create_source(alice, title="Alice clip", links=[{"url": "https://t.me/versions/35"}])
    bobs = _publish(bob, conflict, [_attach(src)], title="Bob's event")
    alices = _publish(alice, conflict, [_attach(src)], title="Alice's event")
    case = client.post(
        "/api/v1/cases",
        json={
            "title": "Bob's case",
            "description": case_description()["description"],
            "source_ids": [src["id"]],
        },
        headers=login_as(client, bob),
    )
    client.cookies.clear()
    assert case.status_code == 201, case.text
    doc = _osa(f"/events/{alices['id']}/osa", alice)
    doc["sources"][0]["title"] = "Alice clip, corrected"
    count = _source_count(db)

    result = _import(doc, alice)
    assert result["sources"] == {"created": 0, "reused": 1}

    assert _head(db, src["id"]).title == "Alice clip, corrected"
    assert _source_count(db) == count + 1
    [pinned] = _event(bobs["id"])["sources"]
    assert (pinned["head_id"], pinned["title"]) == (src["id"], "Alice clip")
    [moved] = _event(alices["id"])["sources"]
    assert (moved["id"], moved["title"]) == (src["id"], "Alice clip, corrected")


def test_a_document_that_names_a_superseded_version_by_its_row_id_updates_the_head(
    db, make_user, conflict
):
    alice = make_user("veralice")
    src, pinned = _versioned(alice, conflict, "https://t.me/versions/36")
    doc = _osa(f"/events/{pinned['id']}/osa", alice)
    version = _superseded(db, src["id"])[1]
    [entry] = doc["sources"]
    del doc["extensions"], entry[VERSION_NO_FIELD]
    entry["id"] = str(version.id)
    doc["events"][0]["sources"] = [{"id": str(version.id), "role": "direct"}]
    count = _source_count(db)

    result = _import(doc, alice)
    assert result["sources"] == {"created": 0, "reused": 1}

    head = _head(db, src["id"])
    assert (head.title, head.version_no, head.osa_id) == ("Clip v2", 4, None)
    assert _event(pinned["id"])["sources"][0]["id"] == src["id"]
    assert [row.version_no for row in _superseded(db, src["id"])] == [1, 2, 3]
    assert _source_count(db) == count + 1


def test_a_package_file_the_source_stores_is_not_stored_again(db, make_user, conflict):
    alice = make_user("veralice")
    src = _create_source(alice, title="Clip", links=[{"url": "https://t.me/versions/37"}])
    event = _publish(alice, conflict, [_attach(src)])
    resp = client.get(
        f"/api/v1/events/{event['id']}/osa?format=zip", headers=login_as(client, alice)
    )
    client.cookies.clear()
    assert resp.status_code == 200, resp.text
    doc = osa.read_package(io.BytesIO(resp.content))
    media = doc["sources"][0]["media"]
    with zipfile.ZipFile(io.BytesIO(resp.content)) as archive:
        [name] = [n for n in archive.namelist() if n.startswith(f"files/{media['sha256']}")]
        package = build_osa_zip(
            {**doc, "events": [{**doc["events"][0], "updated_at": "2099-01-01T00:00:00Z"}]},
            {media["sha256"]: (archive.read(name), media["mime"])},
        )
    keys = stored_keys()

    imported = client.post(
        "/api/v1/osa/import",
        files={"file": ("event.osa.zip", package, "application/zip")},
        headers=login_as(client, alice),
    )
    client.cookies.clear()
    assert imported.status_code == 200, imported.text
    assert imported.json()["warnings"] == []

    assert {key for key in stored_keys() - keys if not key.startswith("proof/")} == set()
    head = _head(db, src["id"])
    assert (head.media.storage_url, head.version_no) == (src["media"]["storage_url"], 1)


def test_an_event_cites_another_analysts_source_and_pins_its_published_version(
    db, make_user, conflict
):
    alice = make_user("veralice")
    bob = make_user("verbob")
    src = _create_source(alice, title="Alice clip", links=[{"url": "https://t.me/versions/12"}])
    count = _source_count(db)

    published = _publish(bob, conflict, [_attach(src)], title="Bob's event")
    case = client.post(
        "/api/v1/cases",
        json={
            "title": "Bob's case",
            "description": case_description()["description"],
            "source_ids": [src["id"]],
        },
        headers=login_as(client, bob),
    )
    assert case.status_code == 201, case.text
    client.cookies.clear()
    [cited] = published["sources"]
    assert (cited["id"], cited["owner"]["username"]) == (src["id"], alice.username)
    assert _source_count(db) == count
    assert db.query(Source).filter(Source.duplicated_from_source_id.is_not(None)).count() == 0

    assert _patch(src["id"], alice, title="Alice clip, corrected").status_code == 200
    [pinned] = _event(published["id"])["sources"]
    assert (pinned["head_id"], pinned["title"]) == (src["id"], "Alice clip")
    assert _event(published["id"])["version_no"] == 1
    [followed] = client.get(f"/api/v1/cases/{case.json()['id']}").json()["sources"]
    assert (followed["id"], followed["title"]) == (src["id"], "Alice clip, corrected")


def test_no_event_form_changes_another_analysts_source(db, make_user, conflict):
    alice = make_user("veralice")
    bob = make_user("verbob")
    src = _create_source(alice, title="Alice clip", links=[{"url": "https://t.me/versions/13"}])
    attached = {**_stored_form({**src, "role": "direct"}), "id": None, "source_id": src["id"]}

    for change in ({"title": "Bob's reading"}, {"links": []}, {"is_graphic": True}):
        refused = client.post(
            "/api/v1/events",
            json={
                "title": "Bob's event",
                "lat": 48.5,
                "lng": 37.8,
                "occurred_date": "2026-06-01",
                "conflict_ids": [str(conflict.id)],
                "sources": [{**attached, **change}],
                "proof": staged_proof(bob),
            },
            headers=login_as(client, bob),
        )
        assert (refused.status_code, error_code(refused)) == (403, "not_authorized")
    client.cookies.clear()

    published = _publish(bob, conflict, [attached])
    [stored] = published["sources"]
    refused = _save(published, bob, conflict, [_stored_form(stored, title="Bob's reading")])
    assert (refused.status_code, error_code(refused)) == (403, "not_authorized")
    replaced = _save(
        published, bob, conflict, [_stored_form(stored, media_id=None, upload_id=stage_file(bob))]
    )
    assert (replaced.status_code, error_code(replaced)) == (403, "not_authorized")

    # The role and the place of the citation are the event's own.
    kept = _save(published, bob, conflict, [_stored_form(stored, role="indirect")])
    assert kept.status_code == 200, kept.text
    assert [(s["id"], s["role"]) for s in kept.json()["sources"]] == [(src["id"], "indirect")]
    fresh = _source(src["id"]).json()
    assert (fresh["title"], fresh["is_graphic"], fresh["version_no"]) == ("Alice clip", False, 1)


def test_duplicate_creates_an_owned_source_from_the_version_read(db, make_user, conflict):
    alice = make_user("veralice")
    bob = make_user("verbob")
    src = _create_source(alice, title="Alice clip", links=[{"url": "https://t.me/versions/16"}])
    published = _publish(alice, conflict, [_attach(src)])
    assert _patch(src["id"], alice, title="Alice clip, corrected").status_code == 200
    [pinned] = _event(published["id"])["sources"]
    count = _source_count(db)

    resp = client.post(f"/api/v1/sources/{pinned['id']}/duplicate", headers=login_as(client, bob))
    client.cookies.clear()
    assert resp.status_code == 201, resp.text
    duplicate = resp.json()
    assert duplicate["id"] not in (src["id"], pinned["id"])
    assert (duplicate["title"], duplicate["owner"]["username"]) == ("Alice clip", bob.username)
    assert (duplicate["version_no"], duplicate["head_id"], duplicate["can_edit"]) == (1, None, True)
    assert duplicate["duplicated_from_source_id"] == src["id"]
    assert duplicate["is_draft"] is False
    assert duplicate["media"]["storage_url"] == src["media"]["storage_url"]
    assert duplicate["media"]["id"] != src["media"]["id"]
    assert _source_count(db) == count + 1
    assert db.query(Media).filter(Media.storage_url == src["media"]["storage_url"]).count() == 3

    head = client.post(f"/api/v1/sources/{src['id']}/duplicate", headers=login_as(client, bob))
    client.cookies.clear()
    assert head.json()["title"] == "Alice clip, corrected"


def test_a_duplicate_waits_for_a_delete_of_its_original_and_then_finds_it_gone(db, make_user):
    alice = make_user("veralice")
    bob = make_user("verbob")
    src = _create_source(alice, title="Alice clip", links=[{"url": "https://t.me/versions/46"}])
    headers = login_as(client, bob)

    with ThreadPoolExecutor(max_workers=1) as pool, engine.connect() as holder:
        with holder.begin():
            holder.execute(text("DELETE FROM sources WHERE id = :id"), {"id": src["id"]})
            pending = pool.submit(
                client.post, f"/api/v1/sources/{src['id']}/duplicate", headers=headers
            )
            time.sleep(0.5)
            assert not pending.done()
        resp = pending.result()
    client.cookies.clear()
    assert (resp.status_code, error_code(resp)) == (404, "source_not_found")
    assert db.query(Media).filter(Media.storage_url == src["media"]["storage_url"]).count() == 0


def test_duplicate_refuses_the_owner_a_reader_who_cannot_see_it_and_a_visitor(db, make_user):
    alice = make_user("veralice")
    bob = make_user("verbob")
    src = _create_source(alice, title="Alice clip", links=[{"url": "https://t.me/versions/17"}])

    own = client.post(f"/api/v1/sources/{src['id']}/duplicate", headers=login_as(client, alice))
    assert (own.status_code, error_code(own)) == (409, "source_already_owned")
    client.cookies.clear()
    visitor = client.post(f"/api/v1/sources/{src['id']}/duplicate")
    assert visitor.status_code == 401

    db.get(Source, uuid.UUID(src["id"])).hidden_at = datetime.now(UTC)
    db.commit()
    hidden = client.post(f"/api/v1/sources/{src['id']}/duplicate", headers=login_as(client, bob))
    client.cookies.clear()
    assert (hidden.status_code, error_code(hidden)) == (404, "source_not_found")


def _cited_version(db, author, *, head_version_no: int = 2) -> tuple[Event, Source, Source]:
    """A published event citing the superseded version of a head that nothing else cites."""
    event = make_event(db, author=author, source_url=None)
    head = Source(
        owner_id=author.id,
        version_no=head_version_no,
        links=[SourceLink(url="https://example.com/head")],
        media=Media(storage_url="http://localhost:8000/local-storage/uploads/head.jpg", **_FILE),
    )
    db.add(head)
    db.flush()
    version = Source(
        owner_id=author.id,
        head_id=head.id,
        links=[SourceLink(url="https://example.com/version")],
        media=Media(storage_url="http://localhost:8000/local-storage/uploads/old.jpg", **_FILE),
    )
    db.add(version)
    db.flush()
    db.add(EventSource(event_id=event.id, source_id=version.id, role="direct", position=0))
    db.commit()
    return event, head, version


_FILE: dict[str, Any] = {"kind": "image", "sha256": "0" * 64}


def test_a_head_that_loses_its_last_citation_goes_with_every_version(db, author):
    event, head, version = _cited_version(db, author)
    head_id, version_id = head.id, version.id

    # While the event cites the version, neither row is an orphan.
    assert delete_orphan_sources(db, [version_id, head_id], owner_id=author.id) == []
    db.commit()
    assert db.get(Source, version_id) is not None

    db.query(EventSource).filter(EventSource.event_id == event.id).delete()
    freed = delete_orphan_sources(db, [version_id], owner_id=author.id)
    db.commit()
    db.expire_all()
    assert db.get(Source, version_id) is None
    assert db.get(Source, head_id) is None
    assert [obj.storage_url for obj in freed] == [
        "http://localhost:8000/local-storage/uploads/head.jpg"
    ]


def test_the_draft_only_orphan_clean_up_keeps_v1_heads_and_their_versions(db, author):
    event, head, version = _cited_version(db, author)
    head_id, version_id = head.id, version.id

    db.query(EventSource).filter(EventSource.event_id == event.id).delete()
    assert (
        delete_orphan_sources(db, [version_id, head_id], owner_id=author.id, draft_only=True) == []
    )
    db.commit()
    db.expire_all()
    assert db.get(Source, version_id) is not None
    assert db.get(Source, head_id) is not None


def _approve(event: dict, reviewer) -> dict:
    resp = client.post(
        f"/api/v1/events/{event['id']}/approvals",
        json={"version_no": event["version_no"]},
        headers=login_as(client, reviewer),
    )
    assert resp.status_code == 201, resp.text
    client.cookies.clear()
    return resp.json()


def test_a_source_publish_versions_the_picked_events_and_pins_the_others(db, make_user, conflict):
    alice = make_user("veralice")
    bob = make_user("verbob")
    src = _create_source(alice, title="Clip", links=[{"url": "https://t.me/versions/publish"}])
    context = _create_source(alice, title="Context", links=[{"url": "https://t.me/versions/ctx"}])
    picked = _publish(
        alice,
        conflict,
        [_attach(context, role="context"), _attach(src, role="indirect")],
        title="Picked event",
    )
    staying = _publish(alice, conflict, [_attach(src)], title="Staying event")
    approval = _approve(picked, bob)

    detail = _source(src["id"], alice).json()
    assert detail["next_version_no"] == 2
    assert {
        e["id"]: (e["approval_count"], e["cited_version_no"]) for e in detail["citing_events"]
    } == {
        picked["id"]: (1, 1),
        staying["id"]: (0, 1),
    }
    assert {e["title"] for e in detail["citing_events"]} == {"Picked event", "Staying event"}

    points_cache.set("points:stale", b"[]")
    patched = _patch(
        src["id"],
        alice,
        title="Clip, corrected",
        publish_event_ids=[picked["id"]],
        version_note="Corrected the title of the clip",
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["version_no"] == 2
    assert [(v["version_no"], v["note"]) for v in patched.json()["versions"]] == [
        (2, "Corrected the title of the clip"),
        (1, None),
    ]
    assert points_cache.get("points:stale") is None

    published_event = _event(picked["id"])
    assert published_event["version_no"] == 2
    assert [(s["id"], s["role"], s["title"]) for s in published_event["sources"]] == [
        (context["id"], "context", "Context"),
        (src["id"], "indirect", "Clip, corrected"),
    ]
    [filed] = _filed(db, picked["id"])
    assert (filed.version_no, filed.note) == (1, "Corrected the title of the clip")
    assert [s["title"] for s in filed.snapshot["sources"]] == ["Context", "Clip"]
    approvals = client.get(f"/api/v1/events/{picked['id']}/approvals?all_versions=true").json()[
        "items"
    ]
    assert [(a["id"], a["version_no"], a["current"]) for a in approvals] == [
        (approval["id"], 1, False)
    ]
    asked = (
        db.query(Notification)
        .filter(Notification.user_id == bob.id, Notification.kind == "re_approve_requested")
        .all()
    )
    assert [n.event_id for n in asked] == [uuid.UUID(picked["id"])]

    [pinned] = _event(staying["id"])["sources"]
    assert (pinned["head_id"], pinned["version_no"], pinned["title"]) == (src["id"], 1, "Clip")
    assert pinned["current_version_no"] == 2
    assert _filed(db, staying["id"]) == []

    # A save that changes nothing still publishes an event off its earlier version, which stays.
    caught_up = _patch(
        src["id"], alice, publish_event_ids=[staying["id"]], version_note="Cite the corrected clip"
    )
    assert caught_up.status_code == 200, caught_up.text
    assert caught_up.json()["version_no"] == 2
    assert _event(staying["id"])["sources"][0]["id"] == src["id"]
    assert [row.version_no for row in _superseded(db, src["id"])] == [1]
    assert [(v["version_no"], v["event_citation_count"]) for v in caught_up.json()["versions"]] == [
        (2, 2),
        (1, 0),
    ]


def test_a_publish_the_rules_refuse_writes_nothing(db, make_user, conflict):
    alice = make_user("veralice")
    bob = make_user("verbob")
    src = _create_source(alice, title="Clip", links=[{"url": "https://t.me/versions/refuse"}])
    other = _create_source(alice, title="Other", links=[{"url": "https://t.me/versions/other"}])
    published = _publish(alice, conflict, [_attach(src)])
    unrelated = _publish(alice, conflict, [_attach(other)], title="Unrelated event")
    bobs_source = _create_source(bob, title="Bob", links=[{"url": "https://t.me/versions/bob"}])
    bobs = _publish(bob, conflict, [_attach(bobs_source)])
    detection = make_event(db, author=alice, status=STATUS_DRAFT, source_url=None)
    db.add(
        EventSource(
            event_id=detection.id, source_id=uuid.UUID(src["id"]), role="direct", position=0
        )
    )
    db.commit()

    def publish(event_id: str, **body: Any):
        return _patch(
            src["id"],
            alice,
            title="Clip, corrected",
            publish_event_ids=[published["id"], event_id],
            **body,
        )

    cases = [
        (publish(published["id"]), 400, "version_note_required"),
        (publish(bobs["id"], version_note="n"), 403, "not_authorized"),
        (publish(str(detection.id), version_note="n"), 409, "invalid_state"),
        (publish(unrelated["id"], version_note="n"), 409, "source_version_not_cited"),
        (publish(str(uuid.uuid4()), version_note="n"), 404, "event_not_found"),
    ]
    for resp, status, code in cases:
        assert (resp.status_code, error_code(resp)) == (status, code)
    assert _source(src["id"]).json()["title"] == "Clip"
    assert _event(published["id"])["version_no"] == 1
    assert _superseded(db, src["id"]) == []


def test_the_versions_of_a_source_count_the_events_a_reader_sees(db, make_user, conflict):
    alice = make_user("veralice")
    bob = make_user("verbob")
    src = _create_source(alice, title="Clip", links=[{"url": "https://t.me/versions/list"}])
    shown = _publish(alice, conflict, [_attach(src)], title="Shown event")
    hidden = _publish(alice, conflict, [_attach(src)], title="Hidden event")
    assert _patch(src["id"], alice, title="Clip, corrected").status_code == 200
    db.query(Event).filter(Event.id == uuid.UUID(hidden["id"])).update(
        {Event.hidden_at: text("now()")}, synchronize_session=False
    )
    db.commit()
    [pinned] = _event(shown["id"])["sources"]

    read = _source(src["id"], bob).json()
    assert [(v["id"], v["version_no"], v["event_citation_count"]) for v in read["versions"]] == [
        (src["id"], 2, 0),
        (pinned["id"], 1, 1),
    ]
    assert (read["next_version_no"], read["citing_events"]) == (3, [])
    assert [e["id"] for e in _source(src["id"], alice).json()["citing_events"]] == [shown["id"]]
    earlier = _source(pinned["id"], alice).json()
    assert [v["version_no"] for v in earlier["versions"]] == [2, 1]
    assert earlier["citing_events"] == []


def test_the_event_form_swaps_an_earlier_version_for_the_current_one(db, make_user, conflict):
    alice = make_user("veralice")
    src = _create_source(alice, title="Clip", links=[{"url": "https://t.me/versions/swap"}])
    context = _create_source(alice, title="Context", links=[{"url": "https://t.me/versions/c2"}])
    published = _publish(
        alice, conflict, [_attach(context, role="context"), _attach(src, role="indirect")]
    )
    assert _patch(src["id"], alice, title="Clip, corrected").status_code == 200
    event = _event(published["id"], alice)
    kept, pinned = event["sources"]
    assert pinned["head_id"] == src["id"]

    swapped = _save(
        event,
        alice,
        conflict,
        [_stored_form(kept), {"source_id": src["id"], "role": "indirect"}],
        note="Cite the corrected clip",
    )
    assert swapped.status_code == 200, swapped.text
    body = swapped.json()
    assert body["version_no"] == 2
    assert [(s["id"], s["role"], s["title"]) for s in body["sources"]] == [
        (context["id"], "context", "Context"),
        (src["id"], "indirect", "Clip, corrected"),
    ]
    assert _filed(db, published["id"])[0].note == "Cite the corrected clip"
    assert [row.version_no for row in _superseded(db, src["id"])] == [1]


def _delete(source_id: str, user):
    resp = client.delete(f"/api/v1/sources/{source_id}", headers=login_as(client, user))
    client.cookies.clear()
    return resp


def _owned_by(db, source_id: str) -> Source:
    db.expire_all()
    row = db.get(Source, uuid.UUID(source_id))
    assert row is not None
    return row


def test_deleting_a_source_hands_each_citing_analyst_their_own_duplicate(db, make_user, conflict):
    alice = make_user("veralice")
    bob = make_user("verbob")
    carol = make_user("vercarol")
    src = _create_source(alice, title="Alice clip", links=[{"url": "https://t.me/versions/30"}])
    pinned = _publish(bob, conflict, [_attach(src, "indirect")], title="Pinned")
    assert _patch(src["id"], alice, title="Alice clip, corrected").status_code == 200
    current = _publish(bob, conflict, [_attach(src)], title="Current")
    case = client.post(
        "/api/v1/cases",
        json={
            "title": "Case",
            "description": case_description()["description"],
            "source_ids": [src["id"]],
        },
        headers=login_as(client, carol),
    )
    client.cookies.clear()
    assert case.status_code == 201, case.text
    before = {event["id"]: _event(event["id"])["sources"][0] for event in (pinned, current)}
    assert _source(src["id"], alice).json()["can_delete"] is True

    assert _delete(src["id"], alice).status_code == 204

    assert _source(src["id"]).status_code == 404
    assert _superseded(db, src["id"]) == []
    for event in (pinned, current):
        after = _event(event["id"])
        [cited] = after["sources"]
        assert cited["owner"]["username"] == bob.username
        assert (cited["version_no"], cited["head_id"]) == (1, None)
        shown = {**before[event["id"]], "owner": cited["owner"], "version_no": 1}
        assert _shown([cited]) == _shown([shown])
        assert after["version_no"] == 1
        assert _filed(db, event["id"]) == []
        duplicate = _owned_by(db, cited["id"])
        assert (duplicate.duplicated_from_source_id, duplicate.version_no) == (None, 1)
    assert _event(pinned["id"])["sources"][0]["title"] == "Alice clip"
    assert _event(current["id"])["sources"][0]["title"] == "Alice clip, corrected"
    [shelved] = client.get(f"/api/v1/cases/{case.json()['id']}").json()["sources"]
    assert shelved["owner"]["username"] == carol.username
    assert shelved["title"] == "Alice clip, corrected"
    assert stored_path(storage_key(src["media"]["storage_url"])).exists()
    mine = client.get("/api/v1/sources?scope=mine", headers=login_as(client, bob)).json()
    client.cookies.clear()
    assert len(mine["items"]) == 2


def test_the_owners_own_citing_event_still_blocks_a_delete(db, make_user, conflict):
    alice = make_user("veralice")
    bob = make_user("verbob")
    src = _create_source(alice, title="Alice clip", links=[{"url": "https://t.me/versions/31"}])
    _publish(bob, conflict, [_attach(src)])
    _publish(alice, conflict, [_attach(src)])

    assert _source(src["id"], alice).json()["can_delete"] is False
    refused = _delete(src["id"], alice)
    assert (refused.status_code, error_code(refused)) == (409, "source_in_use")
    assert _owned_by(db, src["id"]).owner_id == alice.id
    assert db.query(Source).filter(Source.owner_id == bob.id).count() == 0


def test_any_reader_reads_a_source_that_only_another_analysts_draft_cites(db, make_user):
    alice = make_user("veralice")
    bob = make_user("verbob")
    source = Source(
        owner_id=alice.id,
        version_no=0,
        title="Alice lead",
        links=[SourceLink(url="https://a.b/1")],
    )
    make_event(
        db, author=bob, status=STATUS_DRAFT, sources=[EventSource(role="direct", source=source)]
    )
    source_id = str(source.id)

    assert _source(source_id).status_code == 200
    assert _source(source_id, alice).status_code == 200
    mine = client.get("/api/v1/sources?scope=mine", headers=login_as(client, alice)).json()
    client.cookies.clear()
    assert [item["id"] for item in mine["items"]] == [source_id]


def test_a_hard_deleted_account_leaves_each_citing_analyst_a_duplicate(
    db, make_user, admin_user, conflict
):
    alice = make_user("veralice")
    bob = make_user("verbob")
    carol = make_user("vercarol")
    src = _create_source(alice, title="Alice clip", links=[{"url": "https://t.me/versions/32"}])
    own = _publish(alice, conflict, [_attach(src)], title="Alice's own")
    cited = _publish(bob, conflict, [_attach(src)], title="Bob's")
    case = make_case(db, owner=carol)
    db.add(CaseSource(case_id=case.id, source_id=uuid.UUID(src["id"]), position=0))
    db.commit()
    case_id = case.id

    resp = client.delete(
        f"/api/v1/admin/users/{alice.id}?hard=true", headers=login_as(client, admin_user)
    )
    client.cookies.clear()
    assert resp.status_code == 200, resp.text

    db.expire_all()
    assert db.get(Source, uuid.UUID(src["id"])) is None
    assert db.get(Event, uuid.UUID(own["id"])) is None
    assert db.query(Source).filter(Source.owner_id.is_(None), Source.site_id.is_(None)).count() == 0
    [kept] = _event(cited["id"])["sources"]
    assert (kept["owner"]["username"], kept["title"]) == (bob.username, "Alice clip")
    [shelved] = db.query(CaseSource).filter(CaseSource.case_id == case_id).all()
    assert _owned_by(db, str(shelved.source_id)).owner_id == carol.id


def test_a_soft_deleted_account_leaves_each_citing_analyst_a_source_they_maintain(
    db, make_user, admin_user, conflict
):
    alice = make_user("veralice")
    bob = make_user("verbob")
    carol = make_user("vercarol")
    src = _create_source(alice, title="Alice clip", links=[{"url": "https://t.me/versions/35"}])
    shared = _publish(alice, conflict, [_attach(src)], title="Shared")
    db.add(
        EventGeolocator(
            event_id=uuid.UUID(shared["id"]),
            user_id=bob.id,
            state="active",
            joined_at=datetime.now(UTC),
        )
    )
    db.commit()
    cited = _publish(carol, conflict, [_attach(src)], title="Carol's")

    resp = client.delete(f"/api/v1/admin/users/{alice.id}", headers=login_as(client, admin_user))
    client.cookies.clear()
    assert resp.status_code == 200, resp.text

    original = _owned_by(db, src["id"])
    assert (original.owner_id, original.media is not None) == (alice.id, True)
    [carols] = _event(cited["id"])["sources"]
    assert (carols["owner"]["username"], carols["title"]) == (carol.username, "Alice clip")
    assert carols["media"]["storage_url"] == src["media"]["storage_url"]
    assert _filed(db, cited["id"]) == []
    assert stored_path(storage_key(src["media"]["storage_url"])).exists()

    event = _event(shared["id"], bob)
    [heirs] = event["sources"]
    assert heirs["owner"]["username"] == bob.username
    saved = _save(event, bob, conflict, [_stored_form(heirs, title="Alice clip, checked")])
    assert saved.status_code == 200, saved.text
    assert saved.json()["sources"][0]["title"] == "Alice clip, checked"
    assert _owned_by(db, src["id"]).title == "Alice clip"


def test_a_hard_deleted_event_strands_no_other_analysts_citation(
    db, make_user, admin_user, conflict
):
    alice = make_user("veralice")
    bob = make_user("verbob")
    bobs = _create_source(bob, title="Bob clip", links=[{"url": "https://t.me/versions/33"}])
    event = _publish(
        alice,
        conflict,
        [
            {
                "role": "direct",
                "title": "Alice clip",
                "links": [{"url": "https://t.me/versions/34"}],
                "upload_id": stage_file(alice),
            },
            _attach(bobs, "context"),
        ],
    )
    alices = event["sources"][0]["id"]
    case = make_case(db, owner=bob)
    db.add(CaseSource(case_id=case.id, source_id=uuid.UUID(alices), position=3))
    db.commit()
    case_id = case.id

    resp = client.delete(
        f"/api/v1/admin/events/{event['id']}?hard=true", headers=login_as(client, admin_user)
    )
    client.cookies.clear()
    assert resp.status_code == 200, resp.text

    db.expire_all()
    assert db.get(Source, uuid.UUID(alices)) is None
    [shelved] = db.query(CaseSource).filter(CaseSource.case_id == case_id).all()
    duplicate = _owned_by(db, str(shelved.source_id))
    assert (duplicate.owner_id, duplicate.title, shelved.position) == (bob.id, "Alice clip", 3)
    assert duplicate.media is not None
    kept = _owned_by(db, bobs["id"])
    assert kept.owner_id == bob.id


@pytest.mark.parametrize("keep_sources", [False, True])
def test_a_hard_deleted_event_reports_what_became_of_each_source(
    db, make_user, admin_user, conflict, keep_sources
):
    alice = make_user("veralice")
    bob = make_user("verbob")
    unused, shared, cased, handed = (
        _create_source(
            alice,
            title=title,
            links=[{"url": f"https://t.me/versions/4{n}"}],
            upload_id=stage_file(alice, image_bytes((201, 13, 7 + 40 * n))[0]),
        )
        for n, title in enumerate(["Unused clip", "Shared clip", "Cased clip", "Handed clip"])
    )
    event = _publish(alice, conflict, [_attach(s) for s in (unused, shared, cased, handed)])
    _publish(alice, conflict, [_attach(shared)], title="Alice's other event")
    own_case, bobs_case = make_case(db, owner=alice), make_case(db, owner=bob)
    db.add(CaseSource(case_id=own_case.id, source_id=uuid.UUID(cased["id"]), position=0))
    db.add(CaseSource(case_id=bobs_case.id, source_id=uuid.UUID(handed["id"]), position=0))
    ids = [uuid.UUID(s["id"]) for s in (unused, shared, cased, handed)]
    db.commit()
    own_case_id, bobs_case_id = own_case.id, bobs_case.id
    unused_file = stored_path(storage_key(unused["media"]["storage_url"]))

    resp = client.delete(
        f"/api/v1/admin/events/{event['id']}?hard=true&keep_sources={str(keep_sources).lower()}",
        headers=login_as(client, admin_user),
    )
    client.cookies.clear()
    assert resp.status_code == 200, resp.text

    assert [(s["source_id"], s["title"], s["outcome"]) for s in resp.json()["sources"]] == [
        (unused["id"], "Unused clip", "kept_in_owner_sources" if keep_sources else "deleted"),
        (shared["id"], "Shared clip", "cited_by_event"),
        (cased["id"], "Cased clip", "cited_by_case"),
        (handed["id"], "Handed clip", "cited_by_case" if keep_sources else "deleted"),
    ]
    assert resp.json()["media_count"] == (1 if keep_sources else 2)
    assert unused_file.exists() is keep_sources
    db.expire_all()
    if keep_sources:
        for kept in (unused, handed):
            row = _owned_by(db, kept["id"])
            assert (row.owner_id, row.media is not None) == (alice.id, True)
        [shelved] = db.query(CaseSource).filter(CaseSource.case_id == bobs_case_id).all()
        assert shelved.source_id == ids[3]
    else:
        assert db.get(Source, ids[0]) is None
        assert db.get(Source, ids[3]) is None
        [shelved] = db.query(CaseSource).filter(CaseSource.case_id == bobs_case_id).all()
        duplicate = _owned_by(db, str(shelved.source_id))
        assert (duplicate.owner_id, duplicate.title) == (bob.id, "Handed clip")
    assert [c.source_id for c in db.query(CaseSource).filter_by(case_id=own_case_id)] == [ids[2]]


def test_a_soft_delete_ignores_keep_sources(db, make_user, admin_user, conflict):
    alice = make_user("veralice")
    src = _create_source(alice, title="Clip", links=[{"url": "https://t.me/versions/49"}])
    event = _publish(alice, conflict, [_attach(src)])

    resp = client.delete(
        f"/api/v1/admin/events/{event['id']}?keep_sources=true",
        headers=login_as(client, admin_user),
    )
    client.cookies.clear()
    assert resp.status_code == 200, resp.text
    assert (resp.json()["mode"], resp.json()["sources"]) == ("soft", [])
    assert _owned_by(db, src["id"]).version_no == 1


def test_a_deleted_case_keeps_another_analysts_source(db, make_user):
    alice = make_user("veralice")
    bob = make_user("verbob")
    src = _create_source(bob, title="Bob clip", links=[{"url": "https://t.me/versions/35"}])
    case = client.post(
        "/api/v1/cases",
        json={
            "title": "Case",
            "description": case_description()["description"],
            "source_ids": [src["id"]],
        },
        headers=login_as(client, alice),
    )
    assert case.status_code == 201, case.text

    deleted = client.delete(f"/api/v1/cases/{case.json()['id']}", headers=login_as(client, alice))
    client.cookies.clear()
    assert deleted.status_code == 204

    kept = _owned_by(db, src["id"])
    assert kept.owner_id == bob.id


def _version_notes(source_id: str, user) -> list[tuple[int, str | None]]:
    return [(v["version_no"], v["note"]) for v in _source(source_id, user).json()["versions"]]


def test_a_source_version_keeps_the_note_of_the_write_that_produced_it(db, make_user, conflict):
    alice = make_user("veralice")
    src = _create_source(alice, title="Clip", links=[{"url": "https://t.me/versions/45"}])
    _publish(alice, conflict, [_attach(src)], title="Alice's event")

    noted = _patch(src["id"], alice, title="Clip, corrected", version_note="Fixed the title")
    assert noted.status_code == 200, noted.text
    assert _version_notes(src["id"], alice) == [(2, "Fixed the title"), (1, None)]

    # A write that creates no version stores no note.
    assert _patch(src["id"], alice, is_graphic=True, version_note="Flagged").status_code == 200
    assert _patch(src["id"], alice, title="Clip, corrected", version_note="Same").status_code == 200
    assert _version_notes(src["id"], alice) == [(2, "Fixed the title"), (1, None)]

    # A blank note is none, and the version it supersedes keeps its own.
    assert _patch(src["id"], alice, title="Clip, recut", version_note="  ").status_code == 200
    assert _version_notes(src["id"], alice) == [(3, None), (2, "Fixed the title"), (1, None)]

    # A version an event form creates has no note.
    later = _publish(alice, conflict, [_attach(src)], title="Alice's later event")
    [stored] = later["sources"]
    saved = _save(later, alice, conflict, [_stored_form(stored, title="Clip, from the form")])
    assert saved.status_code == 200, saved.text
    assert _version_notes(src["id"], alice)[:2] == [(4, None), (3, None)]


def _version_notices(db, user) -> list[tuple[uuid.UUID | None, uuid.UUID | None]]:
    db.expire_all()
    return [
        (n.source_id, n.actor_id)
        for n in db.query(Notification)
        .filter(Notification.user_id == user.id, Notification.kind == "source_version_published")
        .order_by(Notification.created_at)
    ]


def test_a_new_version_tells_each_other_citing_analyst_once(db, make_user, conflict):
    alice = make_user("veralice")
    bob = make_user("verbob")
    carol = make_user("vercarol")
    dave = make_user("verdave")
    src = _create_source(alice, title="Clip", links=[{"url": "https://t.me/versions/40"}])
    _publish(alice, conflict, [_attach(src)], title="Alice's event")
    _publish(bob, conflict, [_attach(src)], title="Bob's first event")
    _publish(bob, conflict, [_attach(src)], title="Bob's second event")
    _publish(carol, conflict, [_attach(src)], title="Carol's event")
    daves_draft = make_event(db, author=dave, status=STATUS_DRAFT, source_url=None)
    db.add(
        EventSource(
            event_id=daves_draft.id, source_id=uuid.UUID(src["id"]), role="direct", position=0
        )
    )
    db.commit()

    assert _patch(src["id"], alice, is_graphic=True).status_code == 200
    assert _patch(src["id"], alice, title="Clip").status_code == 200
    assert [_version_notices(db, u) for u in (alice, bob, carol, dave)] == [[], [], [], []]

    assert _patch(src["id"], alice, title="Clip, corrected").status_code == 200
    head = (uuid.UUID(src["id"]), alice.id)
    assert _version_notices(db, bob) == [head]
    assert _version_notices(db, carol) == [head]
    assert _version_notices(db, alice) == []
    assert _version_notices(db, dave) == []

    assert _patch(src["id"], alice, title="Clip, corrected again").status_code == 200
    assert _version_notices(db, bob) == [head, head]

    feed = client.get("/api/v1/notifications", headers=login_as(client, bob)).json()
    client.cookies.clear()
    assert [(n["kind"], n["actor"]["username"], n["source"]) for n in feed] == [
        (
            "source_version_published",
            alice.username,
            {"id": src["id"], "title": "Clip, corrected again", "version_no": 3},
        ),
        (
            "source_version_published",
            alice.username,
            {"id": src["id"], "title": "Clip, corrected again", "version_no": 2},
        ),
    ]


def test_an_event_form_edit_tells_the_analysts_it_pins(db, make_user, conflict):
    alice = make_user("veralice")
    bob = make_user("verbob")
    src = _create_source(alice, title="Clip", links=[{"url": "https://t.me/versions/41"}])
    mine = _publish(alice, conflict, [_attach(src)], title="Alice's event")
    _publish(bob, conflict, [_attach(src)], title="Bob's event")

    [stored] = mine["sources"]
    saved = _save(mine, alice, conflict, [_stored_form(stored, title="Clip, corrected")])
    assert saved.status_code == 200, saved.text
    assert _version_notices(db, bob) == [(uuid.UUID(src["id"]), alice.id)]
    assert _version_notices(db, alice) == []


def test_a_deleted_citing_event_tells_nobody(db, make_user, conflict):
    alice = make_user("veralice")
    bob = make_user("verbob")
    src = _create_source(alice, title="Clip", links=[{"url": "https://t.me/versions/42"}])
    published = _publish(bob, conflict, [_attach(src)], title="Bob's event")
    db.query(Event).filter(Event.id == uuid.UUID(published["id"])).update(
        {"deleted_at": datetime.now(UTC)}
    )
    db.commit()

    assert _patch(src["id"], alice, title="Clip, corrected").status_code == 200
    assert _version_notices(db, bob) == []


def test_a_withheld_source_leaves_the_feed(db, make_user, conflict):
    alice = make_user("veralice")
    bob = make_user("verbob")
    src = _create_source(alice, title="Clip", links=[{"url": "https://t.me/versions/43"}])
    _publish(bob, conflict, [_attach(src)], title="Bob's event")
    assert _patch(src["id"], alice, title="Clip, corrected").status_code == 200
    assert len(_version_notices(db, bob)) == 1

    db.query(Source).filter(Source.id == uuid.UUID(src["id"])).update(
        {"hidden_at": datetime.now(UTC)}
    )
    db.commit()
    headers = login_as(client, bob)
    assert client.get("/api/v1/notifications", headers=headers).json() == []
    assert client.get("/api/v1/notifications/unread-count", headers=headers).json() == {"count": 0}
    client.cookies.clear()


def test_a_new_version_emails_only_an_analyst_who_turned_it_on(
    db, make_user, conflict, sent_emails
):
    alice = make_user("veralice")
    bob = make_user("verbob")
    carol = make_user("vercarol")
    db.add(
        UserPreferences(user_id=bob.id, notification_overrides={"source_version_published": True})
    )
    db.commit()
    src = _create_source(alice, title="Clip", links=[{"url": "https://t.me/versions/44"}])
    _publish(bob, conflict, [_attach(src)], title="Bob's event")
    _publish(carol, conflict, [_attach(src)], title="Carol's event")
    assert _patch(src["id"], alice, title="Clip2").status_code == 200

    assert notification_delivery.drain(db) == 1
    [message] = sent_emails
    assert message.to == bob.email
    assert message.subject == f"{alice.username} published version 2 of a source you cite"
    assert "published version 2 of the source “Clip2”" in message.text
    assert f"/sources/{src['id']}" in message.text


def _foreign_key_error(constraint: str) -> IntegrityError:
    orig = SimpleNamespace(diag=SimpleNamespace(constraint_name=constraint))
    return IntegrityError("INSERT INTO event_sources", {}, orig)


def test_a_citation_of_a_source_deleted_meanwhile_answers_source_not_found():
    for constraint in ("event_sources_source_id_fkey", "case_sources_source_id_fkey"):
        with pytest.raises(EventSourceNotFoundError), cited_sources_still_exist():
            raise _foreign_key_error(constraint)
    with pytest.raises(IntegrityError), cited_sources_still_exist():
        raise _foreign_key_error("event_sources_event_id_fkey")


def test_a_case_created_on_a_source_deleted_meanwhile_answers_source_not_found(
    make_user, monkeypatch
):
    alice = make_user("veralice")
    src = _create_source(alice, title="Clip", links=[{"url": "https://t.me/versions/45"}])
    monkeypatch.setattr(cases, "_checked_case_source_ids", lambda *_a, **_k: [uuid.uuid4()])
    resp = client.post(
        "/api/v1/cases",
        json={
            "title": "Case",
            "description": case_description()["description"],
            "source_ids": [src["id"]],
        },
        headers=login_as(client, alice),
    )
    client.cookies.clear()
    assert (resp.status_code, error_code(resp)) == (400, "source_not_found")


def test_a_source_deleted_while_its_detail_is_built_answers_not_found(db, make_user):
    alice = make_user("veralice")
    src = _create_source(alice, title="Clip", links=[{"url": "https://t.me/versions/47"}])
    read = _owned_by(db, src["id"])
    with engine.begin() as other:
        other.execute(text("DELETE FROM sources WHERE id = :id"), {"id": src["id"]})

    with pytest.raises(SourceNotFoundError):
        build_source_detail(db, read, viewer=alice)


def test_version_list_reports_changed_fields_against_the_previous_version(make_user, make_tag):
    alice = make_user("veralice")
    tag = make_tag("drone")
    src = _create_source(alice, title="Clip v1", links=[{"url": "https://t.me/versions/48"}])

    initial = _source(src["id"]).json()
    assert [(v["version_no"], v["changed_fields"]) for v in initial["versions"]] == [(1, None)]

    second = _patch(
        src["id"],
        alice,
        title="Clip v2",
        capture_device="drone",
        captured_at="2026-06-01T12:00:00Z",
        capture_position={"lat": 48.5, "lng": 37.8},
        tag_ids=[str(tag.id)],
    )
    assert second.status_code == 200, second.text
    assert [(v["version_no"], v["changed_fields"]) for v in second.json()["versions"]] == [
        (2, ["title", "capture_device", "captured_at", "capture_position", "tags"]),
        (1, None),
    ]

    third = _patch(
        src["id"],
        alice,
        links=[{"url": "https://t.me/versions/48"}, {"url": "https://t.me/versions/49"}],
        upload_id=stage_file(alice, filename="recut.jpg"),
    )
    assert third.status_code == 200, third.text
    head = _source(src["id"]).json()
    expected = [
        (3, ["file", "links"]),
        (2, ["title", "capture_device", "captured_at", "capture_position", "tags"]),
        (1, None),
    ]
    assert [(v["version_no"], v["changed_fields"]) for v in head["versions"]] == expected

    superseded_v1 = head["versions"][-1]["id"]
    earlier = _source(superseded_v1).json()
    assert [(v["version_no"], v["changed_fields"]) for v in earlier["versions"]] == expected

"""A withheld source: no read hands its content to a reader who may not read it, and a published
event that falls below the evidence floor with it is withheld through moderation."""

from __future__ import annotations

import json
import uuid

from app.models.audit_log import AuditLog
from app.models.event import Event, EventVersion
from app.models.source import Source
from app.services import moderation
from tests._fixtures import case_description, client
from tests.conftest import login_as
from tests.test_source_versions import (
    _attach,
    _create_source,
    _event,
    _publish,
    _save,
    _stored_form,
)


def _get(path: str, user=None):
    headers = login_as(client, user) if user is not None else {}
    resp = client.get(f"/api/v1{path}", headers=headers)
    client.cookies.clear()
    return resp


def _report_and_withhold(source_id: str, admin) -> None:
    report = client.post(
        "/api/v1/reports",
        json={"kind": "source", "target_id": source_id, "reason": "illegal_content"},
    )
    assert report.status_code == 201, report.text
    resolved = client.post(
        f"/api/v1/admin/reports/{report.json()['id']}/resolve",
        json={"resolution": "hidden"},
        headers=login_as(client, admin),
    )
    client.cookies.clear()
    assert resolved.status_code == 200, resolved.text


def _moderate_event(event_id: str, admin, *, hidden: bool) -> None:
    resp = client.patch(
        f"/api/v1/admin/events/{event_id}/moderation",
        json={"hidden": hidden},
        headers=login_as(client, admin),
    )
    client.cookies.clear()
    assert resp.status_code == 200, resp.text


def _restore(db, source_id: str, admin) -> None:
    source = db.get(Source, uuid.UUID(source_id))
    assert moderation.move_takedown(db, row=source, hidden=False, actor_id=admin.id)
    db.commit()


def _hidden(db, event_id: str) -> bool:
    db.expire_all()
    return db.get(Event, uuid.UUID(event_id)).hidden_at is not None


def _ids(sources: list[dict]) -> list[str]:
    return [source["id"] for source in sources]


def test_no_read_hands_a_withheld_source_to_a_reader(db, make_user, conflict):
    alice = make_user("wthalice")
    bob = make_user("wthbob")
    admin = make_user("wthadmin", is_admin=True)
    withheld = _create_source(alice, title="Alice clip", links=[{"url": "https://t.me/wth/1"}])
    kept = _create_source(bob, title="Bob clip", links=[{"url": "https://t.me/wth/2"}])
    event = _publish(
        bob, conflict, [_attach(withheld, "indirect"), _attach(kept)], title="Bob's event"
    )
    assert event["thumbnail"]["storage_url"] == withheld["media"]["storage_url"]
    saved = _save(
        event,
        bob,
        conflict,
        [_stored_form(source) for source in event["sources"]],
        title="Bob's event, corrected",
        note="Title",
    )
    assert saved.status_code == 200, saved.text
    case = client.post(
        "/api/v1/cases",
        json={
            "title": "Case",
            "description": case_description()["description"],
            "source_ids": [withheld["id"], kept["id"]],
        },
        headers=login_as(client, bob),
    )
    assert case.status_code == 201, case.text
    case_id = case.json()["id"]
    shelved = client.put(
        f"/api/v1/cases/{case_id}/events/{event['id']}", headers=login_as(client, bob)
    )
    client.cookies.clear()
    assert shelved.status_code == 204, shelved.text

    _report_and_withhold(withheld["id"], admin)

    assert not _hidden(db, event["id"])
    file = withheld["media"]["storage_url"]
    for reader in (None, bob, alice):
        detail = _get(f"/events/{event['id']}", reader).json()
        assert _ids(detail["sources"]) == [kept["id"]]
        assert detail["thumbnail"]["storage_url"] == kept["media"]["storage_url"]
        [version] = _get(f"/events/{event['id']}/versions", reader).json()["items"]
        assert [s["title"] for s in version["snapshot"]["sources"]] == ["Bob clip"]
        one = _get(f"/events/{event['id']}/versions/1", reader).json()
        assert [s["title"] for s in one["snapshot"]["sources"]] == ["Bob clip"]
        [card] = _get(f"/cases/{case_id}/events", reader).json()
        assert card["media"]["storage_url"] != file
        shelf = _get(f"/cases/{case_id}", reader).json()
        assert _ids(shelf["sources"]) == [kept["id"]]
        export = _get(f"/events/{event['id']}/osa", reader)
        assert export.status_code == 200, export.text
        assert "Alice clip" not in export.text and file not in json.dumps(export.json())
        case_export = _get(f"/cases/{case_id}/osa", reader)
        assert "Alice clip" not in case_export.text

    detail = _get(f"/events/{event['id']}", admin).json()
    assert _ids(detail["sources"]) == [withheld["id"], kept["id"]]
    [version] = _get(f"/events/{event['id']}/versions", admin).json()["items"]
    assert [s["title"] for s in version["snapshot"]["sources"]] == ["Alice clip", "Bob clip"]
    assert "Alice clip" in _get(f"/events/{event['id']}/osa", admin).text
    assert "Alice clip" in _get(f"/cases/{case_id}/osa", admin).text


def test_withholding_a_source_withholds_only_the_events_below_the_floor(db, make_user, conflict):
    alice = make_user("wthalice")
    bob = make_user("wthbob")
    admin = make_user("wthadmin", is_admin=True)
    withheld = _create_source(alice, title="Alice clip", links=[{"url": "https://t.me/wth/3"}])
    kept = _create_source(bob, title="Bob clip", links=[{"url": "https://t.me/wth/4"}])
    below = _publish(bob, conflict, [_attach(withheld)], title="Below the floor")
    above = _publish(bob, conflict, [_attach(withheld), _attach(kept)], title="Above the floor")
    sources_before = db.query(Source).count()

    _report_and_withhold(withheld["id"], admin)

    assert _hidden(db, below["id"])
    assert not _hidden(db, above["id"])
    assert _get(f"/events/{below['id']}", bob).status_code == 404
    assert _get(f"/events/{below['id']}", admin).json()["hidden_at"] is not None
    assert db.query(Source).count() == sources_before
    assert db.get(Source, uuid.UUID(withheld["id"])).version_no == 1
    assert (
        db.query(EventVersion).filter(EventVersion.event_id == uuid.UUID(below["id"])).all() == []
    )
    [audit] = (
        db.query(AuditLog)
        .filter(
            AuditLog.action == "event_hidden",
            AuditLog.target["event_id"].as_string() == below["id"],
        )
        .all()
    )
    assert (audit.actor_id, audit.target["source_id"]) == (admin.id, withheld["id"])


def test_restoring_the_source_restores_only_the_events_it_withheld(db, make_user, conflict):
    alice = make_user("wthalice")
    bob = make_user("wthbob")
    admin = make_user("wthadmin", is_admin=True)
    withheld = _create_source(alice, title="Alice clip", links=[{"url": "https://t.me/wth/5"}])
    other = _create_source(alice, title="Other clip", links=[{"url": "https://t.me/wth/6"}])
    followed = _publish(bob, conflict, [_attach(withheld)], title="Withheld with the source")
    moderated = _publish(bob, conflict, [_attach(withheld)], title="Withheld by a moderator")
    held_since = _publish(bob, conflict, [_attach(withheld)], title="Held by a moderator since")
    still_below = _publish(
        bob, conflict, [_attach(withheld, "context"), _attach(other)], title="Held up by another"
    )
    _moderate_event(moderated["id"], admin, hidden=True)

    _report_and_withhold(withheld["id"], admin)
    _report_and_withhold(other["id"], admin)
    _moderate_event(held_since["id"], admin, hidden=True)
    assert all(_hidden(db, e["id"]) for e in (followed, moderated, held_since, still_below))

    _restore(db, withheld["id"], admin)
    assert not _hidden(db, followed["id"])
    assert _hidden(db, moderated["id"])
    assert _hidden(db, held_since["id"])
    assert _hidden(db, still_below["id"])
    assert _event(followed["id"])["sources"][0]["id"] == withheld["id"]

    _restore(db, other["id"], admin)
    assert not _hidden(db, still_below["id"])
    assert _hidden(db, moderated["id"])

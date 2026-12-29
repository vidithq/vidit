"""A withheld source: no read hands its content to a reader who may not read it, and a published
event that falls below the evidence floor with it is withheld through moderation."""

from __future__ import annotations

import json
import uuid

from app.models.audit_log import AuditLog
from app.models.case import CaseSource
from app.models.event import STATUS_DRAFT, Event, EventVersion
from app.models.source import EventSource, Source
from app.services import moderation
from app.services.osa.extensions import VERSION_NO_FIELD
from tests._fixtures import case_description, client, error_code, make_event
from tests._osa import DEFAULT_TS
from tests.conftest import login_as
from tests.events._helpers import stage_file, staged_proof
from tests.test_source_versions import (
    _attach,
    _create_source,
    _event,
    _filed,
    _patch,
    _publish,
    _save,
    _stored_form,
    _superseded,
)


def _get(path: str, user=None):
    headers = login_as(client, user) if user is not None else {}
    resp = client.get(f"/api/v1{path}", headers=headers)
    client.cookies.clear()
    return resp


def _report_and_withhold(source_id: str, admin) -> None:
    report = client.post(
        "/api/v1/reports",
        json={
            "kind": "source",
            "target_id": source_id,
            "reason": "illegal_content",
            "details": "Illegal footage requiring takedown.",
            "reporter_name": "Jane Doe",
            "reporter_email": "jane@example.org",
            "good_faith_confirmed": True,
        },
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


def _inline(user, title: str, url: str, role: str = "direct") -> dict:
    return {"title": title, "role": role, "links": [{"url": url}], "upload_id": stage_file(user)}


def _citations(db, event_id: str) -> list[tuple[str, str | None, int]]:
    db.expire_all()
    rows = (
        db.query(EventSource)
        .filter(EventSource.event_id == uuid.UUID(event_id))
        .order_by(EventSource.position)
        .all()
    )
    return [(str(row.source_id), row.role, row.position) for row in rows]


def test_an_owners_save_keeps_the_citation_of_a_withheld_source(db, make_user, conflict):
    bob = make_user("wthbob")
    admin = make_user("wthadmin", is_admin=True)
    event = _publish(
        bob,
        conflict,
        [
            _inline(bob, "First", "https://t.me/wth/7"),
            _inline(bob, "Withheld", "https://t.me/wth/8", "context"),
            _inline(bob, "Last", "https://t.me/wth/9", "indirect"),
        ],
    )
    first, withheld, last = _ids(event["sources"])
    _report_and_withhold(withheld, admin)

    event = _event(event["id"], bob)
    shown = [_stored_form(source) for source in event["sources"]]
    assert [form["id"] for form in shown] == [first, last]
    unchanged = _save(event, bob, conflict, shown, note="Nothing")
    assert (unchanged.status_code, error_code(unchanged)) == (409, "nothing_changed")
    assert _filed(db, event["id"]) == []

    saved = _save(event, bob, conflict, shown[::-1], note="Order")
    assert saved.status_code == 200, saved.text
    assert _ids(saved.json()["sources"]) == [last, first]
    assert _citations(db, event["id"]) == [
        (last, "indirect", 0),
        (withheld, "context", 1),
        (first, "direct", 2),
    ]
    assert db.get(Source, uuid.UUID(withheld)) is not None
    [filed] = _filed(db, event["id"])
    assert [s["title"] for s in filed.snapshot["sources"]] == ["First", "Withheld", "Last"]


def test_an_admin_removes_the_citation_of_a_withheld_source(db, make_user, conflict):
    admin = make_user("wthadmin", is_admin=True)
    event = _publish(
        admin,
        conflict,
        [
            _inline(admin, "Kept", "https://t.me/wth/10"),
            _inline(admin, "Withheld", "https://t.me/wth/11", "context"),
        ],
    )
    kept, withheld = event["sources"]
    _report_and_withhold(withheld["id"], admin)

    saved = _save(_event(event["id"], admin), admin, conflict, [_stored_form(kept)])
    assert saved.status_code == 200, saved.text
    assert _citations(db, event["id"]) == [(kept["id"], "direct", 0)]
    assert db.get(Source, uuid.UUID(withheld["id"])) is not None


def _draft(db, user, sources: list[tuple[dict, str]]) -> str:
    """A ``draft`` event owned by ``user`` citing ``sources`` (each ``(source_dict, role)``)."""
    event = make_event(db, author=user, status=STATUS_DRAFT, source_url=None)
    for pos, (src, role) in enumerate(sources):
        db.add(
            EventSource(event_id=event.id, source_id=uuid.UUID(src["id"]), role=role, position=pos)
        )
    db.commit()
    return str(event.id)


def _publish_draft(draft: dict, user, conflict, sources: list[dict]):
    return _save(
        draft,
        user,
        conflict,
        sources,
        lat=48.5,
        lng=37.8,
        occurred_date="2026-06-01",
        proof=staged_proof(user),
        version_no=0,
    )


def test_publishing_a_draft_keeps_the_citation_of_a_withheld_source(db, make_user, conflict):
    alice = make_user("wthalice")
    admin = make_user("wthadmin", is_admin=True)
    withheld = _create_source(alice, title="Withheld", links=[{"url": "https://t.me/wth/12"}])
    footage = _create_source(alice, title="Footage", links=[{"url": "https://t.me/wth/13"}])
    draft_id = _draft(db, alice, [(withheld, "context"), (footage, "direct")])
    _report_and_withhold(withheld["id"], admin)

    draft = _event(draft_id, alice)
    published = _publish_draft(draft, alice, conflict, [_stored_form(s) for s in draft["sources"]])
    assert published.status_code == 200, published.text
    assert _citations(db, draft_id) == [
        (withheld["id"], "context", 0),
        (footage["id"], "direct", 1),
    ]


def test_a_case_save_keeps_the_citation_of_a_withheld_source(db, make_user):
    bob = make_user("wthbob")
    admin = make_user("wthadmin", is_admin=True)
    sources = [
        _create_source(bob, title=title, links=[{"url": f"https://t.me/wth/case/{n}"}])
        for n, title in enumerate(("First", "Withheld", "Last"))
    ]
    first, withheld, last = _ids(sources)
    case = client.post(
        "/api/v1/cases",
        json={
            "title": "Case",
            "description": case_description()["description"],
            "source_ids": [first, withheld, last],
        },
        headers=login_as(client, bob),
    )
    client.cookies.clear()
    assert case.status_code == 201, case.text
    case_id = case.json()["id"]
    _report_and_withhold(withheld, admin)

    shown = _ids(_get(f"/cases/{case_id}", bob).json()["sources"])
    assert shown == [first, last]
    saved = client.patch(
        f"/api/v1/cases/{case_id}",
        json={
            "title": "Case",
            "description": case_description()["description"],
            "source_ids": shown[::-1],
        },
        headers=login_as(client, bob),
    )
    client.cookies.clear()
    assert saved.status_code == 200, saved.text
    db.expire_all()
    rows = (
        db.query(CaseSource)
        .filter(CaseSource.case_id == uuid.UUID(case_id))
        .order_by(CaseSource.position)
        .all()
    )
    assert [(str(row.source_id), row.position) for row in rows] == [
        (last, 0),
        (withheld, 1),
        (first, 2),
    ]


def test_an_osa_import_keeps_the_citation_of_a_withheld_source(db, make_user, conflict):
    bob = make_user("wthbob")
    admin = make_user("wthadmin", is_admin=True)
    event = _publish(
        bob,
        conflict,
        [
            _inline(bob, "Withheld", "https://t.me/wth/14", "context"),
            _inline(bob, "Footage", "https://t.me/wth/15"),
        ],
    )
    withheld, footage = _ids(event["sources"])
    _report_and_withhold(withheld, admin)

    headers = login_as(client, bob)
    doc = client.get(f"/api/v1/events/{event['id']}/osa", headers=headers).json()
    assert [source["id"] for source in doc["sources"]] == [footage]
    doc["events"][0]["updated_at"] = "2099-01-01T00:00:00Z"
    doc["created_at"] = DEFAULT_TS
    result = client.post("/api/v1/osa/import", json=doc, headers=headers)
    client.cookies.clear()
    assert result.status_code == 200, result.text
    assert result.json()["events"]["updated"] == 1
    assert _citations(db, event["id"]) == [(withheld, "context", 0), (footage, "direct", 1)]
    assert db.get(Source, uuid.UUID(withheld)) is not None


def test_the_export_of_a_pinned_event_hands_a_withheld_version_only_to_an_admin(
    db, make_user, conflict
):
    alice = make_user("wthalice")
    admin = make_user("wthadmin", is_admin=True)
    withheld = _create_source(alice, title="Alice clip", links=[{"url": "https://t.me/wth/18"}])
    kept = _create_source(alice, title="Kept clip", links=[{"url": "https://t.me/wth/19"}])
    event = _publish(alice, conflict, [_attach(withheld, "indirect"), _attach(kept)])
    assert _patch(withheld["id"], alice, title="Alice clip, corrected").status_code == 200
    _report_and_withhold(withheld["id"], admin)

    export = _get(f"/events/{event['id']}/osa", alice)
    assert export.status_code == 200, export.text
    assert _ids(export.json()["sources"]) == [kept["id"]]
    assert "Alice clip" not in export.text

    admin_doc = _get(f"/events/{event['id']}/osa", admin).json()
    entries = {entry["id"]: entry for entry in admin_doc["sources"]}
    assert entries[withheld["id"]]["title"] == "Alice clip"
    assert entries[withheld["id"]][VERSION_NO_FIELD] == 1


def _moderate_source(source_id: str, user, *, hidden: bool):
    resp = client.patch(
        f"/api/v1/admin/sources/{source_id}/moderation",
        json={"hidden": hidden},
        headers=login_as(client, user),
    )
    client.cookies.clear()
    return resp


def test_an_admin_withholds_and_restores_a_source_with_the_events_it_holds_up(
    db, make_user, conflict
):
    alice = make_user("wthalice")
    bob = make_user("wthbob")
    admin = make_user("wthadmin", is_admin=True)
    source = _create_source(alice, title="Alice clip", links=[{"url": "https://t.me/wth/16"}])
    held_up = _publish(bob, conflict, [_attach(source)], title="Held up by the source")

    refused = _moderate_source(source["id"], bob, hidden=True)
    assert refused.status_code == 403, refused.text
    unknown = _moderate_source(str(uuid.uuid4()), admin, hidden=True)
    assert (unknown.status_code, error_code(unknown)) == (404, "source_not_found")

    withheld = _moderate_source(source["id"], admin, hidden=True)
    assert withheld.status_code == 200, withheld.text
    assert withheld.json()["source_id"] == source["id"]
    assert withheld.json()["title"] == "Alice clip"
    assert withheld.json()["hidden_at"] is not None
    assert _get(f"/sources/{source['id']}", bob).status_code == 404
    assert _get(f"/sources/{source['id']}", admin).json()["hidden_at"] is not None
    assert _hidden(db, held_up["id"])

    restored = _moderate_source(source["id"], admin, hidden=False)
    assert restored.status_code == 200, restored.text
    assert restored.json() == {"source_id": source["id"], "title": "Alice clip", "hidden_at": None}
    assert _get(f"/sources/{source['id']}", bob).status_code == 200
    assert not _hidden(db, held_up["id"])
    actions = sorted(
        row.action
        for row in db.query(AuditLog).filter(
            AuditLog.target["source_id"].as_string() == source["id"]
        )
    )
    assert actions == ["event_hidden", "event_unhidden", "source_hidden", "source_restored"]


def test_a_takedown_on_a_superseded_version_moves_every_version(db, make_user, conflict):
    alice = make_user("wthalice")
    admin = make_user("wthadmin", is_admin=True)
    source = _create_source(alice, title="Alice clip", links=[{"url": "https://t.me/wth/17"}])
    _publish(alice, conflict, [_attach(source)])
    assert _patch(source["id"], alice, title="Alice clip, corrected").status_code == 200
    [superseded] = _superseded(db, source["id"])

    withheld = _moderate_source(str(superseded.id), admin, hidden=True)
    assert withheld.status_code == 200, withheld.text
    db.expire_all()
    assert db.get(Source, uuid.UUID(source["id"])).hidden_at is not None
    assert db.get(Source, superseded.id).hidden_at is not None

    assert _moderate_source(source["id"], admin, hidden=False).status_code == 200
    db.expire_all()
    assert db.get(Source, superseded.id).hidden_at is None


def _lead(title: str, url: str) -> dict:
    return {"title": title, "role": "indirect", "links": [{"url": url}]}


def test_a_publish_whose_only_file_evidence_is_withheld_is_refused(db, make_user, conflict):
    alice = make_user("wthalice")
    admin = make_user("wthadmin", is_admin=True)
    footage = _create_source(alice, title="Footage", links=[{"url": "https://t.me/wth/20"}])
    lead = _create_source(
        alice, title="Lead", links=[{"url": "https://t.me/wth/21"}], upload_id=None
    )
    draft_id = _draft(db, alice, [(footage, "direct"), (lead, "indirect")])
    _report_and_withhold(footage["id"], admin)

    draft = _event(draft_id, alice)
    refused = _publish_draft(draft, alice, conflict, [_stored_form(s) for s in draft["sources"]])
    assert (refused.status_code, error_code(refused)) == (400, "source_file_required")
    assert _citations(db, draft_id) == [
        (footage["id"], "direct", 0),
        (lead["id"], "indirect", 1),
    ]


def test_an_edit_that_leaves_only_withheld_evidence_is_refused(db, make_user, conflict):
    bob = make_user("wthbob")
    admin = make_user("wthadmin", is_admin=True)
    event = _publish(
        bob,
        conflict,
        [
            _inline(bob, "Withheld", "https://t.me/wth/22"),
            _inline(bob, "Shown", "https://t.me/wth/23", "indirect"),
            _lead("Lead", "https://t.me/wth/24"),
        ],
    )
    _report_and_withhold(event["sources"][0]["id"], admin)
    assert not _hidden(db, event["id"])

    event = _event(event["id"], bob)
    _shown_file, lead = event["sources"]
    refused = _save(event, bob, conflict, [_stored_form(lead)])
    assert (refused.status_code, error_code(refused)) == (400, "source_file_required")
    assert len(_citations(db, event["id"])) == 3


def _snapshot_titles(event_id: str, reader) -> list[list[str]]:
    items = _get(f"/events/{event_id}/versions", reader).json()["items"]
    return [[s["title"] for s in item["snapshot"]["sources"]] for item in items]


def test_a_version_filed_before_a_content_edit_hides_the_withheld_source(db, make_user, conflict):
    bob = make_user("wthbob")
    admin = make_user("wthadmin", is_admin=True)
    event = _publish(
        bob,
        conflict,
        [
            _inline(bob, "Old clip", "https://t.me/wth/30"),
            _inline(bob, "Kept", "https://t.me/wth/31", "indirect"),
        ],
    )
    edited, kept = event["sources"]
    saved = _save(
        event,
        bob,
        conflict,
        [
            _stored_form(
                edited,
                title="New clip",
                links=[{"url": "https://t.me/wth/32"}],
                media_id=None,
                upload_id=stage_file(bob),
            ),
            _stored_form(kept),
        ],
    )
    assert saved.status_code == 200, saved.text
    [earlier] = _superseded(db, edited["id"])
    _report_and_withhold(edited["id"], admin)
    for reader in (None, bob):
        assert _get(f"/sources/{earlier.id}", reader).status_code == 404
    assert _get(f"/sources/{earlier.id}", admin).status_code == 200

    for reader in (None, bob):
        assert _snapshot_titles(event["id"], reader) == [["Kept"]]
    assert _snapshot_titles(event["id"], admin) == [["Old clip", "Kept"]]


def test_another_analysts_source_on_the_same_file_stays_in_their_history(db, make_user, conflict):
    alice = make_user("wthalice")
    carol = make_user("wthcarol")
    admin = make_user("wthadmin", is_admin=True)
    original = _create_source(alice, title="Alice clip", links=[{"url": "https://t.me/wth/33"}])
    resp = client.post(
        f"/api/v1/sources/{original['id']}/duplicate", headers=login_as(client, carol)
    )
    client.cookies.clear()
    assert resp.status_code == 201, resp.text
    duplicate = resp.json()
    assert duplicate["media"]["storage_url"] == original["media"]["storage_url"]
    event = _publish(carol, conflict, [_attach(duplicate)])
    saved = _save(
        event, carol, conflict, [_stored_form(event["sources"][0])], title="Carol's, corrected"
    )
    assert saved.status_code == 200, saved.text

    _report_and_withhold(original["id"], admin)

    assert _snapshot_titles(event["id"], carol) == [["Alice clip"]]


def test_a_withheld_citation_does_not_count_toward_the_source_cap(db, make_user, conflict):
    bob = make_user("wthbob")
    admin = make_user("wthadmin", is_admin=True)
    event = _publish(
        bob,
        conflict,
        [_inline(bob, "Footage", "https://t.me/wth/40")]
        + [_lead(f"Lead {n}", f"https://t.me/wth/4{n}") for n in range(1, 10)],
    )
    withheld = event["sources"][-1]["id"]
    _report_and_withhold(withheld, admin)

    event = _event(event["id"], bob)
    forms = [_stored_form(source) for source in event["sources"]]
    saved = _save(event, bob, conflict, [*forms, _lead("Lead 10", "https://t.me/wth/50")])
    assert saved.status_code == 200, saved.text
    assert len(_citations(db, event["id"])) == 11

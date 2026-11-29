"""Cases endpoints: owner CRUD with title and HTML description (blank and 500-char
refusals measured on the plain-text projection), ``event_ids`` on create (all-or-nothing),
idempotent membership verbs, chronological paging, admin withholding and takedown, reports,
user and event case lists, the card mosaic, the derived tag union, and GDPR hard delete."""

from __future__ import annotations

import functools
import uuid
from datetime import UTC, date, datetime, time

import pytest
from sqlalchemy.exc import IntegrityError

from app.database import SessionLocal
from app.models.audit_log import AuditLog
from app.models.case import Case, CaseEvent, CaseSource
from app.models.content_report import ContentReport
from app.models.event import (
    STATUS_CLOSED,
    STATUS_DETECTED,
    STATUS_GEOLOCATED,
    STATUS_REQUESTED,
    Event,
)
from app.models.media import Media
from app.models.source import EventSource, Source, SourceLink
from app.models.user import User
from app.schemas.case import DESCRIPTION_MAX_LENGTH, MAX_CREATE_EVENTS
from app.services import cases as cases_service
from app.services.sanitize import html_from_text
from tests._fixtures import case_description, client, fake_sha256, make_event
from tests.conftest import login_as


def _description(text: str) -> str:
    """A description write body: the HTML for ``text``, one paragraph per line (``sanitize.html_from_text``)."""
    return html_from_text(text)


# The table's own defaults: an undated event with no capture device.
_make_event = functools.partial(make_event, occurred_date=None, capture_device=None)


@pytest.fixture
def owner(make_user):
    return make_user("owner")


@pytest.fixture
def stranger(make_user):
    return make_user("other")


def _make_case(
    db,
    *,
    owner: User,
    title: str = "Dossier",
    description: str = "What this shelf holds.",
) -> Case:
    case = Case(owner_id=owner.id, title=title, **case_description(description))
    db.add(case)
    db.commit()
    db.refresh(case)
    return case


def _reload_case(db, case_id: uuid.UUID) -> Case | None:
    """Re-read one case, or ``None`` when gone.

    A query, not ``Session.get``: ``get`` would refresh the instance the endpoint deleted and raise ``ObjectDeletedError``."""
    return db.query(Case).filter(Case.id == case_id).first()


def _reload_event(db, event_id: uuid.UUID) -> Event | None:
    """Re-read one event, or ``None`` when gone."""
    return db.query(Event).filter(Event.id == event_id).first()


def _add(db, case: Case, event: Event) -> None:
    """Put an event on a case directly, skipping the endpoint."""
    db.add(CaseEvent(case_id=case.id, event_id=event.id))
    db.commit()


def test_create_case_returns_an_empty_shelf(db, owner):
    response = client.post(
        "/api/v1/cases",
        json={
            "title": "Zaporizhzhia plant",
            "description": _description("Strikes and their aftermath at the plant, 2025 to 2026."),
        },
        headers=login_as(client, owner),
    )
    assert response.status_code == 201
    body = response.json()
    assert body["title"] == "Zaporizhzhia plant"
    assert body["description_text"] == "Strikes and their aftermath at the plant, 2025 to 2026."
    assert body["owner"]["username"] == owner.username
    assert body["event_count"] == 0
    assert body["first_date"] is None
    assert body["last_date"] is None
    assert body["cover"] == []


def test_create_case_requires_auth():
    body = {"title": "Anon", "description": _description("Nobody's shelf.")}
    assert client.post("/api/v1/cases", json=body).status_code == 401


@pytest.mark.parametrize("title", ["", "   "])
def test_create_case_rejects_a_blank_title(owner, title):
    """A title of nothing, spaces included, is a missing title."""
    response = client.post(
        "/api/v1/cases",
        json={"title": title, "description": _description("A described shelf with no name.")},
        headers=login_as(client, owner),
    )
    assert response.status_code == 422


@pytest.mark.parametrize(
    "description",
    [
        "",
        "<p></p>",
        "<p>   </p><p>&nbsp;</p>",
        # A body whose only element carries no text: empty projection, so a missing description.
        "<hr>",
        # Text the sanitiser drops with its tag.
        "<script>alert(1)</script>",
    ],
)
def test_create_case_rejects_a_blank_description(owner, description):
    """A description whose text reads empty, spaces included, is missing."""
    response = client.post(
        "/api/v1/cases",
        json={"title": "Nameless shelf", "description": description},
        headers=login_as(client, owner),
    )
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "invalid_description"


def test_create_case_rejects_a_description_past_the_cap(owner):
    """The cap is measured on the projection, so this is one character over."""
    response = client.post(
        "/api/v1/cases",
        json={
            "title": "Long-winded",
            "description": _description("x" * (DESCRIPTION_MAX_LENGTH + 1)),
        },
        headers=login_as(client, owner),
    )
    assert response.status_code == 400
    detail = response.json()["detail"]
    assert detail["code"] == "invalid_description"
    assert str(DESCRIPTION_MAX_LENGTH) in detail["message"]


def test_create_case_rejects_a_body_over_a_sanitiser_cap(owner):
    """A body past the sanitiser's tag-count cap is refused by the service, which becomes the typed 400."""
    response = client.post(
        "/api/v1/cases",
        json={"title": "Deep", "description": "<br>" * 10_001},
        headers=login_as(client, owner),
    )
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "invalid_description"


def test_create_case_strips_the_description(db, owner):
    """The projection carries no padding, whatever whitespace the runs hold."""
    response = client.post(
        "/api/v1/cases",
        json={
            "title": "Trimmed",
            "description": _description("  Strikes on the rail corridor.  "),
        },
        headers=login_as(client, owner),
    )
    assert response.status_code == 201
    assert response.json()["description_text"] == "Strikes on the rail corridor."


def test_create_case_keeps_bold_italic_and_a_bullet_list(db, owner):
    """A description follows the proof allowlist: marks and lists survive the write."""
    description = (
        "<p><em>Strikes on </em><strong>Kupiansk</strong></p>"
        "<ul><li><p>Rail corridor</p></li><li><p>Depot</p></li></ul>"
    )
    response = client.post(
        "/api/v1/cases",
        json={"title": "Formatted", "description": description},
        headers=login_as(client, owner),
    )
    assert response.status_code == 201
    body = response.json()
    assert body["description"] == description
    assert body["description_text"] == "Strikes on Kupiansk\nRail corridor\nDepot"


def test_create_case_drops_an_image_from_the_description(db, owner):
    """Images are not allowed in a description (no upload path): the image is dropped, the rest stands."""
    response = client.post(
        "/api/v1/cases",
        json={
            "title": "No pictures",
            "description": '<img src="/media/proof.jpg"><p>Words only.</p>',
        },
        headers=login_as(client, owner),
    )
    assert response.status_code == 201
    body = response.json()
    assert body["description"] == "<p>Words only.</p>"
    assert body["description_text"] == "Words only."


def _cases_of(db, owner: User) -> int:
    """How many cases this analyst holds, read fresh."""
    db.expire_all()
    return db.query(Case).filter(Case.owner_id == owner.id).count()


def test_create_case_opens_it_on_the_picked_events(db, owner):
    """The create page's picker sends ids, and the case opens holding them."""
    first = _make_event(db, author=owner, occurred_date=date(2026, 5, 1))
    second = _make_event(db, author=owner, status=STATUS_DETECTED, occurred_date=date(2026, 5, 4))

    response = client.post(
        "/api/v1/cases",
        json={
            "title": "Kupiansk rail corridor",
            "description": _description("Three days of strikes on the corridor."),
            "event_ids": [str(first.id), str(second.id)],
        },
        headers=login_as(client, owner),
    )
    assert response.status_code == 201
    body = response.json()
    # The read is computed over the memberships the same transaction wrote.
    assert body["event_count"] == 2
    assert body["first_date"] == "2026-05-01"
    assert body["last_date"] == "2026-05-04"

    db.expire_all()
    held = {
        row.event_id
        for row in db.query(CaseEvent).filter(CaseEvent.case_id == uuid.UUID(body["id"]))
    }
    assert held == {first.id, second.id}


def test_create_case_refuses_a_foreign_event_and_lands_nothing(db, owner, stranger):
    """A foreign id is the membership route's 403, and it takes the create with it."""
    theirs = _make_event(db, author=stranger, occurred_date=date(2026, 5, 1))

    response = client.post(
        "/api/v1/cases",
        json={
            "title": "Somebody else's work",
            "description": _description("A shelf built out of another analyst's rows."),
            "event_ids": [str(theirs.id)],
        },
        headers=login_as(client, owner),
    )
    assert response.status_code == 403
    assert _cases_of(db, owner) == 0


def test_create_case_refuses_an_ineligible_event_and_lands_nothing(db, owner):
    """A request is an ask rather than an answer: 409, and no half-filled shelf."""
    asked = _make_event(db, author=owner, status=STATUS_REQUESTED)
    good = _make_event(db, author=owner, occurred_date=date(2026, 5, 1))

    response = client.post(
        "/api/v1/cases",
        json={
            "title": "Mixed pick",
            "description": _description("One row that stands and one that is only an ask."),
            "event_ids": [str(good.id), str(asked.id)],
        },
        headers=login_as(client, owner),
    )
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "event_not_collectable"
    # The eligible id in the same body is not shelved either: the create is all-or-nothing.
    assert _cases_of(db, owner) == 0
    db.expire_all()
    assert db.query(CaseEvent).filter(CaseEvent.event_id == good.id).count() == 0


def test_create_case_refuses_an_unknown_event(db, owner):
    response = client.post(
        "/api/v1/cases",
        json={
            "title": "Phantom",
            "description": _description("A shelf pointing at an id no event carries."),
            "event_ids": [str(uuid.uuid4())],
        },
        headers=login_as(client, owner),
    )
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "event_not_found"
    assert _cases_of(db, owner) == 0


def test_create_case_caps_the_event_ids(db, owner):
    """Past the cap the body is refused outright, before any row is read."""
    response = client.post(
        "/api/v1/cases",
        json={
            "title": "Runaway",
            "description": _description("More ids than one create may carry."),
            "event_ids": [str(uuid.uuid4()) for _ in range(MAX_CREATE_EVENTS + 1)],
        },
        headers=login_as(client, owner),
    )
    assert response.status_code == 422
    assert _cases_of(db, owner) == 0


def test_create_case_collapses_duplicate_event_ids(db, owner):
    """Ticking one row is one membership, however many times the id arrives."""
    event = _make_event(db, author=owner, occurred_date=date(2026, 5, 1))

    response = client.post(
        "/api/v1/cases",
        json={
            "title": "Doubled",
            "description": _description("The same row, sent twice."),
            "event_ids": [str(event.id), str(event.id)],
        },
        headers=login_as(client, owner),
    )
    assert response.status_code == 201
    body = response.json()
    assert body["event_count"] == 1

    db.expire_all()
    assert db.query(CaseEvent).filter(CaseEvent.case_id == uuid.UUID(body["id"])).count() == 1


def test_update_case_writes_both_fields_and_is_owner_only(db, owner, stranger):
    case = _make_case(db, owner=owner)

    mine = client.patch(
        f"/api/v1/cases/{case.id}",
        json={
            "title": "Operation reconstruction",
            "description": _description("Every strike of the operation, in the order they landed."),
        },
        headers=login_as(client, owner),
    )
    assert mine.status_code == 200
    assert mine.json()["title"] == "Operation reconstruction"
    assert mine.json()["description_text"] == (
        "Every strike of the operation, in the order they landed."
    )

    theirs = client.patch(
        f"/api/v1/cases/{case.id}",
        json={"title": "Hijacked", "description": _description("Somebody else's words.")},
        headers=login_as(client, stranger),
    )
    assert theirs.status_code == 403

    db.expire_all()
    reloaded = _reload_case(db, case.id)
    assert reloaded.title == "Operation reconstruction"
    assert reloaded.description_text == ("Every strike of the operation, in the order they landed.")


def test_update_case_rejects_a_blank_description(db, owner):
    """Both fields ride every edit, so a description cannot be cleared."""
    case = _make_case(db, owner=owner)

    response = client.patch(
        f"/api/v1/cases/{case.id}",
        json={"title": "Still named", "description": _description("  ")},
        headers=login_as(client, owner),
    )
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "invalid_description"

    db.expire_all()
    assert _reload_case(db, case.id).description_text == "What this shelf holds."


def test_update_case_rejects_a_blank_title(db, owner):
    """The title takes the same refusal as the description it rides with."""
    case = _make_case(db, owner=owner)
    before = _reload_case(db, case.id).title

    response = client.patch(
        f"/api/v1/cases/{case.id}",
        json={"title": "   ", "description": _description("Still described.")},
        headers=login_as(client, owner),
    )
    assert response.status_code == 422

    db.expire_all()
    assert _reload_case(db, case.id).title == before


def test_delete_case_leaves_its_events_alone(db, owner):
    case = _make_case(db, owner=owner)
    event = _make_event(db, author=owner, occurred_date=date(2026, 5, 1))
    _add(db, case, event)
    # Read the ids before the row goes (the session's copy of a deleted instance cannot answer).
    case_id, event_id = case.id, event.id

    response = client.delete(f"/api/v1/cases/{case_id}", headers=login_as(client, owner))
    assert response.status_code == 204

    db.expire_all()
    assert _reload_case(db, case_id) is None
    # The membership went with the case; the event did not.
    assert db.query(CaseEvent).filter(CaseEvent.case_id == case_id).count() == 0
    assert _reload_event(db, event_id) is not None


def test_delete_case_is_owner_only(db, owner, stranger):
    case = _make_case(db, owner=owner)
    response = client.delete(f"/api/v1/cases/{case.id}", headers=login_as(client, stranger))
    assert response.status_code == 403

    db.expire_all()
    assert _reload_case(db, case.id) is not None


def test_add_event_is_idempotent(db, owner):
    case = _make_case(db, owner=owner)
    event = _make_event(db, author=owner, occurred_date=date(2026, 5, 1))
    headers = login_as(client, owner)
    path = f"/api/v1/cases/{case.id}/events/{event.id}"

    assert client.put(path, headers=headers).status_code == 204
    assert client.put(path, headers=headers).status_code == 204

    db.expire_all()
    assert (
        db.query(CaseEvent)
        .filter(
            CaseEvent.case_id == case.id,
            CaseEvent.event_id == event.id,
        )
        .count()
        == 1
    )


def test_add_event_surfaces_a_violation_that_is_not_the_duplicate(db, owner):
    """Locking the case catches concurrent deletion; direct insert surfaces non-duplicate violations.

    ``add_event`` locks the case first and raises ``CaseNotFoundError`` if deleted concurrently,
    while ``ON CONFLICT DO NOTHING`` in ``insert_memberships`` skips duplicates only so a vanished
    parent row fails the FK (23503) and surfaces."""
    case = _make_case(db, owner=owner)
    event = _make_event(db, author=owner, occurred_date=date(2026, 5, 1))
    case_id = case.id
    db.refresh(case)

    other = SessionLocal()
    try:
        other.query(Case).filter(Case.id == case_id).delete(synchronize_session=False)
        other.commit()
    finally:
        other.close()

    with pytest.raises(cases_service.CaseNotFoundError):
        cases_service.add_event(db, case_id=case_id, event_id=event.id, user=owner)
    db.rollback()

    with pytest.raises(IntegrityError):
        cases_service.insert_memberships(db, case_id=case_id, event_ids=[event.id])
    db.rollback()


def test_remove_event_is_idempotent(db, owner):
    case = _make_case(db, owner=owner)
    event = _make_event(db, author=owner, occurred_date=date(2026, 5, 1))
    _add(db, case, event)
    headers = login_as(client, owner)
    path = f"/api/v1/cases/{case.id}/events/{event.id}"

    assert client.delete(path, headers=headers).status_code == 204
    assert client.delete(path, headers=headers).status_code == 204

    db.expire_all()
    assert db.query(CaseEvent).filter(CaseEvent.event_id == event.id).count() == 0
    assert _reload_event(db, event.id) is not None


def test_add_someone_elses_event_is_403(db, owner, stranger):
    """The ownership invariant: a case only ever holds its owner's work."""
    case = _make_case(db, owner=owner)
    theirs = _make_event(db, author=stranger, occurred_date=date(2026, 5, 1))

    response = client.put(
        f"/api/v1/cases/{case.id}/events/{theirs.id}",
        headers=login_as(client, owner),
    )
    assert response.status_code == 403

    db.expire_all()
    assert db.query(CaseEvent).filter(CaseEvent.event_id == theirs.id).count() == 0


def test_add_to_someone_elses_case_is_403(db, owner, stranger):
    case = _make_case(db, owner=owner)
    mine = _make_event(db, author=stranger, occurred_date=date(2026, 5, 1))

    response = client.put(
        f"/api/v1/cases/{case.id}/events/{mine.id}",
        headers=login_as(client, stranger),
    )
    assert response.status_code == 403


def test_add_unknown_event_is_404(db, owner):
    case = _make_case(db, owner=owner)
    response = client.put(
        f"/api/v1/cases/{case.id}/events/{uuid.uuid4()}",
        headers=login_as(client, owner),
    )
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "event_not_found"


@pytest.mark.parametrize(
    ("status_value", "before_closed_status", "hidden", "deleted"),
    [
        (STATUS_REQUESTED, None, False, False),
        (STATUS_CLOSED, STATUS_GEOLOCATED, False, False),
        (STATUS_GEOLOCATED, None, True, False),
        (STATUS_GEOLOCATED, None, False, True),
    ],
    ids=["requested", "retracted", "withheld", "soft-deleted"],
)
def test_add_ineligible_event_is_409(
    db, owner, status_value, before_closed_status, hidden, deleted
):
    """A case shows visible, worked rows: everything else is a 409 (event state, not permission)."""
    case = _make_case(db, owner=owner)
    event = _make_event(
        db,
        author=owner,
        status=status_value,
        before_closed_status=before_closed_status,
        hidden=hidden,
        deleted=deleted,
        occurred_date=date(2026, 5, 1),
    )

    response = client.put(
        f"/api/v1/cases/{case.id}/events/{event.id}",
        headers=login_as(client, owner),
    )
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "event_not_collectable"


def test_detections_are_collectable(db, owner):
    """``detected`` is in the set: a case curates work in progress too."""
    case = _make_case(db, owner=owner)
    detection = _make_event(
        db, author=owner, status=STATUS_DETECTED, occurred_date=date(2026, 5, 1)
    )

    response = client.put(
        f"/api/v1/cases/{case.id}/events/{detection.id}",
        headers=login_as(client, owner),
    )
    assert response.status_code == 204


def test_remove_works_on_an_event_that_became_ineligible(db, owner):
    """An owner can always clear a membership, whatever the event did since."""
    case = _make_case(db, owner=owner)
    event = _make_event(db, author=owner, occurred_date=date(2026, 5, 1))
    _add(db, case, event)

    event.status = STATUS_CLOSED
    event.closed_at = datetime.now(UTC)
    event.before_closed_status = STATUS_GEOLOCATED
    db.commit()

    response = client.delete(
        f"/api/v1/cases/{case.id}/events/{event.id}",
        headers=login_as(client, owner),
    )
    assert response.status_code == 204
    db.expire_all()
    assert db.query(CaseEvent).filter(CaseEvent.event_id == event.id).count() == 0


def test_read_counts_and_date_range_only_showable_items(db, owner):
    case = _make_case(db, owner=owner)
    _add(db, case, _make_event(db, author=owner, occurred_date=date(2026, 3, 1)))
    _add(db, case, _make_event(db, author=owner, occurred_date=date(2026, 7, 9)))
    # Undated: counted, but outside the range the dates describe.
    _add(db, case, _make_event(db, author=owner))
    # Withheld after it was added: out of the count and range, with no write to the membership table.
    _add(
        db,
        case,
        _make_event(db, author=owner, occurred_date=date(2020, 1, 1), hidden=True),
    )

    body = client.get(f"/api/v1/cases/{case.id}").json()
    # The header: what the case says it holds, then what it holds.
    assert body["description_text"] == "What this shelf holds."
    assert body["event_count"] == 3
    assert body["first_date"] == "2026-03-01"
    assert body["last_date"] == "2026-07-09"


def test_read_unknown_case_is_404():
    response = client.get(f"/api/v1/cases/{uuid.uuid4()}")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "case_not_found"


def test_items_read_in_chronological_order_with_undated_last(db, owner):
    case = _make_case(db, owner=owner)
    undated = _make_event(db, author=owner)
    late = _make_event(db, author=owner, occurred_date=date(2026, 7, 9))
    early_evening = _make_event(
        db, author=owner, occurred_date=date(2026, 3, 1), occurred_time=time(19, 30)
    )
    early_morning = _make_event(
        db, author=owner, occurred_date=date(2026, 3, 1), occurred_time=time(6, 15)
    )
    early_no_hour = _make_event(db, author=owner, occurred_date=date(2026, 3, 1))
    for event in (undated, late, early_evening, early_morning, early_no_hour):
        _add(db, case, event)

    rows = client.get(f"/api/v1/cases/{case.id}/events").json()
    assert [row["id"] for row in rows] == [
        str(early_morning.id),
        str(early_evening.id),
        # Same day, no hour: after the timed ones.
        str(early_no_hour.id),
        str(late.id),
        # No date at all: last.
        str(undated.id),
    ]


def test_items_page_through_the_link_header(db, owner):
    case = _make_case(db, owner=owner)
    events = [
        _make_event(db, author=owner, occurred_date=date(2026, 3, day)) for day in range(1, 6)
    ]
    # One undated row, so the walk crosses the stand-in boundary too.
    events.append(_make_event(db, author=owner))
    for event in events:
        _add(db, case, event)

    seen: list[str] = []
    url = f"/api/v1/cases/{case.id}/events?limit=2"
    pages = 0
    while url is not None:
        response = client.get(url)
        assert response.status_code == 200
        seen.extend(row["id"] for row in response.json())
        pages += 1
        link = response.headers.get("Link")
        url = link.split(";")[0].strip("<>") if link else None
        assert pages < 10, "cursor walk did not terminate"

    assert pages == 3
    assert seen == [str(event.id) for event in events]
    # No page repeated a row and none was skipped.
    assert len(set(seen)) == len(seen)


def test_items_reject_a_malformed_cursor(db, owner):
    case = _make_case(db, owner=owner)
    response = client.get(f"/api/v1/cases/{case.id}/events?cursor=not-a-cursor")
    assert response.status_code == 422


def _moderate(case_id, *, hidden: bool, as_user):
    return client.patch(
        f"/api/v1/admin/cases/{case_id}/moderation",
        json={"hidden": hidden},
        headers=login_as(client, as_user),
    )


def test_admin_takedown_hides_a_case_from_everyone_but_admins(db, owner, stranger, admin_user):
    case = _make_case(db, owner=owner)
    _add(db, case, _make_event(db, author=owner, occurred_date=date(2026, 5, 1)))

    takedown = _moderate(case.id, hidden=True, as_user=admin_user)
    assert takedown.status_code == 200
    assert takedown.json()["hidden_at"] is not None

    client.cookies.clear()
    assert client.get(f"/api/v1/cases/{case.id}").status_code == 404
    assert (
        client.get(f"/api/v1/cases/{case.id}", headers=login_as(client, stranger)).status_code
        == 404
    )
    client.cookies.clear()
    # The owner is not exempt: a takedown freezes the shelf for them too.
    assert (
        client.get(f"/api/v1/cases/{case.id}", headers=login_as(client, owner)).status_code == 404
    )
    client.cookies.clear()
    assert (
        client.get(f"/api/v1/cases/{case.id}", headers=login_as(client, admin_user)).status_code
        == 200
    )


def test_admin_moderation_hides_then_restores_a_case(db, owner, admin_user):
    """The takedown is reversible: what the PATCH withholds, the PATCH puts back."""
    case = _make_case(db, owner=owner)
    _add(db, case, _make_event(db, author=owner, occurred_date=date(2026, 5, 1)))

    hidden = _moderate(case.id, hidden=True, as_user=admin_user)
    assert hidden.status_code == 200
    assert hidden.json()["hidden_at"] is not None
    client.cookies.clear()
    assert client.get(f"/api/v1/cases/{case.id}").status_code == 404

    restored = _moderate(case.id, hidden=False, as_user=admin_user)
    assert restored.status_code == 200
    assert restored.json()["hidden_at"] is None
    assert restored.json()["case_id"] == str(case.id)
    client.cookies.clear()
    assert client.get(f"/api/v1/cases/{case.id}").status_code == 200
    # The owner's profile shelf carries it again.
    body = client.get(f"/api/v1/users/{owner.username}/cases").json()
    assert [item["id"] for item in body] == [str(case.id)]


def test_admin_moderation_is_idempotent_both_ways(db, owner, admin_user):
    case = _make_case(db, owner=owner)

    first = _moderate(case.id, hidden=True, as_user=admin_user).json()
    client.cookies.clear()
    second = _moderate(case.id, hidden=True, as_user=admin_user).json()
    # An already withheld case keeps its original stamp.
    assert first["hidden_at"] == second["hidden_at"]

    client.cookies.clear()
    assert _moderate(case.id, hidden=False, as_user=admin_user).json()["hidden_at"] is None
    client.cookies.clear()
    third = _moderate(case.id, hidden=False, as_user=admin_user)
    assert third.status_code == 200
    assert third.json()["hidden_at"] is None


def test_admin_moderation_404s_on_an_unknown_case(db, admin_user):
    response = _moderate(uuid.uuid4(), hidden=False, as_user=admin_user)
    assert response.status_code == 404


def test_withheld_case_is_out_of_the_profile_list(db, owner, admin_user):
    case = _make_case(db, owner=owner)
    _add(db, case, _make_event(db, author=owner, occurred_date=date(2026, 5, 1)))
    _moderate(case.id, hidden=True, as_user=admin_user)
    client.cookies.clear()

    assert client.get(f"/api/v1/users/{owner.username}/cases").json() == []


def test_anonymous_report_of_a_case_is_accepted(db, owner):
    """No account needed, as for reporting an event."""
    case = _make_case(db, owner=owner)
    client.cookies.clear()

    response = client.post(
        "/api/v1/reports",
        json={
            "kind": "case",
            "target_id": str(case.id),
            "reason": "privacy",
            "details": "This shelf names a private address.",
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["case"]["id"] == str(case.id)
    assert body["case"]["title"] == case.title
    assert body["case"]["owner"]["username"] == owner.username
    # One target per row, and no verdict yet.
    assert body["event_id"] is None
    assert body["reporter_id"] is None
    assert body["resolved_at"] is None

    db.expire_all()
    stored = db.query(ContentReport).filter(ContentReport.id == body["id"]).one()
    assert stored.case_id == case.id
    assert stored.event_id is None
    assert stored.details == "This shelf names a private address."


def test_authenticated_report_of_a_case_records_the_reporter(db, owner, stranger):
    case = _make_case(db, owner=owner)
    response = client.post(
        "/api/v1/reports",
        json={"kind": "case", "target_id": str(case.id), "reason": "copyright"},
        headers=login_as(client, stranger),
    )
    assert response.status_code == 201, response.text
    assert response.json()["reporter_id"] == str(stranger.id)
    assert response.json()["details"] is None


def test_report_a_withheld_case_is_404(db, owner, admin_user):
    """A withheld case cannot be reported: the same 404 as an unknown id."""
    case = _make_case(db, owner=owner)
    _moderate(case.id, hidden=True, as_user=admin_user)
    client.cookies.clear()

    response = client.post(
        "/api/v1/reports",
        json={"kind": "case", "target_id": str(case.id), "reason": "other"},
    )
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "case_not_found"


def test_report_an_unknown_case_is_404():
    response = client.post(
        "/api/v1/reports",
        json={"kind": "case", "target_id": str(uuid.uuid4()), "reason": "other"},
    )
    assert response.status_code == 404


@pytest.fixture
def report_ids(db):
    """Reports a test files, dropped by id."""
    ids: list[uuid.UUID] = []
    yield ids
    db.expire_all()
    if ids:
        db.query(ContentReport).filter(ContentReport.id.in_(ids)).delete(synchronize_session=False)
        db.commit()


def _report(case: Case, report_ids: list[uuid.UUID]) -> str:
    client.cookies.clear()
    response = client.post(
        "/api/v1/reports",
        json={"kind": "case", "target_id": str(case.id), "reason": "other"},
    )
    assert response.status_code == 201, response.text
    report_ids.append(uuid.UUID(response.json()["id"]))
    return response.json()["id"]


def _owner_deletes(case: Case, owner: User) -> None:
    client.cookies.clear()
    response = client.delete(f"/api/v1/cases/{case.id}", headers=login_as(client, owner))
    assert response.status_code == 204
    client.cookies.clear()


def _resolve(report_id: str, resolution: str, admin_user: User):
    client.cookies.clear()
    response = client.post(
        f"/api/v1/admin/reports/{report_id}/resolve",
        json={"resolution": resolution},
        headers=login_as(client, admin_user),
    )
    client.cookies.clear()
    return response


def _queue_row(report_id: str, admin_user: User) -> dict:
    client.cookies.clear()
    rows = client.get(
        "/api/v1/admin/reports?page=1&per_page=100", headers=login_as(client, admin_user)
    ).json()["items"]
    client.cookies.clear()
    return next(row for row in rows if row["id"] == report_id)


def test_owner_delete_under_an_open_report_withholds_the_case(
    db, owner, stranger, admin_user, report_ids
):
    """The owner's delete succeeds, and the case leaves every read but an admin's."""
    case = _make_case(db, owner=owner, title="Reported shelf")
    event = _make_event(db, author=owner, occurred_date=date(2026, 5, 1))
    _add(db, case, event)
    _report(case, report_ids)

    _owner_deletes(case, owner)

    db.expire_all()
    stored = _reload_case(db, case.id)
    assert stored is not None and stored.deleted_at is not None
    assert stored.hidden_at is None

    path = f"/api/v1/cases/{case.id}"
    assert client.get(path).status_code == 404
    assert client.get(f"{path}/events").status_code == 404
    assert (
        client.post(
            "/api/v1/reports",
            json={"kind": "case", "target_id": str(case.id), "reason": "other"},
        ).status_code
        == 404
    )
    assert client.get(path, headers=login_as(client, stranger)).status_code == 404
    client.cookies.clear()
    assert client.get(f"/api/v1/users/{owner.username}/cases").json() == []
    assert client.get(f"/api/v1/search?type=case&author={owner.username}").json()["hits"] == []

    # The owner sees it as deleted too, and can no longer write to it.
    headers = login_as(client, owner)
    assert client.get(path).status_code == 404
    assert client.get(f"/api/v1/users/{owner.username}/cases").json() == []
    assert client.get(f"/api/v1/events/{event.id}/cases").json() == []
    patch = {"title": "Renamed", "description": _description("Still here.")}
    assert client.patch(path, json=patch, headers=headers).status_code == 404
    assert client.delete(path, headers=headers).status_code == 404
    assert client.put(f"{path}/events/{event.id}", headers=headers).status_code == 404
    client.cookies.clear()

    # A moderator still reads it in full.
    login_as(client, admin_user)
    assert client.get(path).json()["event_count"] == 1
    assert [row["id"] for row in client.get(f"{path}/events").json()] == [str(event.id)]
    client.cookies.clear()


def test_the_queue_names_an_owner_deleted_case(db, owner, admin_user, report_ids):
    case = _make_case(db, owner=owner)
    live_report = _report(case, report_ids)
    assert _queue_row(live_report, admin_user)["case"]["deleted_at"] is None

    _owner_deletes(case, owner)

    reported = _queue_row(live_report, admin_user)["case"]
    assert reported["id"] == str(case.id)
    assert reported["title"] == case.title
    assert reported["owner"]["username"] == owner.username
    assert reported["deleted_at"] is not None


@pytest.mark.parametrize("resolution", ["dismissed", "hidden"])
def test_resolving_the_report_erases_the_owner_deleted_case(
    db, owner, admin_user, report_ids, resolution
):
    case = _make_case(db, owner=owner)
    event = _make_event(db, author=owner, occurred_date=date(2026, 5, 1))
    _add(db, case, event)
    report_id = _report(case, report_ids)
    _owner_deletes(case, owner)
    case_id, title = case.id, case.title

    response = _resolve(report_id, resolution, admin_user)
    assert response.status_code == 200, response.text
    assert response.json()["resolution"] == resolution
    assert response.json()["case"] is None

    db.expire_all()
    assert _reload_case(db, case_id) is None
    assert db.query(CaseEvent).filter(CaseEvent.case_id == case_id).count() == 0
    assert _reload_event(db, event.id) is not None
    # The report stays, as the record of what was decided.
    report = db.query(ContentReport).filter(ContentReport.id == report_id).one()
    assert report.resolution == resolution
    assert report.case_id is None
    erased = (
        db.query(AuditLog)
        .filter(AuditLog.actor_id == admin_user.id, AuditLog.action == "case_erased")
        .one()
    )
    assert erased.target == {"case_id": str(case_id), "title": title}


def test_owner_delete_without_an_open_report_erases_at_once(db, owner, admin_user, report_ids):
    """A resolved report does not hold the case back."""
    case = _make_case(db, owner=owner)
    report_id = _report(case, report_ids)
    assert _resolve(report_id, "dismissed", admin_user).status_code == 200
    case_id = case.id

    _owner_deletes(case, owner)

    db.expire_all()
    assert _reload_case(db, case_id) is None


def test_an_owner_deleted_case_waits_for_its_last_open_report(db, owner, admin_user, report_ids):
    case = _make_case(db, owner=owner)
    first = _report(case, report_ids)
    second = _report(case, report_ids)
    _owner_deletes(case, owner)
    case_id = case.id

    assert _resolve(first, "hidden", admin_user).status_code == 200
    db.expire_all()
    kept = _reload_case(db, case_id)
    assert kept is not None and kept.deleted_at is not None and kept.hidden_at is not None
    assert _queue_row(second, admin_user)["case"]["id"] == str(case_id)

    assert _resolve(second, "dismissed", admin_user).status_code == 200
    db.expire_all()
    assert _reload_case(db, case_id) is None


def test_a_live_case_survives_its_reports_being_resolved(db, owner, admin_user, report_ids):
    case = _make_case(db, owner=owner)
    report_id = _report(case, report_ids)

    assert _resolve(report_id, "dismissed", admin_user).status_code == 200

    db.expire_all()
    assert _reload_case(db, case.id) is not None


def test_erasing_the_owner_erases_a_case_under_an_open_report(db, owner, admin_user, report_ids):
    """Account erasure takes the case whatever its reports; each report stays, orphaned,
    and takes only ``dismissed``."""
    case = _make_case(db, owner=owner)
    report_id = _report(case, report_ids)
    _owner_deletes(case, owner)
    case_id = case.id

    client.cookies.clear()
    response = client.delete(
        f"/api/v1/admin/users/{owner.id}?hard=true", headers=login_as(client, admin_user)
    )
    assert response.status_code == 200
    client.cookies.clear()

    db.expire_all()
    assert _reload_case(db, case_id) is None
    assert _queue_row(report_id, admin_user)["case"] is None
    assert (
        _resolve(report_id, "hidden", admin_user).json()["detail"]["code"] == "report_target_gone"
    )
    assert _resolve(report_id, "dismissed", admin_user).status_code == 200


def test_empty_cases_are_the_owners_view_only(db, owner, stranger):
    filled = _make_case(db, owner=owner, title="Filled")
    _add(db, filled, _make_event(db, author=owner, occurred_date=date(2026, 5, 1)))
    _make_case(db, owner=owner, title="Empty")

    anonymous = client.get(f"/api/v1/users/{owner.username}/cases").json()
    assert [item["title"] for item in anonymous] == ["Filled"]

    reader = client.get(
        f"/api/v1/users/{owner.username}/cases", headers=login_as(client, stranger)
    ).json()
    assert len(reader) == 1
    client.cookies.clear()

    mine = client.get(
        f"/api/v1/users/{owner.username}/cases", headers=login_as(client, owner)
    ).json()
    assert {item["title"] for item in mine} == {"Filled", "Empty"}


def test_a_case_whose_items_all_left_reads_as_empty(db, owner):
    """The count is computed, so a row going away empties the shelf on its own."""
    case = _make_case(db, owner=owner, title="Drained")
    event = _make_event(db, author=owner, occurred_date=date(2026, 5, 1))
    _add(db, case, event)

    event.deleted_at = datetime.now(UTC)
    db.commit()

    assert client.get(f"/api/v1/users/{owner.username}/cases").json() == []
    assert client.get(f"/api/v1/cases/{case.id}").json()["event_count"] == 0


def test_event_cases_report_membership_to_the_owner(db, owner):
    holding = _make_case(db, owner=owner, title="Holding")
    _make_case(db, owner=owner, title="Other")
    event = _make_event(db, author=owner, occurred_date=date(2026, 5, 1))
    _add(db, holding, event)

    body = client.get(f"/api/v1/events/{event.id}/cases", headers=login_as(client, owner)).json()
    by_title = {item["title"]: item["in_case"] for item in body}
    assert by_title == {"Holding": True, "Other": False}


def test_event_cases_carry_each_cases_cover(db, owner):
    """The popover row wears the profile card's mosaic, so both add surfaces look alike."""
    holding = _make_case(db, owner=owner, title="Holding")
    _make_case(db, owner=owner, title="Other")
    event = _make_event(db, author=owner, occurred_date=date(2026, 5, 1))
    _add_media(db, event, "cover.jpg")
    _add(db, holding, event)
    db.commit()

    body = client.get(f"/api/v1/events/{event.id}/cases", headers=login_as(client, owner)).json()
    covers = {item["title"]: item["cover"] for item in body}
    assert covers == {
        "Holding": client.get(f"/api/v1/cases/{holding.id}").json()["cover"],
        "Other": [],
    }
    assert covers["Holding"][0]["url"] == "https://media.example.com/cover.jpg"


def test_event_cases_count_each_case_on_the_showable_predicate(db, owner):
    """The count under a title is the one the case's own page prints (same predicate)."""
    case = _make_case(db, owner=owner, title="Holding")
    empty = _make_case(db, owner=owner, title="Other")
    event = _make_event(db, author=owner, occurred_date=date(2026, 5, 1))
    _add(db, case, event)
    _add(db, case, _make_event(db, author=owner, occurred_date=date(2026, 6, 1)))
    _add(
        db,
        case,
        _make_event(db, author=owner, occurred_date=date(2020, 1, 1), hidden=True),
    )

    body = client.get(f"/api/v1/events/{event.id}/cases", headers=login_as(client, owner)).json()
    assert {item["title"]: item["event_count"] for item in body} == {
        "Holding": 2,
        "Other": 0,
    }
    assert client.get(f"/api/v1/cases/{case.id}").json()["event_count"] == 2
    assert client.get(f"/api/v1/cases/{empty.id}").json()["event_count"] == 0


def test_event_cases_are_owner_only(db, owner, stranger):
    event = _make_event(db, author=owner, occurred_date=date(2026, 5, 1))
    assert client.get(f"/api/v1/events/{event.id}/cases").status_code == 401
    assert (
        client.get(
            f"/api/v1/events/{event.id}/cases", headers=login_as(client, stranger)
        ).status_code
        == 403
    )


def _add_media(
    db,
    event: Event,
    name: str,
    kind: str = "image",
    role: str = "source",
    source_role: str = "direct",
    is_graphic: bool = False,
):
    """Give one event a file the card rule may pick: a new source of ``source_role`` carrying it,
    or a proof image."""
    media = Media(sha256=fake_sha256(), storage_url=f"https://media.example.com/{name}", kind=kind)
    if role == "proof":
        event.media.append(media)
        return
    event.event_sources.append(
        EventSource(
            role=source_role,
            position=len(event.event_sources),
            source=Source(
                capture_device=None,
                is_graphic=is_graphic,
                links=[SourceLink(url=f"https://example.com/{name}")],
                media=media,
            ),
        )
    )


def _tile_urls(case: Case) -> list[str]:
    body = client.get(f"/api/v1/cases/{case.id}").json()
    return [tile["url"] for tile in body["cover"]]


def test_mosaic_is_empty_without_media(db, owner):
    """An item with nothing a card may show contributes no tile, so the case wears the placeholder."""
    case = _make_case(db, owner=owner)
    _add(db, case, _make_event(db, author=owner, occurred_date=date(2026, 3, 1)))
    assert client.get(f"/api/v1/cases/{case.id}").json()["cover"] == []


def test_mosaic_of_one_item_is_one_tile(db, owner):
    case = _make_case(db, owner=owner)
    event = _make_event(db, author=owner, occurred_date=date(2026, 3, 1))
    _add_media(db, event, "only.jpg")
    _add(db, case, event)
    db.commit()

    assert client.get(f"/api/v1/cases/{case.id}").json()["cover"] == [
        {"url": "https://media.example.com/only.jpg", "kind": "image", "role": "source"}
    ]


def test_mosaic_takes_the_first_four_items_in_chronological_order(db, owner):
    """Six items, four tiles: the walk follows the case page's order and stops at four."""
    case = _make_case(db, owner=owner)
    for day in range(1, 7):
        event = _make_event(db, author=owner, occurred_date=date(2026, 3, day))
        _add_media(db, event, f"day{day}.jpg")
        _add(db, case, event)
    db.commit()

    assert _tile_urls(case) == [f"https://media.example.com/day{day}.jpg" for day in (1, 2, 3, 4)]


def test_mosaic_skips_a_graphic_item_and_keeps_walking(db, owner):
    """A flagged item is stepped over, so no reader meets death or injury on a card and the mosaic fills from later items."""
    case = _make_case(db, owner=owner)
    graphic = _make_event(db, author=owner, occurred_date=date(2026, 3, 1), is_graphic=True)
    _add_media(db, graphic, "graphic.jpg")
    _add(db, case, graphic)
    for day in (2, 3):
        event = _make_event(db, author=owner, occurred_date=date(2026, 3, day))
        _add_media(db, event, f"day{day}.jpg")
        _add(db, case, event)
    db.commit()

    assert _tile_urls(case) == [
        "https://media.example.com/day2.jpg",
        "https://media.example.com/day3.jpg",
    ]


def test_mosaic_skips_an_item_with_any_graphic_source(db, owner):
    """An item is graphic when any of its sources is: a flagged context source keeps the
    item off the mosaic even though the source with the file is not flagged."""
    case = _make_case(db, owner=owner)
    flagged = _make_event(db, author=owner, occurred_date=date(2026, 3, 1))
    _add_media(db, flagged, "unflagged.jpg")
    _add_media(db, flagged, "context.mp4", kind="video", source_role="context", is_graphic=True)
    shown = _make_event(db, author=owner, occurred_date=date(2026, 3, 2))
    _add_media(db, shown, "shown.jpg")
    for event in (flagged, shown):
        _add(db, case, event)
    db.commit()

    assert _tile_urls(case) == ["https://media.example.com/shown.jpg"]


def test_a_tile_takes_the_first_source_image_in_source_order(db, owner):
    """Source files come first in source order, proof images after them, and the first image
    of that walk is the tile."""
    case = _make_case(db, owner=owner)
    event = _make_event(db, author=owner, occurred_date=date(2026, 3, 1))
    _add_media(db, event, "proof.jpg", role="proof")
    _add_media(db, event, "context.jpg", source_role="context")
    _add_media(db, event, "direct.jpg")
    _add(db, case, event)
    db.commit()

    assert client.get(f"/api/v1/cases/{case.id}").json()["cover"] == [
        {"url": "https://media.example.com/context.jpg", "kind": "image", "role": "source"}
    ]


def test_a_tile_prefers_an_image_over_a_clip_on_the_same_item(db, owner):
    """A tile never plays: an item with a source clip and a proof image offers the picture; a clip-only item tiles as a clip."""
    case = _make_case(db, owner=owner)
    both = _make_event(db, author=owner, occurred_date=date(2026, 3, 1))
    _add_media(db, both, "footage.mp4", kind="video")
    _add_media(db, both, "proof.jpg", role="proof")
    clip_only = _make_event(db, author=owner, occurred_date=date(2026, 3, 2))
    _add_media(db, clip_only, "clip.mp4", kind="video")
    for event in (both, clip_only):
        _add(db, case, event)
    db.commit()

    assert client.get(f"/api/v1/cases/{case.id}").json()["cover"] == [
        {"url": "https://media.example.com/proof.jpg", "kind": "image", "role": "proof"},
        {"url": "https://media.example.com/clip.mp4", "kind": "video", "role": "source"},
    ]


def test_a_tile_off_a_proof_image_says_so(db, owner):
    """A clip item tiles on its proof image and the tile names the role.

    Proof images have no display derivatives (``services/storage.upload_proof_image``), so the role tells a client to read the original, not a ``_thumb`` that was never written (403)."""
    case = _make_case(db, owner=owner)
    event = _make_event(db, author=owner, occurred_date=date(2026, 3, 1))
    _add_media(db, event, "footage.mp4", kind="video")
    _add_media(db, event, "inline.jpg", role="proof")
    _add(db, case, event)
    db.commit()

    (tile,) = client.get(f"/api/v1/cases/{case.id}").json()["cover"]
    assert tile["role"] == "proof"
    assert tile["url"] == "https://media.example.com/inline.jpg"


def test_a_tile_off_source_footage_says_source(db, owner):
    """An item tiling on its own picture carries ``source``, whose upload path writes the ``_hero`` / ``_thumb`` siblings."""
    case = _make_case(db, owner=owner)
    event = _make_event(db, author=owner, occurred_date=date(2026, 3, 1))
    _add_media(db, event, "shot.jpg")
    _add(db, case, event)
    db.commit()

    (tile,) = client.get(f"/api/v1/cases/{case.id}").json()["cover"]
    assert tile["role"] == "source"


def test_mosaic_drops_a_withheld_or_closed_item(db, owner):
    """The tiles read the shared predicate, so a taken-down or closed row leaves the card with no membership write."""
    case = _make_case(db, owner=owner)
    hidden = _make_event(db, author=owner, occurred_date=date(2026, 3, 1), hidden=True)
    _add_media(db, hidden, "hidden.jpg")
    closed = _make_event(
        db,
        author=owner,
        status=STATUS_CLOSED,
        occurred_date=date(2026, 3, 2),
        before_closed_status=STATUS_REQUESTED,
    )
    _add_media(db, closed, "closed.jpg")
    shown = _make_event(db, author=owner, occurred_date=date(2026, 3, 3))
    _add_media(db, shown, "shown.jpg")
    for event in (hidden, closed, shown):
        _add(db, case, event)
    db.commit()

    assert _tile_urls(case) == ["https://media.example.com/shown.jpg"]


def _tag_names(payload: dict) -> list[str]:
    return [tag["name"] for tag in payload["tags"]]


def test_tags_are_the_union_of_the_items_tags(db, owner, make_tag):
    """Two items sharing a tag and carrying one more each yield three tags: the shared one once, ordered by name."""
    shared = make_tag("shared")
    only_first = make_tag("alpha")
    only_second = make_tag("beta")

    case = _make_case(db, owner=owner)
    first = _make_event(db, author=owner, occurred_date=date(2026, 3, 1))
    second = _make_event(db, author=owner, occurred_date=date(2026, 4, 1))
    first.tags = [shared, only_first]
    second.tags = [shared, only_second]
    _add(db, case, first)
    _add(db, case, second)
    db.commit()

    body = client.get(f"/api/v1/cases/{case.id}").json()
    assert _tag_names(body) == sorted([shared.name, only_first.name, only_second.name])
    assert set(body["tags"][0]) == {"id", "name"}


def test_tags_include_the_tags_of_the_items_sources(db, owner, make_tag):
    """An item's tags are its own and its sources': a tag on both counts once, and the
    union stays ordered by name."""
    on_event = make_tag("m-event")
    on_source = make_tag("a-source")
    on_both = make_tag("z-both")

    case = _make_case(db, owner=owner)
    event = _make_event(db, author=owner, occurred_date=date(2026, 3, 1))
    event.tags = [on_event, on_both]
    event.sources[0].tags = [on_source, on_both]
    _add(db, case, event)
    db.commit()

    body = client.get(f"/api/v1/cases/{case.id}").json()
    assert _tag_names(body) == [on_source.name, on_event.name, on_both.name]


def test_an_item_leaving_the_collectable_set_takes_its_tags_with_it(db, owner, make_tag):
    """The union uses the same predicate as the count, so closing or withholding an item drops its tags with no membership write."""
    kept = make_tag("kept")
    closed_only = make_tag("closedonly")
    hidden_only = make_tag("hiddenonly")

    case = _make_case(db, owner=owner)
    standing = _make_event(db, author=owner, occurred_date=date(2026, 3, 1))
    leaving = _make_event(db, author=owner, occurred_date=date(2026, 4, 1))
    withheld = _make_event(db, author=owner, occurred_date=date(2026, 5, 1))
    standing.tags = [kept]
    leaving.tags = [closed_only]
    withheld.tags = [hidden_only]
    for event in (standing, leaving, withheld):
        _add(db, case, event)
    db.commit()

    assert set(_tag_names(client.get(f"/api/v1/cases/{case.id}").json())) == {
        kept.name,
        closed_only.name,
        hidden_only.name,
    }

    leaving.status = STATUS_CLOSED
    leaving.closed_at = datetime.now(UTC)
    leaving.before_closed_status = STATUS_GEOLOCATED
    leaving.geolocated_at = None
    withheld.hidden_at = datetime.now(UTC)
    db.commit()

    body = client.get(f"/api/v1/cases/{case.id}").json()
    assert _tag_names(body) == [kept.name]
    assert body["event_count"] == 1


def test_a_case_holding_nothing_tagged_has_no_tags(db, owner):
    """An empty case and one whose items carry no tag both read ``[]``."""
    empty = _make_case(db, owner=owner, title="Empty")
    untagged = _make_case(db, owner=owner, title="Untagged")
    _add(db, untagged, _make_event(db, author=owner, occurred_date=date(2026, 3, 1)))

    assert client.get(f"/api/v1/cases/{empty.id}").json()["tags"] == []
    assert client.get(f"/api/v1/cases/{untagged.id}").json()["tags"] == []


def test_every_read_surface_carries_the_same_tags(db, owner, make_tag):
    """One read shape: the case page, search hit and profile list share a builder, so the tags cannot differ."""
    on_source = make_tag("satellite")
    free = make_tag("corridor")

    case = _make_case(db, owner=owner, title="Shelved")
    event = _make_event(db, author=owner, occurred_date=date(2026, 3, 1))
    event.tags = [free]
    event.sources[0].tags = [on_source]
    _add(db, case, event)
    db.commit()

    expected = [free.name, on_source.name]
    assert _tag_names(client.get(f"/api/v1/cases/{case.id}").json()) == expected

    hits = client.get(f"/api/v1/search?type=case&author={owner.username}").json()
    assert [_tag_names(hit) for hit in hits["hits"]] == [expected]

    listed = client.get(f"/api/v1/users/{owner.username}/cases").json()
    assert [_tag_names(item) for item in listed] == [expected]


def test_hard_deleting_the_owner_drops_the_cases_and_their_memberships(db, owner, admin_user):
    case = _make_case(db, owner=owner)
    event = _make_event(db, author=owner, occurred_date=date(2026, 5, 1))
    _add(db, case, event)
    client.cookies.clear()
    # Read the ids before the erasure (the session's copies of deleted rows cannot answer).
    case_id, owner_id = case.id, owner.id

    response = client.delete(
        f"/api/v1/admin/users/{owner_id}?hard=true", headers=login_as(client, admin_user)
    )
    assert response.status_code == 200

    db.expire_all()
    assert _reload_case(db, case_id) is None
    assert db.query(CaseEvent).filter(CaseEvent.case_id == case_id).count() == 0


def _members(db, case: Case) -> set[uuid.UUID]:
    db.expire_all()
    return {
        event_id
        for (event_id,) in db.query(CaseEvent.event_id).filter(CaseEvent.case_id == case.id)
    }


def _titled(db, event: Event, title: str) -> Event:
    event.title = title
    db.commit()
    return event


def _bulk(case: Case, body: dict, user: User):
    return client.post(f"/api/v1/cases/{case.id}/events", json=body, headers=login_as(client, user))


def test_bulk_add_by_ids_adds_and_counts_what_it_skips(db, owner):
    case = _make_case(db, owner=owner)
    fresh = [_make_event(db, author=owner) for _ in range(2)]
    present = _make_event(db, author=owner)
    _add(db, case, present)
    request = _make_event(db, author=owner, status=STATUS_REQUESTED)

    ids = [str(e.id) for e in (*fresh, present, request)]
    response = _bulk(case, {"event_ids": [*ids, ids[0]]}, owner)

    assert response.status_code == 200
    assert response.json() == {
        "added": 2,
        "skipped": {"already_in_case": 1, "not_collectable": 1},
    }
    assert _members(db, case) == {fresh[0].id, fresh[1].id, present.id}


def test_bulk_add_is_idempotent(db, owner):
    case = _make_case(db, owner=owner)
    events = [_make_event(db, author=owner) for _ in range(3)]
    body = {"event_ids": [str(e.id) for e in events]}

    assert _bulk(case, body, owner).json()["added"] == 3
    again = _bulk(case, body, owner).json()

    assert again == {"added": 0, "skipped": {"already_in_case": 3, "not_collectable": 0}}
    assert len(_members(db, case)) == 3


def test_bulk_add_by_match_shelves_the_callers_matching_events(db, owner, stranger):
    """A match resolves server-side: the caller's collectable Geolocations hits, nothing else."""
    token = f"bulk{uuid.uuid4().hex[:10]}"
    case = _make_case(db, owner=owner)
    mine = [
        _titled(db, _make_event(db, author=owner), f"Strike near {token}"),
        _titled(db, _make_event(db, author=owner), f"Convoy at {token}"),
        _titled(db, _make_event(db, author=owner, status=STATUS_DETECTED), f"{token} depot"),
    ]
    _titled(db, _make_event(db, author=owner), "Unrelated title")
    _titled(db, _make_event(db, author=owner, status=STATUS_REQUESTED), f"{token} ask")
    _titled(db, _make_event(db, author=stranger), f"Their {token}")
    match = {"q": token, "filters": {}}

    count = client.post(
        "/api/v1/cases/collectable-count", json=match, headers=login_as(client, owner)
    )
    assert count.status_code == 200
    assert count.json() == {"total": 3}

    response = _bulk(case, {"match": match}, owner)

    assert response.status_code == 200
    assert response.json() == {
        "added": 3,
        "skipped": {"already_in_case": 0, "not_collectable": 0},
    }
    assert _members(db, case) == {e.id for e in mine}


def test_bulk_add_by_match_reads_the_search_filters(db, owner):
    token = f"bulk{uuid.uuid4().hex[:10]}"
    case = _make_case(db, owner=owner)
    _titled(db, _make_event(db, author=owner), f"Strike near {token}")
    detected = _titled(db, _make_event(db, author=owner, status=STATUS_DETECTED), f"{token} depot")

    response = _bulk(case, {"match": {"q": token, "filters": {"status": ["detected"]}}}, owner)

    assert response.json()["added"] == 1
    assert _members(db, case) == {detected.id}


def test_bulk_add_by_an_empty_match_adds_nothing(db, owner):
    """No query and no filter is no search, as on ``GET /search``."""
    case = _make_case(db, owner=owner)
    _make_event(db, author=owner)

    response = _bulk(case, {"match": {}}, owner)

    assert response.json()["added"] == 0
    assert _members(db, case) == set()


def test_bulk_add_refuses_a_filter_value_outside_its_domain(db, owner):
    case = _make_case(db, owner=owner)
    for filters in ({"status": ["bogus"]}, {"author": "a%b"}, {"occurred_date_from": "nope"}):
        response = _bulk(case, {"match": {"q": "x", "filters": filters}}, owner)
        assert response.status_code == 422, filters


@pytest.mark.parametrize("body", [{}, {"event_ids": [], "match": {"q": "x"}}])
def test_bulk_add_takes_exactly_one_mode(db, owner, body):
    case = _make_case(db, owner=owner)
    assert _bulk(case, body, owner).status_code == 422


def test_bulk_add_caps_the_ids(db, owner):
    case = _make_case(db, owner=owner)
    ids = [str(uuid.uuid4()) for _ in range(MAX_CREATE_EVENTS + 1)]

    response = _bulk(case, {"event_ids": ids}, owner)

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "too_many_events"


def test_bulk_add_caps_a_match(db, owner, monkeypatch):
    monkeypatch.setattr(cases_service, "MAX_CREATE_EVENTS", 1)
    token = f"bulk{uuid.uuid4().hex[:10]}"
    case = _make_case(db, owner=owner)
    for _ in range(2):
        _titled(db, _make_event(db, author=owner), f"Strike near {token}")

    response = _bulk(case, {"match": {"q": token}}, owner)

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "too_many_events"
    assert _members(db, case) == set()


def test_bulk_add_to_someone_elses_case_is_403(db, owner, stranger):
    case = _make_case(db, owner=owner)
    theirs = _make_event(db, author=stranger)

    response = _bulk(case, {"event_ids": [str(theirs.id)]}, stranger)

    assert response.status_code == 403
    assert _members(db, case) == set()


def test_bulk_add_with_a_foreign_event_is_403_and_writes_nothing(db, owner, stranger):
    case = _make_case(db, owner=owner)
    mine = _make_event(db, author=owner)
    theirs = _make_event(db, author=stranger)

    response = _bulk(case, {"event_ids": [str(mine.id), str(theirs.id)]}, owner)

    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "not_credited"
    assert _members(db, case) == set()


def test_bulk_add_with_an_unknown_event_is_404(db, owner):
    case = _make_case(db, owner=owner)

    response = _bulk(case, {"event_ids": [str(uuid.uuid4())]}, owner)

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "event_not_found"


def test_collectable_count_requires_auth():
    client.cookies.clear()
    assert client.post("/api/v1/cases/collectable-count", json={"q": "x"}).status_code == 401


def test_bulk_add_by_match_leaves_out_the_excluded_events(db, owner):
    token = f"bulk{uuid.uuid4().hex[:10]}"
    case = _make_case(db, owner=owner)
    kept, dropped = (
        _titled(db, _make_event(db, author=owner), f"Strike near {token} {n}") for n in range(2)
    )

    response = _bulk(
        case,
        {"match": {"q": token}, "exclude_event_ids": [str(dropped.id), str(dropped.id)]},
        owner,
    )

    assert response.status_code == 200
    assert response.json()["added"] == 1
    assert _members(db, case) == {kept.id}


def test_bulk_add_applies_the_exclusions_before_the_cap(db, owner, monkeypatch):
    monkeypatch.setattr(cases_service, "MAX_CREATE_EVENTS", 1)
    token = f"bulk{uuid.uuid4().hex[:10]}"
    case = _make_case(db, owner=owner)
    events = [_titled(db, _make_event(db, author=owner), f"Strike near {token}") for _ in range(2)]

    response = _bulk(case, {"match": {"q": token}, "exclude_event_ids": [str(events[0].id)]}, owner)

    assert response.status_code == 200
    assert _members(db, case) == {events[1].id}


def test_bulk_add_refuses_exclusions_beside_ids(db, owner):
    case = _make_case(db, owner=owner)
    event = _make_event(db, author=owner)

    response = _bulk(
        case,
        {"event_ids": [str(event.id)], "exclude_event_ids": [str(event.id)]},
        owner,
    )

    assert response.status_code == 422
    assert _members(db, case) == set()


def test_bulk_add_caps_the_exclusions(db, owner):
    case = _make_case(db, owner=owner)
    exclusions = [str(uuid.uuid4()) for _ in range(MAX_CREATE_EVENTS + 1)]

    response = _bulk(case, {"match": {"q": "x"}, "exclude_event_ids": exclusions}, owner)

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "too_many_events"


def test_collectable_events_pages_the_set_the_count_counts(db, owner, stranger):
    """Newest first through the Link cursor; only the caller's collectable matches."""
    token = f"bulk{uuid.uuid4().hex[:10]}"
    mine = [
        _titled(db, _make_event(db, author=owner), f"Strike near {token} {n}") for n in range(3)
    ]
    _titled(db, _make_event(db, author=owner, status=STATUS_REQUESTED), f"{token} ask")
    _titled(db, _make_event(db, author=stranger), f"Their {token}")
    headers = login_as(client, owner)
    match = {"q": token, "filters": {}}

    first = client.post("/api/v1/cases/collectable-events?limit=2", json=match, headers=headers)
    assert first.status_code == 200
    link = first.headers["link"]
    next_url = link[link.index("<") + 1 : link.index(">")]
    second = client.post(next_url, json=match, headers=headers)

    assert second.status_code == 200
    assert "link" not in second.headers
    listed = [row["id"] for row in first.json() + second.json()]
    newest_first = sorted(mine, key=lambda e: (e.created_at, e.id), reverse=True)
    assert listed == [str(e.id) for e in newest_first]
    count = client.post("/api/v1/cases/collectable-count", json=match, headers=headers)
    assert count.json()["total"] == len(listed)


def test_collectable_events_requires_auth():
    client.cookies.clear()
    response = client.post("/api/v1/cases/collectable-events", json={"q": "x"})
    assert response.status_code == 401


def test_profile_cases_page_by_cursor(db, owner):
    titles = [f"Shelf {n}" for n in range(3)]
    for title in titles:
        _add(db, _make_case(db, owner=owner, title=title), _make_event(db, author=owner))
    client.cookies.clear()
    path = f"/api/v1/users/{owner.username}/cases"

    first = client.get(path, params={"limit": 2})
    assert len(first.json()) == 2
    next_url = first.headers["link"].split(">")[0].lstrip("<")
    second = client.get(next_url)
    assert len(second.json()) == 1
    assert "link" not in second.headers
    assert {item["title"] for item in first.json() + second.json()} == set(titles)


def test_case_sources_attach_order_create_and_detach(db, owner, stranger):
    case = _make_case(db, owner=owner)
    event = _make_event(db, author=owner, occurred_date=date(2026, 5, 1))
    event_source_id = event.sources[0].id
    headers = login_as(client, owner)

    # Create a standalone collected source directly on the case.
    created_source = client.post(
        f"/api/v1/cases/{case.id}/sources",
        json={
            "source": {
                "title": "Standalone Telegram clip",
                "capture_device": "smartphone",
                "links": [{"url": "https://t.me/channel/101"}],
            },
            "position": 5,
        },
        headers=headers,
    )
    assert created_source.status_code == 201, created_source.text
    standalone_id = uuid.UUID(created_source.json()["id"])
    assert created_source.json()["title"] == "Standalone Telegram clip"
    assert created_source.json()["role"] is None

    # Attach an existing source at an earlier position so it sorts first.
    attached = client.post(
        f"/api/v1/cases/{case.id}/sources",
        json={"source_id": str(event_source_id), "position": 1},
        headers=headers,
    )
    assert attached.status_code == 201
    assert attached.json()["id"] == str(event_source_id)

    detail = client.get(f"/api/v1/cases/{case.id}", headers=headers).json()
    assert detail["source_count"] == 2
    assert [s["id"] for s in detail["sources"]] == [str(event_source_id), str(standalone_id)]

    # Stranger cannot attach or detach sources.
    client.cookies.clear()
    stranger_headers = login_as(client, stranger)
    assert (
        client.post(
            f"/api/v1/cases/{case.id}/sources",
            json={"source_id": str(event_source_id)},
            headers=stranger_headers,
        ).status_code
        == 403
    )
    assert (
        client.delete(
            f"/api/v1/cases/{case.id}/sources/{standalone_id}",
            headers=stranger_headers,
        ).status_code
        == 403
    )

    # Detaching the standalone source deletes the now-orphaned Source row.
    client.cookies.clear()
    headers = login_as(client, owner)
    assert (
        client.delete(
            f"/api/v1/cases/{case.id}/sources/{standalone_id}", headers=headers
        ).status_code
        == 204
    )
    # Idempotent repeat delete.
    assert (
        client.delete(
            f"/api/v1/cases/{case.id}/sources/{standalone_id}", headers=headers
        ).status_code
        == 204
    )

    db.expire_all()
    assert db.query(Source).filter(Source.id == standalone_id).first() is None
    assert db.query(CaseSource).filter(CaseSource.case_id == case.id).count() == 1


def test_shared_source_survives_event_detach_and_cleans_up_on_case_detach_or_delete(db, owner):
    """A source linked to both an event and a case survives event deletion, then is removed when
    its last case link goes."""
    from app.services.events.sources import delete_orphan_sources

    event = _make_event(db, author=owner, occurred_date=date(2026, 5, 1))
    shared_source_id = event.sources[0].id
    headers = login_as(client, owner)

    case_resp = client.post(
        "/api/v1/cases",
        json={
            "title": "Evidence locker",
            "description": _description("Holds a shared source."),
            "source_ids": [str(shared_source_id)],
        },
        headers=headers,
    )
    assert case_resp.status_code == 201
    case_id = uuid.UUID(case_resp.json()["id"])
    assert [s["id"] for s in case_resp.json()["sources"]] == [str(shared_source_id)]

    # Detach source from the event and invoke orphan cleanup: Source must survive via case_sources.
    db.query(EventSource).filter(EventSource.source_id == shared_source_id).delete()
    db.flush()
    delete_orphan_sources(db, [shared_source_id])
    db.commit()
    db.expire_all()
    assert db.query(Source).filter(Source.id == shared_source_id).first() is not None

    # Now delete the case: the source has no remaining event, site, or case links, so it is cleaned up.
    assert client.delete(f"/api/v1/cases/{case_id}", headers=headers).status_code == 204
    db.expire_all()
    assert db.query(Source).filter(Source.id == shared_source_id).first() is None


def test_deleting_case_preserves_source_still_linked_to_event(db, owner):
    event = _make_event(db, author=owner, occurred_date=date(2026, 5, 1))
    shared_source_id = event.sources[0].id
    headers = login_as(client, owner)

    case_resp = client.post(
        "/api/v1/cases",
        json={
            "title": "Temporary dossier",
            "description": _description("Links an event source."),
            "source_ids": [str(shared_source_id)],
        },
        headers=headers,
    )
    assert case_resp.status_code == 201
    case_id = uuid.UUID(case_resp.json()["id"])

    assert client.delete(f"/api/v1/cases/{case_id}", headers=headers).status_code == 204
    db.expire_all()
    assert db.query(Source).filter(Source.id == shared_source_id).first() is not None


def test_case_detail_and_osa_filter_out_moderated_event_and_site_sources(
    db, owner, stranger, admin_user
):
    """Moderating or soft-deleting an originating event, or hiding a site or removing its source,
    immediately removes that CaseSource from CaseDetail, profile counts, and OSA exports."""
    import io

    import osa
    from geoalchemy2.shape import from_shape
    from shapely.geometry import Polygon

    from app.models.site import Site, SiteContour

    event = _make_event(db, author=owner, occurred_date=date(2026, 5, 1))
    event_src_id = event.sources[0].id

    site = Site(owner_id=owner.id, name="Depot site", kind="airbase")
    db.add(site)
    db.flush()
    site_src = Source(
        site_id=site.id,
        author_id=owner.id,
        title="Satellite pass",
        capture_device="satellite",
        captured_at=datetime(2026, 5, 1, 10, 0, tzinfo=UTC),
    )
    site_src.links = [
        SourceLink(
            url="https://browser.dataspace.copernicus.eu/?zoom=14&lat=10&lng=30&datasetId=S2_L2A_CDAS"
        )
    ]
    db.add(site_src)
    db.flush()
    zone = Polygon([(30.0, 10.0), (30.1, 10.0), (30.1, 10.1), (30.0, 10.1), (30.0, 10.0)])
    db.add(
        SiteContour(
            site_id=site.id,
            source_id=site_src.id,
            author_id=owner.id,
            zone=from_shape(zone, srid=4326),
        )
    )
    standalone_src = Source(title="Case standalone lead")
    standalone_src.links = [SourceLink(url="https://example.com/standalone-lead")]
    db.add(standalone_src)
    db.flush()

    case = _make_case(db, owner=owner)
    _add(db, case, _make_event(db, author=owner, occurred_date=date(2026, 5, 2)))
    db.add_all(
        [
            CaseSource(case_id=case.id, source_id=event_src_id, position=0),
            CaseSource(case_id=case.id, source_id=site_src.id, position=1),
            CaseSource(case_id=case.id, source_id=standalone_src.id, position=2),
        ]
    )
    db.commit()

    site_src_id = site_src.id
    standalone_src_id = standalone_src.id

    # Baseline: all three sources visible in detail, profile list, and OSA export.
    client.cookies.clear()
    baseline = client.get(f"/api/v1/cases/{case.id}").json()
    assert baseline["source_count"] == 3
    assert [s["id"] for s in baseline["sources"]] == [
        str(event_src_id),
        str(site_src_id),
        str(standalone_src_id),
    ]

    # Hide the originating event: event source drops out for anonymous and owner, stays for admin.
    event.hidden_at = datetime.now(UTC)
    db.commit()

    anon_detail = client.get(f"/api/v1/cases/{case.id}").json()
    assert anon_detail["source_count"] == 2
    assert [s["id"] for s in anon_detail["sources"]] == [str(site_src_id), str(standalone_src_id)]

    owner_detail = client.get(f"/api/v1/cases/{case.id}", headers=login_as(client, owner)).json()
    assert owner_detail["source_count"] == 2
    assert [s["id"] for s in owner_detail["sources"]] == [str(site_src_id), str(standalone_src_id)]
    client.cookies.clear()

    profile_cases = client.get(f"/api/v1/users/{owner.username}/cases").json()
    assert profile_cases[0]["source_count"] == 2

    osa_json = client.get(f"/api/v1/cases/{case.id}/osa").json()
    osa.validate(osa_json)
    assert [ref["id"] for ref in osa_json["cases"][0]["sources"]] == [
        str(site_src_id),
        str(standalone_src_id),
    ]
    assert str(event_src_id) not in {s["id"] for s in osa_json["sources"]}

    osa_zip_resp = client.get(f"/api/v1/cases/{case.id}/osa?format=zip")
    assert osa_zip_resp.status_code == 200
    osa_zip_doc = osa.read_package(io.BytesIO(osa_zip_resp.content))
    assert str(event_src_id) not in {s["id"] for s in osa_zip_doc["sources"]}

    # Standalone source endpoint also refuses the moderated event source despite CaseSource link.
    assert client.get(f"/api/v1/sources/{event_src_id}/osa").status_code == 404
    assert (
        client.get(
            f"/api/v1/sources/{event_src_id}/osa", headers=login_as(client, owner)
        ).status_code
        == 404
    )
    client.cookies.clear()

    # Admin still sees withheld event source on the case, until soft-deleted.
    admin_detail = client.get(
        f"/api/v1/cases/{case.id}", headers=login_as(client, admin_user)
    ).json()
    assert str(event_src_id) in {s["id"] for s in admin_detail["sources"]}

    event.deleted_at = datetime.now(UTC)
    db.commit()
    admin_after_delete = client.get(
        f"/api/v1/cases/{case.id}", headers=login_as(client, admin_user)
    ).json()
    assert str(event_src_id) not in {s["id"] for s in admin_after_delete["sources"]}
    client.cookies.clear()

    # Hide the originating site: site source drops out for anonymous and owner.
    site.hidden_at = datetime.now(UTC)
    db.commit()
    after_site_hide = client.get(f"/api/v1/cases/{case.id}").json()
    assert after_site_hide["source_count"] == 1
    assert [s["id"] for s in after_site_hide["sources"]] == [str(standalone_src_id)]

    # Restore site, then mark its source removed: removed site source stays filtered out.
    site.hidden_at = None
    site_src.removed_at = datetime.now(UTC)
    db.commit()
    after_src_remove = client.get(f"/api/v1/cases/{case.id}").json()
    assert after_src_remove["source_count"] == 1
    assert [s["id"] for s in after_src_remove["sources"]] == [str(standalone_src_id)]
    assert (
        client.get(f"/api/v1/cases/{case.id}", headers=login_as(client, stranger)).json()[
            "source_count"
        ]
        == 1
    )
    client.cookies.clear()

    # Admin case reads also exclude soft-removed site sources (matching build_site_read),
    # while direct source OSA export with allow_removed_for_owner=True still succeeds.
    admin_headers = login_as(client, admin_user)
    admin_after_src_remove = client.get(f"/api/v1/cases/{case.id}", headers=admin_headers).json()
    assert admin_after_src_remove["source_count"] == 1
    assert [s["id"] for s in admin_after_src_remove["sources"]] == [str(standalone_src_id)]
    assert (
        client.get(f"/api/v1/sources/{site_src_id}/osa", headers=admin_headers).status_code == 200
    )
    client.cookies.clear()


def test_editing_event_source_copy_on_write_protects_shared_case_source(
    db, owner, stranger, conflict
):
    """Editing an event's source must not silently overwrite a Source row shared by a CaseSource."""
    from tests.events._helpers import filed_source, staged_proof

    sources = filed_source(owner, "https://example.com/original-video")
    sources[0]["title"] = "Original title"
    proof = staged_proof(owner)
    created_resp = client.post(
        "/api/v1/events",
        json={
            "title": "Shared source event",
            "lat": 48.5,
            "lng": 37.8,
            "occurred_date": "2026-05-01",
            "sources": sources,
            "proof": proof,
            "conflict_ids": [str(conflict.id)],
        },
        headers=login_as(client, owner),
    )
    assert created_resp.status_code == 201, created_resp.text
    event_body = created_resp.json()
    event_id = event_body["id"]
    orig_source = event_body["sources"][0]
    orig_source_id = orig_source["id"]
    orig_media_id = orig_source["media"]["id"]
    orig_media_url = orig_source["media"]["storage_url"]
    client.cookies.clear()

    # Seed passive OSA 0.5.0 fields and an osa_id on the shared source to verify fork preservation.
    orig_osa_id = uuid.uuid4()
    orig_extensions = {
        "azimut:verified": True,
        "_osa": {
            "license": "CC-BY-4.0",
            "publisher": {"name": "Field Desk", "platform": "telegram"},
        },
    }
    orig_row = db.query(Source).filter(Source.id == uuid.UUID(orig_source_id)).one()
    orig_row.osa_id = orig_osa_id
    orig_row.osa_extensions = orig_extensions
    db.commit()

    # Owner attaches their own event's source to their own case (shared directly).
    owner_case = _make_case(db, owner=owner, title="Owner case")
    attach_resp = client.post(
        f"/api/v1/cases/{owner_case.id}/sources",
        json={"source_id": orig_source_id},
        headers=login_as(client, owner),
    )
    assert attach_resp.status_code == 201, attach_resp.text
    assert attach_resp.json()["id"] == orig_source_id
    client.cookies.clear()

    # Stranger attaching the same source receives their own standalone copy instead of sharing.
    stranger_case = _make_case(db, owner=stranger, title="Stranger case")
    stranger_attach = client.post(
        f"/api/v1/cases/{stranger_case.id}/sources",
        json={"source_id": orig_source_id},
        headers=login_as(client, stranger),
    )
    assert stranger_attach.status_code == 201, stranger_attach.text
    stranger_copy_id = stranger_attach.json()["id"]
    assert stranger_copy_id != orig_source_id
    assert stranger_attach.json()["media"]["storage_url"] == orig_media_url
    client.cookies.clear()

    # 1) Editing only the event's title leaves the shared source ID and row untouched.
    owner_headers = login_as(client, owner)
    unchanged_src_edit = client.post(
        f"/api/v1/events/{event_id}/versions",
        json={
            "title": "Renamed event only",
            "lat": 48.5,
            "lng": 37.8,
            "occurred_date": "2026-05-01",
            "version_no": 1,
            "conflict_ids": [str(conflict.id)],
            "sources": [
                {
                    "id": orig_source_id,
                    "title": "Original title",
                    "role": orig_source["role"],
                    "capture_device": orig_source["capture_device"],
                    "media_id": orig_media_id,
                    "links": [
                        {
                            "url": orig_source["links"][0]["url"],
                            "posted_at": orig_source["links"][0]["posted_at"],
                            "posted_at_precision": orig_source["links"][0]["posted_at_precision"],
                        }
                    ],
                }
            ],
        },
        headers=owner_headers,
    )
    assert unchanged_src_edit.status_code == 200, unchanged_src_edit.text
    assert unchanged_src_edit.json()["sources"][0]["id"] == orig_source_id

    # 2) Modifying the source's title and URL forks a new Source row for the event, leaving the
    #    owner's CaseSource pointing at the untouched original Source and Media rows.
    edited_src_resp = client.post(
        f"/api/v1/events/{event_id}/versions",
        json={
            "title": "Renamed event only",
            "lat": 48.5,
            "lng": 37.8,
            "occurred_date": "2026-05-01",
            "version_no": 2,
            "conflict_ids": [str(conflict.id)],
            "sources": [
                {
                    "id": orig_source_id,
                    "title": "Edited title on event",
                    "role": orig_source["role"],
                    "capture_device": orig_source["capture_device"],
                    "media_id": orig_media_id,
                    "links": [{"url": "https://example.com/updated-video"}],
                }
            ],
        },
        headers=owner_headers,
    )
    assert edited_src_resp.status_code == 200, edited_src_resp.text
    forked_source = edited_src_resp.json()["sources"][0]
    assert forked_source["id"] != orig_source_id
    assert forked_source["title"] == "Edited title on event"
    assert [link["url"] for link in forked_source["links"]] == ["https://example.com/updated-video"]
    assert forked_source["media"]["storage_url"] == orig_media_url

    db.expire_all()
    forked_row = db.query(Source).filter(Source.id == uuid.UUID(forked_source["id"])).one()
    reloaded_orig = db.query(Source).filter(Source.id == uuid.UUID(orig_source_id)).one()
    stranger_copy_row = db.query(Source).filter(Source.id == uuid.UUID(stranger_copy_id)).one()
    assert forked_row.osa_extensions == orig_extensions
    assert forked_row.osa_id is None
    assert reloaded_orig.osa_id == orig_osa_id
    assert reloaded_orig.osa_extensions == orig_extensions
    assert stranger_copy_row.owner_id == stranger.id
    assert stranger_copy_row.is_standalone is True
    assert stranger_copy_row.copied_from_source_id == uuid.UUID(orig_source_id)

    client.cookies.clear()
    case_detail = client.get(f"/api/v1/cases/{owner_case.id}").json()
    assert len(case_detail["sources"]) == 1
    preserved = case_detail["sources"][0]
    assert preserved["id"] == orig_source_id
    assert preserved["title"] == "Original title"
    assert [link["url"] for link in preserved["links"]] == ["https://example.com/original-video"]
    assert preserved["media"]["id"] == orig_media_id
    assert preserved["media"]["storage_url"] == orig_media_url


def test_hard_deleting_event_cascades_shared_case_source_and_sweeps_media(
    db, owner, stranger, admin_user, conflict
):
    """Hard-deleting an event or user purges their event sources even when attached to their own
    case, while cross-owner case attachments stay isolated as the other analyst's own copies."""
    from tests._fixtures import storage_key, stored_path
    from tests.events._helpers import filed_source, staged_proof

    sources = filed_source(owner, "https://example.com/gdpr-clip")
    proof = staged_proof(owner)
    created_resp = client.post(
        "/api/v1/events",
        json={
            "title": "Event slated for hard delete",
            "lat": 48.5,
            "lng": 37.8,
            "occurred_date": "2026-05-01",
            "sources": sources,
            "proof": proof,
            "conflict_ids": [str(conflict.id)],
        },
        headers=login_as(client, owner),
    )
    assert created_resp.status_code == 201, created_resp.text
    event_body = created_resp.json()
    event_id = event_body["id"]
    source_id = uuid.UUID(event_body["sources"][0]["id"])
    media_id = uuid.UUID(event_body["sources"][0]["media"]["id"])
    media_key = storage_key(event_body["sources"][0]["media"]["storage_url"])
    assert stored_path(media_key).exists()
    client.cookies.clear()

    # Owner attaches the event's source directly to their own case.
    owner_case = _make_case(db, owner=owner, title="Owner collection")
    attach_resp = client.post(
        f"/api/v1/cases/{owner_case.id}/sources",
        json={"source_id": str(source_id)},
        headers=login_as(client, owner),
    )
    assert attach_resp.status_code == 201, attach_resp.text
    assert attach_resp.json()["id"] == str(source_id)
    client.cookies.clear()

    # Hide first (typical moderation flow), then hard-delete the event.
    admin_headers = login_as(client, admin_user)
    assert (
        client.patch(
            f"/api/v1/admin/events/{event_id}/moderation",
            json={"hidden": True},
            headers=admin_headers,
        ).status_code
        == 200
    )
    hard_del = client.delete(f"/api/v1/admin/events/{event_id}?hard=true", headers=admin_headers)
    assert hard_del.status_code == 200, hard_del.text
    client.cookies.clear()

    # The source, its media row, its case link, and its stored file are all gone.
    db.expire_all()
    assert db.query(Source).filter(Source.id == source_id).first() is None
    assert db.query(Media).filter(Media.id == media_id).first() is None
    assert (
        db.query(CaseSource)
        .filter(CaseSource.case_id == owner_case.id, CaseSource.source_id == source_id)
        .first()
        is None
    )
    assert not stored_path(media_key).exists()

    public_case = client.get(f"/api/v1/cases/{owner_case.id}").json()
    assert public_case["source_count"] == 0
    assert public_case["sources"] == []
    assert client.get(f"/api/v1/sources/{source_id}/osa").status_code == 404

    # Hard-deleting a user purges their own event sources and cases, while sparing a stranger's
    # standalone source and any copy the stranger made under their own ownership.
    stranger_case = _make_case(db, owner=stranger, title="Public collection")
    stranger_headers = login_as(client, stranger)
    standalone_resp = client.post(
        f"/api/v1/cases/{stranger_case.id}/sources",
        json={
            "source": {
                "title": "Stranger standalone lead",
                "links": [{"url": "https://example.com/stranger-lead"}],
            }
        },
        headers=stranger_headers,
    )
    assert standalone_resp.status_code == 201, standalone_resp.text
    stranger_standalone_id = uuid.UUID(standalone_resp.json()["id"])
    client.cookies.clear()

    owner_headers = login_as(client, owner)
    owner_copy_resp = client.post(
        f"/api/v1/cases/{owner_case.id}/sources",
        json={"source_id": str(stranger_standalone_id)},
        headers=owner_headers,
    )
    assert owner_copy_resp.status_code == 201
    assert owner_copy_resp.json()["id"] != str(stranger_standalone_id)
    second_sources = filed_source(owner, "https://example.com/owner-second-clip")
    second_proof = staged_proof(owner)
    second_event_resp = client.post(
        "/api/v1/events",
        json={
            "title": "Owner second event",
            "lat": 48.5,
            "lng": 37.8,
            "occurred_date": "2026-05-02",
            "sources": second_sources,
            "proof": second_proof,
            "conflict_ids": [str(conflict.id)],
        },
        headers=login_as(client, owner),
    )
    assert second_event_resp.status_code == 201, second_event_resp.text
    owner_event_source_id = uuid.UUID(second_event_resp.json()["sources"][0]["id"])
    owner_media_key = storage_key(second_event_resp.json()["sources"][0]["media"]["storage_url"])
    assert stored_path(owner_media_key).exists()
    client.cookies.clear()

    assert (
        client.post(
            f"/api/v1/cases/{owner_case.id}/sources",
            json={"source_id": str(owner_event_source_id)},
            headers=login_as(client, owner),
        ).status_code
        == 201
    )
    client.cookies.clear()

    user_hard_del = client.delete(
        f"/api/v1/admin/users/{owner.id}?hard=true", headers=login_as(client, admin_user)
    )
    assert user_hard_del.status_code == 200, user_hard_del.text
    client.cookies.clear()

    db.expire_all()
    assert db.query(Source).filter(Source.id == owner_event_source_id).first() is None
    assert not stored_path(owner_media_key).exists()
    assert db.query(Source).filter(Source.id == stranger_standalone_id).first() is not None
    after_user_del = client.get(f"/api/v1/cases/{stranger_case.id}").json()
    assert after_user_del["source_count"] == 1
    assert [s["id"] for s in after_user_del["sources"]] == [str(stranger_standalone_id)]


def test_case_create_and_patch_enforce_single_owner_source_reuse(db, owner, stranger):
    """POST /cases and PATCH /cases/{id} attach own sources directly, copy others' sources onto
    new standalone rows reusing stored media, preserve existing attachments, and reject private or
    site sources."""
    import io

    from geoalchemy2.shape import from_shape
    from shapely.geometry import Polygon

    from app.models.event import STATUS_DETECTED
    from app.models.site import Site, SiteContour
    from tests._fixtures import TINY_JPEG

    upload = client.post(
        "/api/v1/uploads",
        files={"file": ("clip.jpg", io.BytesIO(TINY_JPEG), "image/jpeg")},
        headers=login_as(client, stranger),
    )
    assert upload.status_code == 201
    stranger_src = client.post(
        "/api/v1/sources",
        json={
            "title": "Stranger standalone",
            "capture_device": "drone",
            "links": [{"url": "https://t.me/stranger/42"}],
            "upload_id": upload.json()[0]["id"],
        },
        headers=login_as(client, stranger),
    )
    assert stranger_src.status_code == 201
    stranger_src_id = stranger_src.json()["id"]
    stranger_media_url = stranger_src.json()["media"]["storage_url"]
    client.cookies.clear()

    own_src = client.post(
        "/api/v1/sources",
        json={"title": "Own standalone", "links": [{"url": "https://t.me/owner/1"}]},
        headers=login_as(client, owner),
    )
    assert own_src.status_code == 201
    own_src_id = own_src.json()["id"]
    client.cookies.clear()

    # Private draft event source and site source cannot be attached.
    private_ev = _make_event(
        db, author=stranger, occurred_date=date(2026, 5, 1), status=STATUS_DETECTED
    )
    private_src_id = private_ev.sources[0].id
    site = Site(owner_id=owner.id, name="Airfield", kind="airbase")
    db.add(site)
    db.flush()
    site_src = Source(
        site_id=site.id,
        author_id=owner.id,
        title="Sat pass",
        capture_device="satellite",
        captured_at=datetime(2026, 5, 1, tzinfo=UTC),
        links=[SourceLink(url="https://example.com/sat")],
    )
    db.add(site_src)
    db.flush()
    sq = Polygon([(30.0, 10.0), (30.1, 10.0), (30.1, 10.1), (30.0, 10.1)])
    db.add(SiteContour(site_id=site.id, source_id=site_src.id, zone=from_shape(sq, srid=4326)))
    hidden_src = Source(
        owner_id=stranger.id,
        is_standalone=True,
        hidden_at=datetime.now(UTC),
        title="Hidden",
        links=[SourceLink(url="https://example.com/hidden")],
    )
    db.add(hidden_src)
    db.commit()

    owner_headers = login_as(client, owner)
    for bad_id in (private_src_id, site_src.id, hidden_src.id):
        refused = client.post(
            "/api/v1/cases",
            json={
                "title": "Bad case",
                "description": _description("Should fail."),
                "source_ids": [str(bad_id)],
            },
            headers=owner_headers,
        )
        assert refused.status_code == 400
        assert refused.json()["detail"]["code"] == "source_not_found"

    # Create case with own source + stranger's source.
    created = client.post(
        "/api/v1/cases",
        json={
            "title": "Mixed case",
            "description": _description("Own and copied sources."),
            "source_ids": [own_src_id, stranger_src_id],
        },
        headers=owner_headers,
    )
    assert created.status_code == 201, created.text
    case_body = created.json()
    assert len(case_body["sources"]) == 2
    assert case_body["sources"][0]["id"] == own_src_id
    copied_src = case_body["sources"][1]
    assert copied_src["id"] != stranger_src_id
    assert copied_src["title"] == "Stranger standalone"
    assert copied_src["media"]["storage_url"] == stranger_media_url

    db.expire_all()
    copied_row = db.get(Source, uuid.UUID(copied_src["id"]))
    assert copied_row is not None
    assert copied_row.owner_id == owner.id
    assert copied_row.is_standalone is True
    assert copied_row.copied_from_source_id == uuid.UUID(stranger_src_id)

    # PATCH preserving already-attached copied source does not re-copy, and can add another source.
    stranger_src_2 = client.post(
        "/api/v1/sources",
        json={"title": "Second stranger", "links": [{"url": "https://t.me/stranger/43"}]},
        headers=login_as(client, stranger),
    ).json()
    client.cookies.clear()
    owner_headers = login_as(client, owner)
    patched = client.patch(
        f"/api/v1/cases/{case_body['id']}",
        json={
            "title": "Mixed case updated",
            "description": _description("Updated sources."),
            "source_ids": [copied_src["id"], stranger_src_2["id"]],
        },
        headers=owner_headers,
    )
    assert patched.status_code == 200, patched.text
    updated_sources = patched.json()["sources"]
    assert len(updated_sources) == 2
    assert updated_sources[0]["id"] == copied_src["id"]
    assert updated_sources[1]["id"] != stranger_src_2["id"]
    assert updated_sources[1]["title"] == "Second stranger"

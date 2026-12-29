"""``POST /reports`` against an event (open to anonymous viewers) and the takedown it can lead to.

A withheld event drops off every public read, except the admin detail read.
"""

from __future__ import annotations

import uuid

import pytest

from app.config import settings
from app.models.content_report import ContentReport
from app.models.follow import Follow
from app.services import email
from tests._fixtures import make_event
from tests.conftest import login_as
from tests.events._helpers import WORLD_BBOX, client

_TAKEDOWN_FIELDS = {
    "details": "Hosting this footage is unlawful.",
    "reporter_name": "Jane Doe",
    "reporter_email": "Jane.Doe@example.org",
    "good_faith_confirmed": True,
}


@pytest.fixture
def notify_address(monkeypatch):
    """Point the report notification at an address (unset is the shipped default)."""
    address = "contact@vidit.app"
    monkeypatch.setattr(settings, "report_notify_email", address)
    return address


def test_anonymous_report_is_accepted(db, author, sent_emails):
    geo = make_event(db, author=author)
    response = client.post(
        "/api/v1/reports",
        json={
            "kind": "event",
            "target_id": str(geo.id),
            "reason": "illegal_content",
            **_TAKEDOWN_FIELDS,
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["event_id"] == str(geo.id)
    assert body["reason"] == "illegal_content"
    assert body["reporter_name"] == "Jane Doe"
    assert body["reporter_email"] == "jane.doe@example.org"
    assert body["good_faith_confirmed"] is True
    # No account behind it, and no verdict yet.
    assert body["reporter_id"] is None
    assert body["resolved_at"] is None
    assert body["resolution"] is None

    db.expire_all()
    row = db.query(ContentReport).filter(ContentReport.id == body["id"]).one()
    assert row.details == "Hosting this footage is unlawful."
    assert row.reporter_name == "Jane Doe"
    assert row.reporter_email == "jane.doe@example.org"
    assert row.good_faith_confirmed is True

    # Receipt email is sent to the reporter even when operator notifications are unset.
    assert len(sent_emails) == 1
    assert sent_emails[0].to == "jane.doe@example.org"
    assert body["id"] in sent_emails[0].text
    assert f"{settings.frontend_url}/events/{geo.id}" in sent_emails[0].text


def test_anonymous_csam_report_omits_contact_details(db, author, sent_emails, notify_address):
    geo = make_event(db, author=author)
    response = client.post(
        "/api/v1/reports",
        json={
            "kind": "event",
            "target_id": str(geo.id),
            "reason": "illegal_content",
            "details": "Suspected child sexual abuse material.",
            "good_faith_confirmed": True,
            "anonymous_csam": True,
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["reporter_name"] is None
    assert body["reporter_email"] is None
    assert body["good_faith_confirmed"] is True

    # Operator gets the alert with the CSAM marker; no receipt is sent.
    assert len(sent_emails) == 1
    assert sent_emails[0].to == notify_address
    assert "CSAM exception" in sent_emails[0].text


def test_authenticated_report_records_the_reporter(db, author, second_user):
    geo = make_event(db, author=author)
    response = client.post(
        "/api/v1/reports",
        json={"kind": "event", "target_id": str(geo.id), "reason": "graphic_not_flagged"},
        headers=login_as(client, second_user),
    )
    assert response.status_code == 201, response.text
    assert response.json()["reporter_id"] == str(second_user.id)
    assert response.json()["details"] is None


def test_report_rejects_an_unknown_reason(db, author):
    geo = make_event(db, author=author)
    response = client.post(
        "/api/v1/reports",
        json={"kind": "event", "target_id": str(geo.id), "reason": "i-just-dont-like-it"},
    )
    assert response.status_code == 422


def test_report_rejects_over_long_details(db, author):
    geo = make_event(db, author=author)
    response = client.post(
        "/api/v1/reports",
        json={
            "kind": "event",
            "target_id": str(geo.id),
            "reason": "other",
            **_TAKEDOWN_FIELDS,
            "details": "x" * 2001,
        },
    )
    assert response.status_code == 422


def test_report_404_for_unknown_event(author):
    response = client.post(
        "/api/v1/reports",
        json={
            "kind": "event",
            "target_id": str(uuid.uuid4()),
            "reason": "other",
            **_TAKEDOWN_FIELDS,
        },
    )
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "event_not_found"


def test_report_404_for_hidden_event(db, author):
    """A withheld event answers 404 to a reporter, like an id that never existed."""
    geo = make_event(db, author=author, hidden=True)
    response = client.post(
        "/api/v1/reports",
        json={"kind": "event", "target_id": str(geo.id), "reason": "other", **_TAKEDOWN_FIELDS},
    )
    assert response.status_code == 404


def test_notification_carries_the_report_for_an_anonymous_reporter(
    db, author, sent_emails, notify_address
):
    geo = make_event(db, author=author, title="Shelling on Market Street")
    response = client.post(
        "/api/v1/reports",
        json={
            "kind": "event",
            "target_id": str(geo.id),
            "reason": "illegal_content",
            **_TAKEDOWN_FIELDS,
            "details": "This footage is unlawful to host.",
        },
    )
    assert response.status_code == 201, response.text

    assert len(sent_emails) == 2, "expected operator notification and reporter receipt"
    admin_msg, receipt_msg = sent_emails
    assert admin_msg.to == notify_address
    assert "illegal_content" in admin_msg.subject
    text = admin_msg.text
    assert str(geo.id) in text
    assert "Shelling on Market Street" in text
    assert "illegal_content" in text
    assert "This footage is unlawful to host." in text
    assert "Jane Doe" in text
    assert "jane.doe@example.org" in text
    assert "Good-faith declaration: confirmed" in text
    # No account behind the report, so the operator is told so in as many words.
    assert "anonymous" in text
    assert response.json()["created_at"][:10] in text
    # Both ways in: the queue that resolves it, and the event it is about.
    assert f"{settings.frontend_url}/admin" in text
    assert f"{settings.frontend_url}/events/{geo.id}" in text

    assert receipt_msg.to == "jane.doe@example.org"
    assert "Shelling on Market Street" in receipt_msg.text


def test_notification_names_a_signed_in_reporter(
    db, author, second_user, sent_emails, notify_address
):
    geo = make_event(db, author=author)
    response = client.post(
        "/api/v1/reports",
        json={"kind": "event", "target_id": str(geo.id), "reason": "graphic_not_flagged"},
        headers=login_as(client, second_user),
    )
    assert response.status_code == 201, response.text

    assert len(sent_emails) == 1
    text = sent_emails[0].text
    assert second_user.username in text
    assert "anonymous" not in text
    # An absent ``details`` leaves the block out rather than printing "None".
    assert "None" not in text


def test_no_notification_when_no_address_is_configured(db, author, sent_emails, monkeypatch):
    """The shipped default sends nothing to operators, and the row is still written and queued."""
    monkeypatch.setattr(settings, "report_notify_email", None)
    geo = make_event(db, author=author)

    response = client.post(
        "/api/v1/reports",
        json={"kind": "event", "target_id": str(geo.id), "reason": "graphic_not_flagged"},
    )
    assert response.status_code == 201, response.text
    assert sent_emails == []

    db.expire_all()
    assert db.query(ContentReport).filter(ContentReport.id == response.json()["id"]).one()


def test_report_survives_a_notification_send_failure(db, author, monkeypatch, notify_address):
    """The report is committed before the mail goes out, so a provider outage never loses it."""

    def _boom(_message: email.Email) -> None:
        raise email.EmailSendError("simulated outage")

    monkeypatch.setattr(email, "send", _boom)
    geo = make_event(db, author=author)

    response = client.post(
        "/api/v1/reports",
        json={"kind": "event", "target_id": str(geo.id), "reason": "copyright", **_TAKEDOWN_FIELDS},
    )
    assert response.status_code == 201, response.text

    db.expire_all()
    stored = db.query(ContentReport).filter(ContentReport.id == response.json()["id"]).one()
    assert stored.reason == "copyright"


def test_hidden_event_absent_from_list_and_points(db, author):
    visible = make_event(db, author=author)
    hidden = make_event(db, author=author, hidden=True)

    listing = client.get("/api/v1/events")
    assert listing.status_code == 200
    ids = {row["id"] for row in listing.json()}
    assert str(visible.id) in ids
    assert str(hidden.id) not in ids

    points = client.get(f"/api/v1/events/points?bbox={WORLD_BBOX}")
    assert points.status_code == 200
    # The map payload is compact tuples, id first.
    point_ids = {row[0] for row in points.json()}
    assert str(visible.id) in point_ids
    assert str(hidden.id) not in point_ids


def test_hidden_event_absent_from_search(db, author):
    token = f"takedownprobe{uuid.uuid4().hex[:8]}"
    visible = make_event(db, author=author, title=f"Visible {token} convoy")
    hidden = make_event(db, author=author, title=f"Withheld {token} convoy", hidden=True)

    response = client.get(f"/api/v1/search?q={token}")
    assert response.status_code == 200
    ids = {hit["id"] for hit in response.json()["hits"]}
    assert str(visible.id) in ids
    assert str(hidden.id) not in ids


def test_hidden_event_detail_is_404_for_everyone_but_an_admin(db, author, second_user, admin_user):
    """The owner loses the detail read too; an admin keeps it to judge the report."""
    hidden = make_event(db, author=author, hidden=True)

    assert client.get(f"/api/v1/events/{hidden.id}").status_code == 404

    assert (
        client.get(f"/api/v1/events/{hidden.id}", headers=login_as(client, second_user)).status_code
        == 404
    )
    assert (
        client.get(f"/api/v1/events/{hidden.id}", headers=login_as(client, author)).status_code
        == 404
    )

    admin_read = client.get(f"/api/v1/events/{hidden.id}", headers=login_as(client, admin_user))
    assert admin_read.status_code == 200
    assert admin_read.json()["id"] == str(hidden.id)


def test_hidden_event_absent_from_the_profile_feed_and_count(db, author):
    visible = make_event(db, author=author)
    hidden = make_event(db, author=author, hidden=True)

    feed = client.get(f"/api/v1/events?author={author.username}&status=geolocated")
    assert feed.status_code == 200
    ids = {row["id"] for row in feed.json()}
    assert str(visible.id) in ids
    assert str(hidden.id) not in ids

    stats = client.get(f"/api/v1/users/{author.username}/stats")
    assert stats.json()["geolocated_count"] == 1


def test_hidden_event_absent_from_the_follow_feed(db, author, second_user):
    visible = make_event(db, author=author)
    hidden = make_event(db, author=author, hidden=True)
    db.add(Follow(follower_id=second_user.id, followed_id=author.id))
    db.commit()

    response = client.get("/api/v1/feed", headers=login_as(client, second_user))
    assert response.status_code == 200
    ids = {row["id"] for row in response.json()}
    assert str(visible.id) in ids
    assert str(hidden.id) not in ids


def test_hidden_event_is_frozen_for_its_owner(db, author):
    """Every ``/{id}`` verb shares one helper: a withheld event cannot be closed or investigated."""
    hidden = make_event(db, author=author, hidden=True)
    headers = login_as(client, author)

    close = client.post(
        f"/api/v1/events/{hidden.id}/close",
        json={"close_reason": "changed my mind"},
        headers=headers,
    )
    assert close.status_code == 404


@pytest.mark.parametrize(
    "body",
    [
        {"kind": "user", "target_id": str(uuid.uuid4()), "reason": "other"},
        {"kind": "event", "reason": "other"},
        {"kind": "event", "target_id": "not-a-uuid", "reason": "other"},
        {
            "kind": "event",
            "target_id": str(uuid.uuid4()),
            "reason": "other",
            "details": "   \t\n  ",
        },
        {
            "kind": "event",
            "target_id": str(uuid.uuid4()),
            "reason": "other",
            "unexpected_field": 1,
        },
        # Takedown reports require details (min 10 chars), contact details, and good-faith confirmation.
        {
            "kind": "event",
            "target_id": str(uuid.uuid4()),
            "reason": "illegal_content",
            "reporter_name": "Jane Doe",
            "reporter_email": "jane@example.org",
            "good_faith_confirmed": True,
        },
        {
            "kind": "event",
            "target_id": str(uuid.uuid4()),
            "reason": "illegal_content",
            "details": "too short",
            "reporter_name": "Jane Doe",
            "reporter_email": "jane@example.org",
            "good_faith_confirmed": True,
        },
        {
            "kind": "event",
            "target_id": str(uuid.uuid4()),
            "reason": "copyright",
            "details": "This clip belongs to our newsroom.",
            "reporter_name": "Jane Doe",
            "reporter_email": "jane@example.org",
            "good_faith_confirmed": False,
        },
        {
            "kind": "event",
            "target_id": str(uuid.uuid4()),
            "reason": "privacy",
            "details": "This clip reveals a home address.",
            "good_faith_confirmed": True,
        },
        {
            "kind": "event",
            "target_id": str(uuid.uuid4()),
            "reason": "copyright",
            "details": "Anonymous CSAM flag is rejected outside illegal_content.",
            "good_faith_confirmed": True,
            "anonymous_csam": True,
        },
        {
            "kind": "event",
            "target_id": str(uuid.uuid4()),
            "reason": "illegal_content",
            "details": "Invalid email address is rejected.",
            "reporter_name": "Jane Doe",
            "reporter_email": "not-an-email",
            "good_faith_confirmed": True,
        },
    ],
)
def test_report_rejects_an_unknown_kind_or_a_missing_target(body):
    assert client.post("/api/v1/reports", json=body).status_code == 422

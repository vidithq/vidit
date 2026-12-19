"""`POST /events/import-from-tweet`: the paste creates a detection of your own post.

Pins the entry: own-post check, outcome payload, re-import upsert, error mapping.
X is mocked at the transport (``httpx.Client`` swapped for a ``MockTransport``).
The grammar is pinned by ``tests/ingest_contract``.
"""

from __future__ import annotations

import uuid

import httpx
import pytest

from app.models.event import STATUS_DRAFT, Event
from app.services.tweet_ingest import REFUSAL_MESSAGES, WARNING_MESSAGES
from app.services.tweet_ingest.x_post import _cache_clear
from tests._fixtures import (
    NOT_AUTHORIZED_PROBLEM,
    mock_http_client_factory,
    with_quoted_posts,
    x_api_problem,
    x_api_response,
)
from tests.conftest import login_as
from tests.events._helpers import client

HANDLE = f"paste{uuid.uuid4().hex[:8]}"

COORD_ID = "1940000000000000001"
NO_COORD_ID = "1940000000000000002"
MULTI_COORD_ID = "1940000000000000003"
OTHER_AUTHOR_ID = "1940000000000000004"
TOMBSTONE_ID = "1940000000000000005"
BUSY_ID = "1940000000000000006"
DRIFT_ID = "1940000000000000007"
OTHER_AUTHOR_REPLY_ID = "1940000000000000008"
OTHER_AUTHOR_PARENT_ID = "1940000000000000009"
SOURCED_ID = "1940000000000000010"
_TIKTOK = "https://www.tiktok.com/@war/video/7"

BODIES: dict[str, dict] = {
    COORD_ID: {
        "id_str": COORD_ID,
        "created_at": "2026-04-02T10:00:00.000Z",
        "user": {"screen_name": HANDLE},
        "text": "Strike on the depot\n48.123456, 37.654321",
    },
    NO_COORD_ID: {
        "id_str": NO_COORD_ID,
        "created_at": "2026-04-02T11:00:00.000Z",
        "user": {"screen_name": HANDLE},
        "text": "No coordinate here, just a thought",
    },
    MULTI_COORD_ID: {
        "id_str": MULTI_COORD_ID,
        "created_at": "2026-04-02T12:00:00.000Z",
        "user": {"screen_name": HANDLE},
        "text": "Two impacts\n48.123456, 37.654321\n49.223456, 38.754321",
    },
    # A TikTok link whose embed serves nothing: stored link-only, no date, no footage.
    SOURCED_ID: {
        "id_str": SOURCED_ID,
        "created_at": "2026-04-02T10:30:00.000Z",
        "user": {"screen_name": HANDLE},
        "text": "Strike on the depot\n48.123456, 37.654321\nSource: https://t.co/tk",
        "entities": {"urls": [{"url": "https://t.co/tk", "expanded_url": _TIKTOK}]},
    },
    OTHER_AUTHOR_ID: {
        "id_str": OTHER_AUTHOR_ID,
        "created_at": "2026-04-02T13:00:00.000Z",
        "user": {"screen_name": "someone_else"},
        "text": "Strike on the depot\n48.123456, 37.654321",
    },
    OTHER_AUTHOR_REPLY_ID: {
        "id_str": OTHER_AUTHOR_REPLY_ID,
        "created_at": "2026-04-02T14:00:00.000Z",
        "user": {"screen_name": "someone_else"},
        "text": "Source below",
        "in_reply_to_status_id_str": OTHER_AUTHOR_PARENT_ID,
    },
    OTHER_AUTHOR_PARENT_ID: {
        "id_str": OTHER_AUTHOR_PARENT_ID,
        "created_at": "2026-04-02T13:30:00.000Z",
        "user": {"screen_name": "someone_else"},
        "text": "Strike on the depot\n48.123456, 37.654321",
    },
}


def _url(tweet_id: str, handle: str = HANDLE) -> str:
    return f"https://x.com/{handle}/status/{tweet_id}"


@pytest.fixture(autouse=True)
def _mock_x_api(monkeypatch):
    """Serve the fixture bodies, X's not-found answer elsewhere; yields the post ids asked for."""
    asked: list[str] = []
    served = with_quoted_posts(BODIES)

    def handler(request: httpx.Request) -> httpx.Response:
        tweet_id = request.url.params.get("ids", "")
        asked.append(tweet_id)
        if tweet_id == TOMBSTONE_ID:
            return httpx.Response(200, json=x_api_problem(tweet_id, NOT_AUTHORIZED_PROBLEM))
        if tweet_id == BUSY_ID:
            return httpx.Response(429)
        if tweet_id == DRIFT_ID:
            return httpx.Response(200, json={})
        body = served.get(tweet_id)
        if body is None:
            return httpx.Response(200, json=x_api_problem(tweet_id))
        return httpx.Response(200, json=x_api_response(body, served))

    monkeypatch.setattr(httpx, "Client", mock_http_client_factory(handler))
    return asked


@pytest.fixture
def linked_author(db, author):
    author.x_handle = HANDLE
    db.commit()
    return author


def _post(user, tweet_id: str, handle: str = HANDLE):
    return client.post(
        "/api/v1/events/import-from-tweet",
        headers=login_as(client, user),
        json={"url": _url(tweet_id, handle)},
    )


def _detections(db, owner) -> list[Event]:
    db.expire_all()
    return db.query(Event).filter(Event.owner_id == owner.id).all()


def test_import_from_tweet_requires_auth():
    response = client.post(
        "/api/v1/events/import-from-tweet",
        json={"url": _url(COORD_ID)},
    )
    assert response.status_code == 401


def test_your_own_post_creates_a_detection(db, linked_author):
    response = _post(linked_author, COORD_ID)

    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["created"]) == 1
    assert body["updated"] == [] and body["skipped"] == []
    assert body["reason"] is None and body["failed"] == 0

    [detection] = _detections(db, linked_author)
    assert str(detection.id) == body["created"][0]
    assert detection.status == STATUS_DRAFT
    assert detection.detection.from_url == _url(COORD_ID)
    assert detection.title == "Strike on the depot"


def test_the_declared_source_lands_as_one_direct_source_with_no_capture_device(db, linked_author):
    response = _post(linked_author, SOURCED_ID)

    assert response.status_code == 200, response.text
    [event_id] = response.json()["created"]
    read = client.get(f"/api/v1/events/{event_id}", headers=login_as(client, linked_author))
    assert read.status_code == 200, read.text
    [source] = read.json()["sources"]
    assert source["role"] == "direct"
    assert source["capture_device"] is None
    assert source["media"] is None
    assert [(link["url"], link["posted_at"]) for link in source["links"]] == [(_TIKTOK, None)]


def test_several_coordinates_land_several_detections_and_a_warning(db, linked_author):
    response = _post(linked_author, MULTI_COORD_ID)

    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["created"]) == 2
    # Same sentences as the bot's reply and the archive outcome email.
    assert body["warnings"] == [
        {"code": "several_coordinates", "message": WARNING_MESSAGES["several_coordinates"]},
        {"code": "source_missing", "message": WARNING_MESSAGES["source_missing"]},
    ]
    assert len(_detections(db, linked_author)) == 2


def test_a_post_with_no_coordinate_creates_nothing_and_names_why(db, linked_author):
    response = _post(linked_author, NO_COORD_ID)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["created"] == []
    assert body["reason"] == {
        "code": "coords_missing",
        "message": REFUSAL_MESSAGES["coords_missing"],
    }
    assert _detections(db, linked_author) == []


def test_pasting_the_same_post_twice_never_duplicates_the_detection(db, linked_author):
    first = _post(linked_author, COORD_ID)
    assert first.status_code == 200, first.text
    created = first.json()["created"]

    second = _post(linked_author, COORD_ID)

    assert second.status_code == 200, second.text
    body = second.json()
    assert body["created"] == [] and body["skipped"] == created
    assert len(_detections(db, linked_author)) == 1


def test_pasting_an_edited_post_overwrites_the_open_detection(db, linked_author, monkeypatch):
    first = _post(linked_author, COORD_ID)
    assert first.status_code == 200, first.text
    monkeypatch.setitem(BODIES[COORD_ID], "text", "Strike on the fuel depot\n48.123456, 37.654321")
    _cache_clear()  # else the hour-long fetch cache answers with the old body

    response = _post(linked_author, COORD_ID)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["created"] == [] and body["updated"] == first.json()["created"]
    [detection] = _detections(db, linked_author)
    assert detection.title == "Strike on the fuel depot"


def test_someone_elses_post_is_refused(db, linked_author):
    response = _post(linked_author, OTHER_AUTHOR_ID, handle="someone_else")

    assert response.status_code == 400
    detail = response.json()["detail"]
    assert detail["code"] == "not_your_post"
    # Names both handles, so an accidental colleague-URL paste self-corrects.
    assert "@someone_else" in detail["message"] and f"@{HANDLE}" in detail["message"]
    assert _detections(db, linked_author) == []


def test_a_strangers_post_is_refused_before_the_parent_hop(db, linked_author, _mock_x_api):
    """A stranger's thread must not drive the parent hop on the shared budget."""
    response = _post(linked_author, OTHER_AUTHOR_REPLY_ID, handle="someone_else")

    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "not_your_post"
    assert _mock_x_api == [OTHER_AUTHOR_REPLY_ID]  # the parent was never read
    assert _detections(db, linked_author) == []


def test_an_account_with_no_linked_handle_is_refused_before_the_fetch(author, _mock_x_api):
    response = _post(author, COORD_ID)

    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "not_your_post"
    # No X read: an unlinked caller never spends a billed read.
    assert _mock_x_api == []


def test_a_url_that_names_no_post_is_a_400(linked_author):
    response = client.post(
        "/api/v1/events/import-from-tweet",
        headers=login_as(client, linked_author),
        json={"url": "https://example.com"},
    )
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "invalid_tweet_url"


def test_a_post_x_will_not_serve_is_a_404(linked_author):
    """A post X serves to nobody is an actionable 404, not a 502 that pages an operator."""
    response = _post(linked_author, TOMBSTONE_ID)

    assert response.status_code == 404, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "post_unreadable"
    assert detail["message"] == REFUSAL_MESSAGES["post_unreadable"]


def test_a_throttled_upstream_is_a_503(linked_author):
    response = _post(linked_author, BUSY_ID)

    assert response.status_code == 503, response.text
    assert response.json()["detail"]["code"] == "upstream_busy"


def test_an_unusable_upstream_body_is_a_502(linked_author):
    """An empty ``{}`` body is X rejecting the computed token: down for everyone, so a 502."""
    response = _post(linked_author, DRIFT_ID)

    assert response.status_code == 502, response.text
    assert response.json()["detail"]["code"] == "upstream_unreadable"

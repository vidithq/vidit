"""`GET /events/possible-duplicates`, the submit-form duplicate probe."""

from __future__ import annotations

from datetime import UTC, date, datetime

from app.models.event import Event
from app.models.user import User
from tests._fixtures import make_event
from tests.conftest import login_as
from tests.events._helpers import client


def make_event_with_source(
    db,
    *,
    author: User,
    lat: float,
    lng: float,
    source_url: str,
    occurred_date_value: date,
    secondary_source_urls: list[str] | None = None,
) -> Event:
    """Pins the source URLs and event date, which ``make_event`` defaults away from the
    host / date legs."""
    return make_event(
        db,
        author=author,
        lat=lat,
        lng=lng,
        source_url=source_url,
        secondary_source_urls=secondary_source_urls,
        occurred_date=occurred_date_value,
    )


def test_possible_duplicates_requires_auth():
    """Anonymous callers get 401: the probe bypasses the bbox requirement of /points."""
    response = client.get(
        "/api/v1/events/possible-duplicates",
        params={
            "lat": 48.5,
            "lng": 34.5,
            "source_url": "https://example.com/x",
            "occurred_date": "2026-05-01",
        },
    )
    assert response.status_code == 401


def test_possible_duplicates_returns_host_match(db, author):
    target = make_event_with_source(
        db,
        author=author,
        lat=48.50000,
        lng=34.50000,
        source_url="https://t.me/somechannel/12345",
        occurred_date_value=date(2026, 5, 1),
    )
    login_as(client, author)
    response = client.get(
        "/api/v1/events/possible-duplicates",
        params={
            "lat": 48.50050,  # ~55 m north, inside 500 m
            "lng": 34.50000,
            "source_url": "https://t.me/somechannel/99999",  # same host
            "occurred_date": "2025-01-01",  # no date match → host leg only
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert any(hit["id"] == str(target.id) for hit in body), (
        f"host match should surface the nearby geo; got {body}"
    )
    hit = next(h for h in body if h["id"] == str(target.id))
    assert hit["distance_m"] >= 0
    assert hit["distance_m"] < 200, (
        f"two coords ~55 m apart should report a small distance, got {hit['distance_m']}"
    )


def test_possible_duplicates_matches_the_host_of_any_source(db, author):
    """The host leg reaches every source's URLs, and the hit lists them all."""
    target = make_event_with_source(
        db,
        author=author,
        lat=48.50000,
        lng=34.50000,
        source_url="https://x.com/a/status/1",
        secondary_source_urls=["https://t.me/otherchannel/7"],
        occurred_date_value=date(2026, 5, 1),
    )
    login_as(client, author)
    response = client.get(
        "/api/v1/events/possible-duplicates",
        params={
            "lat": 48.50050,
            "lng": 34.50000,
            "source_url": "https://t.me/otherchannel/8",
            "occurred_date": "2025-01-01",  # no date match → host leg only
        },
    )
    assert response.status_code == 200
    hit = next(h for h in response.json() if h["id"] == str(target.id))
    assert hit["source_urls"] == ["https://x.com/a/status/1", "https://t.me/otherchannel/7"]


def test_possible_duplicates_returns_date_match(db, author):
    target = make_event_with_source(
        db,
        author=author,
        lat=48.50000,
        lng=34.50000,
        source_url="https://t.me/somechannel/12345",
        occurred_date_value=date(2026, 5, 1),
    )
    login_as(client, author)
    response = client.get(
        "/api/v1/events/possible-duplicates",
        params={
            "lat": 48.50050,
            "lng": 34.50000,
            "source_url": "https://twitter.com/x/status/9",  # different host
            "occurred_date": "2026-05-01",  # same date → date leg matches
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert any(hit["id"] == str(target.id) for hit in body)


def test_possible_duplicates_excludes_distant_rows(db, author):
    """Proximity is a required leg: without it every geo sharing a host would match."""
    distant = make_event_with_source(
        db,
        author=author,
        lat=49.00000,  # ~55 km north of the probe point
        lng=34.50000,
        source_url="https://t.me/somechannel/12345",
        occurred_date_value=date(2026, 5, 1),
    )
    login_as(client, author)
    response = client.get(
        "/api/v1/events/possible-duplicates",
        params={
            "lat": 48.50000,
            "lng": 34.50000,
            "source_url": "https://t.me/somechannel/99999",
            "occurred_date": "2026-05-01",
        },
    )
    assert response.status_code == 200
    # Assert this specific row is absent rather than ``== []``: a dev-DB geolocation may
    # legitimately sit in the radius.
    ids = {hit["id"] for hit in response.json()}
    assert str(distant.id) not in ids, (
        "distant geo must not surface even with both match legs satisfied"
    )


def test_possible_duplicates_rejects_like_meta_characters_in_host(db, author):
    """The host whitelist ``[a-z0-9.-]+`` disarms LIKE metacharacters:
    ``https://%.com/x`` must not extract ``%.com`` and ILIKE-match every ``.com`` row.
    Regression guard for ``_HOST_SAFE_PATTERN``."""
    unrelated = make_event_with_source(
        db,
        author=author,
        lat=48.50000,
        lng=34.50000,
        source_url="https://twitter.com/foo",
        occurred_date_value=date(2026, 5, 1),
    )
    login_as(client, author)
    response = client.get(
        "/api/v1/events/possible-duplicates",
        params={
            "lat": 48.50050,
            "lng": 34.50000,
            # A LIKE wildcard host: the whitelist drops the host leg, leaving a
            # non-matching date leg. Without it ``%.com`` would match ``twitter.com``.
            "source_url": "https://%.com/x",
            "occurred_date": "2025-01-01",
        },
    )
    assert response.status_code == 200
    ids = {hit["id"] for hit in response.json()}
    assert str(unrelated.id) not in ids, "LIKE-wildcard in host must not surface unrelated rows"


def test_possible_duplicates_excludes_soft_deleted(db, author):
    geo = make_event_with_source(
        db,
        author=author,
        lat=48.50000,
        lng=34.50000,
        source_url="https://t.me/somechannel/12345",
        occurred_date_value=date(2026, 5, 1),
    )
    geo.deleted_at = datetime.now(UTC)
    db.commit()
    login_as(client, author)
    response = client.get(
        "/api/v1/events/possible-duplicates",
        params={
            "lat": 48.50050,
            "lng": 34.50000,
            "source_url": "https://t.me/somechannel/99999",
            "occurred_date": "2026-05-01",
        },
    )
    assert response.status_code == 200
    ids = {hit["id"] for hit in response.json()}
    assert str(geo.id) not in ids


def test_possible_duplicates_returns_empty_without_either_leg(db, author):
    """No usable match leg returns empty, sparing the eager frontend call a round trip."""
    make_event_with_source(
        db,
        author=author,
        lat=48.50000,
        lng=34.50000,
        source_url="https://t.me/somechannel/12345",
        occurred_date_value=date(2026, 5, 1),
    )
    login_as(client, author)
    response = client.get(
        "/api/v1/events/possible-duplicates",
        params={"lat": 48.50000, "lng": 34.50000},
    )
    assert response.status_code == 200
    assert response.json() == []


def test_possible_duplicates_ignores_malformed_source_url(db, author):
    login_as(client, author)
    for bad in ("[", "://[", "http://[invalid", "http://user@[bad/path"):
        response = client.get(
            "/api/v1/events/possible-duplicates",
            params={
                "lat": 48.50000,
                "lng": 34.50000,
                "source_url": bad,
                "occurred_date": "2025-01-01",
            },
        )
        assert response.status_code == 200
        assert response.json() == []


def test_possible_duplicates_tolerates_partial_source_url(db, author):
    """A scheme-less mid-form paste still yields a host; the endpoint normalises instead
    of 422-ing."""
    target = make_event_with_source(
        db,
        author=author,
        lat=48.50000,
        lng=34.50000,
        source_url="https://t.me/somechannel/12345",
        occurred_date_value=date(2026, 5, 1),
    )
    login_as(client, author)
    response = client.get(
        "/api/v1/events/possible-duplicates",
        params={
            "lat": 48.50050,
            "lng": 34.50000,
            "source_url": "t.me/somechannel/9999",  # no scheme
            "occurred_date": "2025-01-01",  # forces host-leg-only
        },
    )
    assert response.status_code == 200
    ids = {hit["id"] for hit in response.json()}
    assert str(target.id) in ids


def test_possible_duplicates_orders_by_distance(db, author):
    """Closer candidates come first; the UI shows the likeliest duplicate on top."""
    far = make_event_with_source(
        db,
        author=author,
        lat=48.50300,  # ~330 m north
        lng=34.50000,
        source_url="https://t.me/somechannel/aaa",
        occurred_date_value=date(2026, 5, 1),
    )
    near = make_event_with_source(
        db,
        author=author,
        lat=48.50050,  # ~55 m north
        lng=34.50000,
        source_url="https://t.me/somechannel/bbb",
        occurred_date_value=date(2026, 5, 1),
    )
    login_as(client, author)
    response = client.get(
        "/api/v1/events/possible-duplicates",
        params={
            "lat": 48.50000,
            "lng": 34.50000,
            "source_url": "https://t.me/somechannel/ccc",
            "occurred_date": "2026-05-01",
        },
    )
    assert response.status_code == 200
    body = response.json()
    # Assert ``near`` is present first so a dev-DB bleed (LIMIT 10) shows as a missing
    # row, not an ordering mismatch.
    present = {hit["id"] for hit in body}
    assert str(near.id) in present, f"near row missing from response: {body}"
    assert str(far.id) in present, f"far row missing from response: {body}"
    target_ids = [hit["id"] for hit in body if hit["id"] in {str(far.id), str(near.id)}]
    assert target_ids == [str(near.id), str(far.id)], f"expected near before far; got {target_ids}"

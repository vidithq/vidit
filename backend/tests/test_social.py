"""End-to-end tests for the social-graph endpoints.

Covers follow and unfollow (idempotent, 404 on an unknown or soft-deleted
target, auth required), ``GET /feed`` (published geolocations and detections,
scope, filters, credit, exclusions, cursor walk), the profile follow counters
and ``is_following``, and the DB-level ``ck_follows_no_self_follow``.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import IntegrityError

from app.config import settings
from app.core.constants import MAX_PAGE_SIZE
from app.database import engine
from app.models.assist_run import AssistRun
from app.models.event import (
    STATUS_CLOSED,
    STATUS_DRAFT,
    STATUS_GEOLOCATED,
    Event,
    EventGeolocator,
)
from app.models.follow import Follow
from app.models.media import Media
from app.models.tag import Tag
from app.services import social as social_service
from app.services.event_filters import EventFilters
from app.services.pagination import encode_cursor
from tests._fixtures import client, days, fake_sha256, make_detection, make_event
from tests.conftest import login_as


def test_follow_creates_edge_and_is_idempotent(db, make_user):
    follower = make_user("follower")
    target = make_user("target")

    first = client.post(
        f"/api/v1/users/{target.username}/follow", headers=login_as(client, follower)
    )
    assert first.status_code == 204

    second = client.post(
        f"/api/v1/users/{target.username}/follow", headers=login_as(client, follower)
    )
    assert second.status_code == 204

    edges = (
        db.query(Follow)
        .filter(Follow.follower_id == follower.id, Follow.followed_id == target.id)
        .count()
    )
    assert edges == 1


def test_follow_self_rejected_400(db, make_user):
    me = make_user("me")

    response = client.post(f"/api/v1/users/{me.username}/follow", headers=login_as(client, me))
    assert response.status_code == 400


def test_follow_unknown_user_404(db, make_user):
    me = make_user("me")

    response = client.post(
        f"/api/v1/users/ghost-{uuid.uuid4().hex}/follow", headers=login_as(client, me)
    )
    assert response.status_code == 404


def test_follow_soft_deleted_user_404(db, make_user):
    me = make_user("me")
    target = make_user("gone")
    target.deleted_at = datetime.now(UTC)
    db.commit()

    response = client.post(f"/api/v1/users/{target.username}/follow", headers=login_as(client, me))
    assert response.status_code == 404


def test_follow_requires_auth():
    response = client.post(f"/api/v1/users/anyone-{uuid.uuid4().hex}/follow")
    assert response.status_code == 401


# ── DELETE /users/{username}/follow ───────────────────────────────────────


def test_unfollow_removes_edge_and_is_idempotent(db, make_user):
    follower = make_user("follower")
    target = make_user("target")
    db.add(Follow(follower_id=follower.id, followed_id=target.id))
    db.commit()

    first = client.delete(
        f"/api/v1/users/{target.username}/follow", headers=login_as(client, follower)
    )
    assert first.status_code == 204

    second = client.delete(
        f"/api/v1/users/{target.username}/follow", headers=login_as(client, follower)
    )
    assert second.status_code == 204

    edges = (
        db.query(Follow)
        .filter(Follow.follower_id == follower.id, Follow.followed_id == target.id)
        .count()
    )
    assert edges == 0


def test_unfollow_unknown_user_404(db, make_user):
    me = make_user("me")

    response = client.delete(
        f"/api/v1/users/ghost-{uuid.uuid4().hex}/follow", headers=login_as(client, me)
    )
    assert response.status_code == 404


# ── DB-level CHECK constraint ─────────────────────────────────────────────


def test_check_constraint_blocks_self_follow(db, make_user):
    me = make_user("me")

    db.add(Follow(follower_id=me.id, followed_id=me.id))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


# ── Concurrent-follow race ────────────────────────────────────────────────


def test_follow_swallows_integrity_error_from_concurrent_race(db, make_user, monkeypatch):
    """Two requests racing past the existence check hit ``IntegrityError`` on the
    composite PK; the service swallows it in a SAVEPOINT and returns ``False``
    (idempotent ``204``), not a 500.

    Forced by pre-populating the row and patching the existence check."""
    follower = make_user("follower")
    target = make_user("target")

    db.add(Follow(follower_id=follower.id, followed_id=target.id))
    db.commit()

    # ``Query.first`` returning None skips the existence check, so ``follow_user``
    # reaches the savepoint INSERT.
    from sqlalchemy.orm import Query

    monkeypatch.setattr(Query, "first", lambda self: None)
    result = social_service.follow_user(db, follower_id=follower.id, followed_user=target)
    assert result is False


# ── GET /feed ─────────────────────────────────────────────────────────


def _walk(headers: dict, url: str) -> list[dict]:
    """Every row of a feed walk, following ``Link: rel="next"`` to the end."""
    rows: list[dict] = []
    next_url: str | None = url
    while next_url is not None:
        response = client.get(next_url, headers=headers)
        assert response.status_code == 200
        rows.extend(response.json())
        next_url = response.links.get("next", {}).get("url")
    return rows


def test_feed_requires_auth():
    response = client.get("/api/v1/feed")
    assert response.status_code == 401


def test_following_feed_empty_when_no_follows(db, make_user):
    me = make_user("me")

    response = client.get("/api/v1/feed?scope=following", headers=login_as(client, me))
    assert response.status_code == 200
    assert response.json() == []
    assert "Link" not in response.headers


def test_feed_following_carries_events_and_detections_credited(db, make_user):
    """A geolocation and a detection both count for their owner; a stranger's rows stay out."""
    viewer = make_user("viewer")
    analyst = make_user("analyst")
    stranger = make_user("stranger")

    geo = make_event(db, author=analyst, title="Geo")
    geo.geolocated_at = datetime(2026, 5, 20, 9, 0, tzinfo=UTC)
    make_detection(
        db,
        analyst,
        source_url=None,
        title="Det",
        at=datetime(2026, 5, 20, 10, 0, tzinfo=UTC),
    )
    make_event(db, author=stranger, title="Stranger geo")
    make_detection(db, stranger, source_url=None, title="Stranger det")
    db.add(
        Media(
            sha256=fake_sha256(),
            source_id=geo.sources[0].id,
            storage_url=f"http://localhost:8000/local-storage/uploads/{geo.id}/thumb.jpg",
            kind="image",
        )
    )
    db.add(Follow(follower_id=viewer.id, followed_id=analyst.id))
    db.commit()

    response = client.get("/api/v1/feed?scope=following", headers=login_as(client, viewer))
    assert response.status_code == 200
    items = response.json()
    assert [item["title"] for item in items] == ["Det", "Geo"]
    by_title = {item["title"]: item for item in items}

    assert by_title["Det"]["status"] == STATUS_DRAFT
    assert by_title["Det"]["owner"]["username"] == analyst.username
    assert by_title["Det"]["feed_at"].startswith("2026-05-20T10:00:00")

    assert by_title["Geo"]["status"] == STATUS_GEOLOCATED
    assert by_title["Geo"]["owner"]["username"] == analyst.username
    assert by_title["Geo"]["feed_at"].startswith("2026-05-20T09:00:00")
    assert isinstance(by_title["Geo"]["coords"]["lat"], (int, float))
    assert by_title["Geo"]["media"]["storage_url"].endswith("thumb.jpg")


def test_feed_includes_unfollowed_analysts_by_default(db, make_user):
    viewer = make_user("viewer")
    stranger = make_user("stranger")

    # Far-future stamps put these rows on the first page of a feed other tests also write to.
    geo = make_event(db, author=stranger, title="Stranger geo")
    geo.geolocated_at = datetime(2999, 1, 1, 0, 0, 1, tzinfo=UTC)
    det = make_detection(
        db,
        stranger,
        source_url=None,
        title="Stranger det",
        at=datetime(2999, 1, 1, 0, 0, 2, tzinfo=UTC),
    )
    db.commit()

    headers = login_as(client, viewer)
    assert client.get("/api/v1/feed?scope=following", headers=headers).json() == []
    response = client.get("/api/v1/feed", headers=headers)
    assert response.status_code == 200
    ids = [item["id"] for item in response.json()]
    assert str(det.id) in ids and str(geo.id) in ids
    assert ids.index(str(det.id)) < ids.index(str(geo.id))


def test_feed_excludes_unpublished_closed_deleted_and_hidden_rows(db, make_user):
    """Each kind keeps its own predicate: a retraction and a rejected detection are closed,
    and a soft-deleted or withheld row is out of every read."""
    viewer = make_user("viewer")
    author = make_user("author")

    published = make_event(db, author=author, title="Published")
    detection = make_detection(db, author, source_url=None, title="Detection")
    rejected = make_detection(db, author, source_url=None, title="Rejected detection")
    rejected.status = STATUS_CLOSED
    rejected.closed_at = datetime.now(UTC)
    rejected.close_reason = "Not the place."
    deleted_detection = make_detection(db, author, source_url=None, title="Deleted detection")
    deleted_detection.deleted_at = datetime.now(UTC)
    hidden_detection = make_detection(db, author, source_url=None, title="Hidden detection")
    hidden_detection.hidden_at = datetime.now(UTC)
    retracted = make_event(db, author=author, title="Retracted")
    retracted.status = STATUS_CLOSED
    retracted.closed_at = datetime.now(UTC)
    retracted.close_reason = "The footage was misattributed."
    deleted_geo = make_event(db, author=author, title="Deleted geo")
    deleted_geo.deleted_at = datetime.now(UTC)
    hidden_geo = make_event(db, author=author, title="Hidden geo")
    hidden_geo.hidden_at = datetime.now(UTC)
    rows = (
        published,
        detection,
        rejected,
        deleted_detection,
        hidden_detection,
        retracted,
        deleted_geo,
        hidden_geo,
    )
    # A band of timestamps no other test writes: the all scope's page cut just above it holds
    # every row of ours that qualifies, whatever else the shared feed carries.
    for second, row in enumerate(rows):
        stamp = datetime(2998, 1, 1, 0, 0, second, tzinfo=UTC)
        if row.geolocated_at is not None:
            row.geolocated_at = stamp
        if row.drafted_at is not None:
            row.drafted_at = stamp
    db.add(Follow(follower_id=viewer.id, followed_id=author.id))
    db.commit()

    headers = login_as(client, viewer)
    following = client.get("/api/v1/feed?scope=following", headers=headers).json()
    assert {item["title"] for item in following} == {"Published", "Detection"}

    above_band = encode_cursor(datetime(2998, 1, 1, 0, 1, tzinfo=UTC), uuid.UUID(int=2**128 - 1))
    page = client.get(
        f"/api/v1/feed?scope=all&limit={len(rows)}&cursor={above_band}", headers=headers
    ).json()
    band = {item["title"] for item in page if item["feed_at"].startswith("2998-")}
    assert band == {"Published", "Detection"}


def test_feed_cursor_walks_mixed_kinds_without_gaps_or_repeats(db, make_user):
    """Geolocations and detections interleave on one key, ties broken by id, so a
    walk two rows at a time serves every row once, in order."""
    viewer = make_user("viewer")
    author = make_user("author")

    rows: list[Event] = []
    for i in range(4):
        geo = make_event(db, author=author, title=f"G{i}")
        geo.geolocated_at = datetime(2026, 5, 20, 10 + i, 0, tzinfo=UTC)
        rows.append(geo)
        at = datetime(2026, 5, 20, 10 + i, 15, tzinfo=UTC)
        rows.append(make_detection(db, author, source_url=None, title=f"D{i}", at=at))
    tie = datetime(2026, 5, 20, 12, 0, tzinfo=UTC)
    tied_geo = make_event(db, author=author, title="Tied geo")
    tied_geo.geolocated_at = tie
    rows.append(tied_geo)
    rows.append(make_detection(db, author, source_url=None, title="Tied detection", at=tie))
    db.add(Follow(follower_id=viewer.id, followed_id=author.id))
    db.commit()

    walked = _walk(login_as(client, viewer), "/api/v1/feed?scope=following&limit=2")
    ids = [item["id"] for item in walked]
    assert len(ids) == len(set(ids)), "a row was served twice"
    assert set(ids) == {str(row.id) for row in rows}
    keys = [(item["feed_at"], item["id"]) for item in walked]
    assert keys == sorted(keys, reverse=True)
    assert {item["status"] for item in walked} == {
        STATUS_GEOLOCATED,
        STATUS_DRAFT,
    }


def test_feed_carries_detections_by_default_and_status_narrows_them(db, make_user):
    """A detection is in the feed unless ``status`` leaves it out. ``following`` keeps the
    drafts a followed analyst owns, ``all`` every live one, each keyed on ``drafted_at``."""
    viewer = make_user("viewer")
    analyst = make_user("analyst")
    stranger = make_user("stranger")

    make_event(db, author=analyst, title="Geo")
    drafted_at = datetime(2997, 1, 1, 0, 0, 1, tzinfo=UTC)
    make_detection(db, analyst, source_url=None, title="Detection", at=drafted_at)
    make_detection(
        db,
        stranger,
        source_url=None,
        title="Stranger detection",
        at=datetime(2997, 1, 1, 0, 0, 2, tzinfo=UTC),
    )
    db.add(Follow(follower_id=viewer.id, followed_id=analyst.id))
    db.commit()
    headers = login_as(client, viewer)

    def titles(query: str) -> set[str]:
        return {
            item["title"]
            for item in _walk(headers, f"/api/v1/feed?scope=following&limit=2&{query}")
        }

    assert titles("") == {"Geo", "Detection"}
    assert titles("status=draft") == {"Detection"}
    assert titles("status=geolocated") == {"Geo"}
    assert titles("status=geolocated&status=draft") == {"Geo", "Detection"}

    first = client.get("/api/v1/feed?scope=following&status=draft", headers=headers).json()
    assert first[0]["status"] == STATUS_DRAFT
    assert first[0]["owner"]["username"] == analyst.username
    assert first[0]["feed_at"].startswith("2997-01-01T00:00:01")

    above_band = encode_cursor(datetime(2997, 1, 1, 0, 1, tzinfo=UTC), uuid.UUID(int=2**128 - 1))
    page = client.get(
        f"/api/v1/feed?scope=all&status=draft&limit=2&cursor={above_band}", headers=headers
    ).json()
    assert [item["title"] for item in page] == ["Stranger detection", "Detection"]


@pytest.mark.parametrize("scope", ["following", "all"])
@pytest.mark.parametrize("paged", [False, True], ids=["first page", "cursor page"])
def test_feed_page_query_reads_its_index(db, scope, paged, make_user):
    """The page query's ORDER BY matches ``ix_events_timeline_at_id`` exactly. Sorting is
    priced out, so a drifted expression shows as a plan without the index."""
    captured: list[str] = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        if "coalesce" in statement:
            captured.append(cursor.mogrify(statement, parameters).decode())

    cursor = (datetime(2026, 5, 20, tzinfo=UTC), uuid.uuid4()) if paged else None
    event.listen(engine, "before_cursor_execute", capture)
    try:
        social_service.get_feed(
            db,
            viewer=make_user("reader"),
            scope=scope,
            size=10,
            filters=EventFilters(),
            cursor=cursor,
        )
    finally:
        event.remove(engine, "before_cursor_execute", capture)

    db.execute(text("SET LOCAL enable_sort = off"))
    plan = "\n".join(db.execute(text("EXPLAIN " + captured[0].replace("%", "%%"))).scalars())
    db.rollback()
    assert "ix_events_timeline_at_id" in plan, plan


def test_feed_caps_limit_and_rejects_garbage(db, make_user):
    """The default page is 10 rows and over-asking is clamped to the 100-row cap; a bad
    limit, scope or cursor is a 422."""
    viewer = make_user("viewer")
    author = make_user("author")
    for i in range(MAX_PAGE_SIZE + 1):
        make_event(db, author=author, title=f"G{i}")
    db.add(Follow(follower_id=viewer.id, followed_id=author.id))
    db.commit()
    headers = login_as(client, viewer)

    default = client.get("/api/v1/feed?scope=following", headers=headers)
    assert len(default.json()) == 10
    assert "Link" in default.headers

    capped = client.get("/api/v1/feed?scope=following&limit=500", headers=headers)
    assert capped.status_code == 200
    assert len(capped.json()) == MAX_PAGE_SIZE
    assert "Link" in capped.headers

    for query in ("limit=0", "limit=abc", "scope=everyone", "cursor=garbage"):
        response = client.get(f"/api/v1/feed?{query}", headers=headers)
        assert response.status_code == 422, f"expected 422 for {query!r}"


@pytest.fixture
def tags(db):
    rows = [
        Tag(name=f"source-tag-{uuid.uuid4().hex[:8]}"),
        Tag(name=f"tag-{uuid.uuid4().hex[:8]}"),
    ]
    db.add_all(rows)
    db.commit()
    ids = [row.id for row in rows]
    yield rows
    db.execute(Tag.__table__.delete().where(Tag.id.in_(ids)))
    db.commit()


def test_feed_filters_by_status_conflict_capture_device_role_and_tag(db, conflict, tags, make_user):
    """``status`` keeps one kind of row; the taxonomy filters match as on ``GET /events``, in both
    scopes, and the next-page link carries them. ``tag`` matches a tag on a source too."""
    source_tag, free = tags
    viewer = make_user("viewer")
    analyst = make_user("analyst")

    tagged_geo = make_event(db, author=analyst, title="Tagged geo")
    tagged_geo.conflicts = [conflict]
    tagged_geo.tags = [free]
    tagged_geo.sources[0].capture_device = "drone"
    tagged_geo.sources[0].tags = [source_tag]
    make_event(db, author=analyst, title="Plain geo")
    tagged_det = make_detection(db, analyst, title="Tagged det")
    tagged_det.conflicts = [conflict]
    tagged_det.tags = [free]
    tagged_det.event_sources[0].role = "indirect"
    make_detection(db, analyst, source_url=None, title="Plain det")
    db.add(Follow(follower_id=viewer.id, followed_id=analyst.id))
    db.commit()
    headers = login_as(client, viewer)

    def titles(query: str) -> set[str]:
        return {
            item["title"]
            for item in _walk(headers, f"/api/v1/feed?scope=following&limit=1&{query}")
        }

    assert titles("status=geolocated") == {"Tagged geo", "Plain geo"}
    assert titles("status=draft") == {"Tagged det", "Plain det"}
    assert titles("status=geolocated&status=draft") == {
        "Tagged geo",
        "Plain geo",
        "Tagged det",
        "Plain det",
    }
    assert titles(f"conflict={conflict.name}") == {"Tagged geo", "Tagged det"}
    assert titles("capture_device=drone") == {"Tagged geo"}
    assert titles("capture_device=drone&capture_device=smartphone") == {"Tagged geo", "Plain geo"}
    assert titles("role=indirect") == {"Tagged det"}
    assert titles(f"tag={source_tag.name}") == {"Tagged geo"}
    assert titles(f"tag={free.name}&status=draft") == {"Tagged det"}

    all_scope = client.get(
        f"/api/v1/feed?scope=all&limit=100&status=draft&conflict={conflict.name}",
        headers=headers,
    )
    assert [item["title"] for item in all_scope.json()] == ["Tagged det"]

    assert client.get("/api/v1/feed?status=detection", headers=headers).status_code == 422
    closed = client.get("/api/v1/feed?scope=all&status=closed", headers=headers)
    assert closed.status_code == 200 and closed.json() == []
    assert client.get("/api/v1/feed?capture_device=tripod", headers=headers).status_code == 422
    assert client.get("/api/v1/feed?role=primary", headers=headers).status_code == 422


def _stamp(row: Event, *, occurred: date | None, created: datetime) -> None:
    row.occurred_date = occurred
    row.created_at = created


def test_feed_takes_the_filter_set_of_get_events(db, make_user):
    """Dates, ``media`` and ``author`` narrow the feed as on ``GET /events``;
    ``author`` keeps a row that credits the analyst as a co-geolocator."""
    viewer = make_user("viewer")
    analyst = make_user("analyst")
    owner = make_user("owner")

    old_geo = make_event(db, author=analyst, title="Old geo")
    _stamp(old_geo, occurred=date(2024, 1, 10), created=datetime(2024, 1, 11, 23, 30, tzinfo=UTC))
    old_geo.sources[0].media = Media(sha256=fake_sha256(), storage_url="s3://x/v.mp4", kind="video")
    new_geo = make_event(db, author=analyst, title="New geo")
    _stamp(new_geo, occurred=date(2025, 6, 1), created=datetime(2025, 6, 2, tzinfo=UTC))
    db.add(
        Media(sha256=fake_sha256(), event_id=new_geo.id, storage_url="s3://x/p.jpg", kind="image")
    )
    shared = make_event(db, author=owner, title="Shared geo")
    _stamp(shared, occurred=date(2024, 1, 10), created=datetime(2024, 1, 11, tzinfo=UTC))
    db.add(
        EventGeolocator(
            event_id=shared.id, user_id=analyst.id, state="active", joined_at=datetime.now(UTC)
        )
    )
    db.add(Follow(follower_id=viewer.id, followed_id=analyst.id))
    db.commit()
    headers = login_as(client, viewer)

    def titles(**params: str) -> set[str]:
        query = "&".join(f"{key}={value}" for key, value in params.items())
        return {
            item["title"]
            for item in _walk(headers, f"/api/v1/feed?scope=following&limit=2&{query}")
        }

    every = {"Old geo", "New geo", "Shared geo"}
    assert titles() == every
    assert titles(occurred_date_from="2025-01-01") == {"New geo"}
    assert titles(occurred_date_to="2024-12-31") == {"Old geo", "Shared geo"}
    assert titles(submitted_from="2025-01-01") == {"New geo"}
    assert titles(submitted_to="2024-01-11") == {"Old geo", "Shared geo"}
    assert titles(media="video") == {"Old geo"}
    assert titles(media="image") == {"New geo"}
    assert titles(author=owner.username) == {"Shared geo"}
    assert titles(author=analyst.username) == every

    assert client.get("/api/v1/feed?media=hologram", headers=headers).status_code == 422
    assert client.get("/api/v1/feed?author=bad%20name", headers=headers).status_code == 422
    assert client.get("/api/v1/feed?occurred_date_from=garbage", headers=headers).status_code == 422


def _feed_dates(headers: dict, **params) -> dict:
    response = client.get("/api/v1/feed/dates", params=params, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_feed_dates_count_the_walked_rows_per_day(db, make_user):
    """Each axis counts the rows ``GET /feed`` walks per day, ignores its own window and keeps
    every other filter, the other window too. The submitted day is the UTC day. ``total``
    counts the rows under every filter."""
    viewer = make_user("viewer")
    analyst = make_user("analyst")
    stranger = make_user("stranger")

    drone = make_event(db, author=analyst, title="Drone")
    drone.sources[0].capture_device = "drone"
    _stamp(drone, occurred=date(2024, 1, 10), created=datetime(2024, 1, 11, 23, 30, tzinfo=UTC))
    phone = make_event(db, author=analyst, title="Phone")
    _stamp(phone, occurred=date(2024, 1, 10), created=datetime(2024, 2, 1, 8, 0, tzinfo=UTC))
    undated = make_event(db, author=analyst, title="Undated")
    _stamp(undated, occurred=None, created=datetime(2024, 2, 1, 9, 0, tzinfo=UTC))
    det = make_detection(db, analyst, source_url=None, title="Det")
    _stamp(det, occurred=date(2024, 3, 5), created=datetime(2024, 3, 6, tzinfo=UTC))
    unfollowed = make_event(db, author=stranger, title="Unfollowed")
    _stamp(unfollowed, occurred=date(2024, 1, 10), created=datetime(2024, 1, 11, tzinfo=UTC))
    db.add(Follow(follower_id=viewer.id, followed_id=analyst.id))
    db.commit()
    headers = login_as(client, viewer)

    everything = _feed_dates(headers, scope="following")
    assert everything == {
        "occurred_date": days(("2024-01-10", 2), ("2024-03-05", 1)),
        "submitted": days(("2024-01-11", 1), ("2024-02-01", 2), ("2024-03-06", 1)),
        "total": 4,
    }

    by_occurrence = _feed_dates(headers, scope="following", occurred_date_from="2024-03-01")
    assert by_occurrence["occurred_date"] == everything["occurred_date"]
    assert by_occurrence["submitted"] == days(("2024-03-06", 1))
    assert by_occurrence["total"] == 1

    by_submission = _feed_dates(headers, scope="following", submitted_from="2024-02-01")
    assert by_submission["submitted"] == everything["submitted"]
    assert by_submission["occurred_date"] == days(("2024-01-10", 1), ("2024-03-05", 1))
    assert by_submission["total"] == 3

    assert _feed_dates(headers, scope="following", capture_device="drone") == {
        "occurred_date": days(("2024-01-10", 1)),
        "submitted": days(("2024-01-11", 1)),
        "total": 1,
    }
    assert _feed_dates(headers, scope="following", status="draft") == {
        "occurred_date": days(("2024-03-05", 1)),
        "submitted": days(("2024-03-06", 1)),
        "total": 1,
    }
    assert _feed_dates(headers, author=stranger.username) == {
        "occurred_date": days(("2024-01-10", 1)),
        "submitted": days(("2024-01-11", 1)),
        "total": 1,
    }


def test_feed_walks_assists_and_events_with_one_cursor_and_tally(db, make_user, monkeypatch):
    viewer, author, other = (make_user(name) for name in ("viewer", "author", "other"))
    at = datetime(2026, 6, 3, 23, 45, tzinfo=UTC)
    event = make_event(db, author=author, at=at, occurred_date=date(2026, 5, 1))
    event.created_at = at
    run = AssistRun(
        user_id=author.id,
        mode="geolocate",
        status="succeeded",
        outcome="place",
        source_kind="upload",
        source_media=[{"key": "assist/clip.mp4", "kind": "video"}],
        proof_image_key="assist/proof.jpg",
        created_at=at,
        context="Detailed notes",
    )
    pending = AssistRun(
        user_id=author.id,
        mode="prove",
        status="running",
        source_kind="upload",
        created_at=datetime(2026, 6, 4, tzinfo=UTC),
    )
    db.add_all(
        [
            Follow(follower_id=viewer.id, followed_id=author.id),
            run,
            pending,
            AssistRun(user_id=author.id, mode="prove", source_kind="link", hidden_at=at),
            AssistRun(user_id=other.id, mode="prove", source_kind="link"),
        ]
    )
    db.commit()
    headers = login_as(client, viewer)

    def walk(query=""):
        return _walk(headers, f"/api/v1/feed?scope=following&limit=1&{query}")

    items = walk()
    assert [row["id"] for row in items] == [
        str(pending.id),
        *sorted([str(event.id), str(run.id)], reverse=True),
    ]
    assert items[0]["type"] == "assist"
    assert items[0]["author"]["username"] == author.username
    assert items[0]["feed_at"] == items[0]["created_at"]
    assert _feed_dates(headers, scope="following") == {
        "occurred_date": days(("2026-05-01", 1)),
        "submitted": days(("2026-06-03", 2), ("2026-06-04", 1)),
        "total": 3,
    }
    assert len(walk("type=assist")) == 2
    assert len(walk("type=event&type=assist&status=draft")) == 2
    assert len(walk("status=geolocated")) == 1
    assert len(walk("occurred_date_from=2026-05-01")) == 1
    assert len(_walk(headers, f"/api/v1/feed?author={other.username.upper()}")) == 1
    assert walk("type=assist&approved=true") == []
    assert walk("submitted_from=2026-06-04") == [items[0]]
    assert _feed_dates(headers, scope="following", type="assist", submitted_to="2026-06-03") == {
        "occurred_date": [],
        "submitted": days(("2026-06-03", 1), ("2026-06-04", 1)),
        "total": 1,
    }
    [video] = walk("media=video")
    assert video["source_media"][0]["kind"] == "video"
    assert video["proof_image_url"].endswith("/assist/proof.jpg")
    assert "context" not in video
    assert walk("media=image") == [video]
    monkeypatch.setattr(settings, "geolocation_assist_allowed_usernames", other.username)
    assert walk("type=assist") == []
    assert _feed_dates(headers, scope="following")["total"] == 1


def test_feed_assist_respects_the_linked_source_visibility_and_graphic_flag(db, make_user):
    viewer, author = make_user("viewer"), make_user("author")
    linked = make_event(db, author=author, with_media=True, is_graphic=True)
    source = linked.sources[0]
    db.add_all(
        [
            Follow(follower_id=viewer.id, followed_id=author.id),
            AssistRun(
                user_id=author.id,
                mode="prove",
                source_kind="source",
                source_id=source.id,
                thumbnail_key="assist/thumb.jpg",
            ),
        ]
    )
    db.commit()
    headers = login_as(client, viewer)
    [card] = _walk(headers, "/api/v1/feed?scope=following&type=assist&media=image")
    assert card["is_graphic"] is True
    assert card["thumbnail_url"].endswith("/assist/thumb.jpg")
    source.hidden_at = datetime.now(UTC)
    db.commit()
    [card] = _walk(headers, "/api/v1/feed?scope=following&type=assist")
    assert card["source_media"] == []
    assert card["thumbnail_url"] is None
    assert _feed_dates(headers, scope="following", type="assist", media="image")["total"] == 0


def test_feed_uses_the_first_source_before_the_current_proof(db, make_user):
    viewer, author = make_user("viewer"), make_user("author")
    still = make_event(db, author=author, with_media=True, proof_images=1)
    clip = make_event(db, author=author, with_media=True, proof_images=1, is_graphic=True)
    proof = make_event(db, author=author, proof_images=1)
    proof.proof = '<img src="https://example.org/live.jpg">'
    proof.media.append(
        Media(sha256=fake_sha256(), kind="image", storage_url="https://example.org/live.jpg")
    )
    only_clip = make_event(db, author=author, with_media=True)
    for row in (clip, only_clip):
        row.sources[0].media.kind = "video"
    fileless = make_event(db, author=author, source_url=None, proof_images=1)
    hidden = make_event(db, author=author, with_media=True, proof_images=1)
    hidden.sources[0].hidden_at = datetime.now(UTC)
    db.add(Follow(follower_id=viewer.id, followed_id=author.id))
    db.commit()
    rows = {r["id"]: r for r in _walk(login_as(client, viewer), "/api/v1/feed?scope=following")}
    assert rows[str(still.id)]["media"]["role"] == "source"
    assert rows[str(only_clip.id)]["media"]["kind"] == "video"
    assert rows[str(clip.id)]["is_graphic"]
    assert rows[str(clip.id)]["media"]["id"] == str(clip.sources[0].media.id)
    assert rows[str(proof.id)]["media"]["storage_url"] == "https://example.org/live.jpg"
    for row in (fileless, hidden):
        assert rows[str(row.id)]["media"]["id"] == str(row.media[0].id)
        assert rows[str(row.id)]["media"]["role"] == "proof"


def test_feed_dates_requires_auth():
    assert client.get("/api/v1/feed/dates").status_code == 401


# ── GET /users/{username} — follower counters + is_following ─────────────


def test_profile_includes_follow_counters_and_is_following(db, make_user):
    me = make_user("me")
    target = make_user("target")
    other_follower = make_user("other")

    db.add(Follow(follower_id=me.id, followed_id=target.id))
    db.add(Follow(follower_id=other_follower.id, followed_id=target.id))
    db.add(Follow(follower_id=target.id, followed_id=me.id))
    db.commit()

    anon = client.get(f"/api/v1/users/{target.username}").json()
    assert anon["followers_count"] == 2
    assert anon["following_count"] == 1
    assert anon["is_following"] is False

    authed = client.get(f"/api/v1/users/{target.username}", headers=login_as(client, me)).json()
    assert authed["followers_count"] == 2
    assert authed["following_count"] == 1
    assert authed["is_following"] is True


# GET /users/{username}/followers and /following


@pytest.mark.parametrize("kind", ["followers", "following"])
def test_follow_list_empty_and_anonymous(db, make_user, kind):
    target = make_user("target")
    resp = client.get(f"/api/v1/users/{target.username}/{kind}")
    assert resp.status_code == 200
    assert resp.json() == []
    assert "Link" not in resp.headers


@pytest.mark.parametrize("kind", ["followers", "following"])
def test_follow_list_404_for_unknown_or_soft_deleted_user(db, make_user, kind):
    assert client.get(f"/api/v1/users/ghost-{uuid.uuid4().hex}/{kind}").status_code == 404

    gone = make_user("gone")
    gone.deleted_at = datetime.now(UTC)
    db.commit()
    assert client.get(f"/api/v1/users/{gone.username}/{kind}").status_code == 404


def test_follow_lists_return_ordered_live_users_with_author_ref_fields(db, make_user):
    target = make_user("target")
    older = make_user("older")
    newer = make_user("newer")
    newer.avatar_url = "https://cdn.example/newer.jpg"
    deleted = make_user("deleted")
    deleted.deleted_at = datetime.now(UTC)
    followed_older = make_user("folold")
    followed_newer = make_user("folnew")

    t1 = datetime(2026, 5, 1, 10, 0, tzinfo=UTC)
    t2 = datetime(2026, 5, 2, 10, 0, tzinfo=UTC)
    db.add_all(
        [
            Follow(follower_id=older.id, followed_id=target.id, created_at=t1),
            Follow(follower_id=newer.id, followed_id=target.id, created_at=t2),
            Follow(follower_id=deleted.id, followed_id=target.id, created_at=t2),
            Follow(follower_id=target.id, followed_id=followed_older.id, created_at=t1),
            Follow(follower_id=target.id, followed_id=followed_newer.id, created_at=t2),
            Follow(follower_id=target.id, followed_id=deleted.id, created_at=t2),
        ]
    )
    db.commit()

    followers = client.get(f"/api/v1/users/{target.username}/followers")
    assert followers.status_code == 200
    assert followers.json() == [
        {"id": str(newer.id), "username": newer.username, "avatar_url": newer.avatar_url},
        {"id": str(older.id), "username": older.username, "avatar_url": None},
    ]

    following = client.get(f"/api/v1/users/{target.username}/following")
    assert following.status_code == 200
    assert following.json() == [
        {"id": str(followed_newer.id), "username": followed_newer.username, "avatar_url": None},
        {"id": str(followed_older.id), "username": followed_older.username, "avatar_url": None},
    ]

    profile = client.get(f"/api/v1/users/{target.username}").json()
    assert profile["followers_count"] == 2
    assert profile["following_count"] == 2


@pytest.mark.parametrize("kind", ["followers", "following"])
def test_follow_list_cursor_pagination_and_validation(db, make_user, kind):
    target = make_user("target")
    peers = [make_user(f"peer{i}") for i in range(5)]
    tie = datetime(2026, 5, 10, 12, 0, tzinfo=UTC)
    for i, peer in enumerate(peers):
        # First two share a timestamp to exercise the user-id tiebreaker.
        at = tie if i < 2 else datetime(2026, 5, 10, 12, i, tzinfo=UTC)
        edge = (
            Follow(follower_id=peer.id, followed_id=target.id, created_at=at)
            if kind == "followers"
            else Follow(follower_id=target.id, followed_id=peer.id, created_at=at)
        )
        db.add(edge)
    db.commit()

    walked = _walk({}, f"/api/v1/users/{target.username}/{kind}?limit=2")
    assert len(walked) == 5
    assert [row["id"] for row in walked] == [
        str(p.id)
        for p in sorted(
            peers,
            key=lambda p: (
                tie
                if peers.index(p) < 2
                else datetime(2026, 5, 10, 12, peers.index(p), tzinfo=UTC),
                p.id,
            ),
            reverse=True,
        )
    ]

    capped = client.get(f"/api/v1/users/{target.username}/{kind}?limit={MAX_PAGE_SIZE + 50}")
    assert capped.status_code == 200
    assert len(capped.json()) == 5
    assert "Link" not in capped.headers

    for bad in ("limit=0", "limit=abc", "cursor=garbage"):
        assert client.get(f"/api/v1/users/{target.username}/{kind}?{bad}").status_code == 422

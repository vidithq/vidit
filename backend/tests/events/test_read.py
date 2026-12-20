"""Public read surface for `/geolocations`.

List and filters, `/points` and its cache, detail shape, `bbox` validation.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

import pytest

from app.cache import invalidate_points, point_snapshots
from app.models.conflict import Conflict
from app.models.event import STATUS_DRAFT
from app.models.tag import Tag
from app.services.event_filters import EventFilters, parse_bbox
from tests._fixtures import fake_sha256, make_detection, make_event
from tests.events._helpers import WORLD_BBOX, client

# The parsed twin of ``WORLD_BBOX``, which the cache-key builder keys on.
WORLD_BOUNDS = parse_bbox(WORLD_BBOX)


def test_list_returns_seeded_event(db, author):
    geo = make_event(db, author=author)
    response = client.get("/api/v1/events")
    assert response.status_code == 200
    ids = {row["id"] for row in response.json()}
    assert str(geo.id) in ids


def test_list_excludes_soft_deleted_rows(db, author):
    """Soft-deleted rows never appear on any public read (``deleted_at IS NULL``)."""
    live = make_event(db, author=author)
    dead = make_event(db, author=author, deleted=True)

    response = client.get("/api/v1/events")
    assert response.status_code == 200
    ids = {row["id"] for row in response.json()}
    assert str(live.id) in ids
    assert str(dead.id) not in ids


def test_list_filters_by_free_tag(db, author, free_tag):
    with_tag = make_event(db, author=author, tags=[free_tag])
    without_tag = make_event(db, author=author)

    response = client.get(f"/api/v1/events?tag={free_tag.name}")
    assert response.status_code == 200
    ids = {row["id"] for row in response.json()}
    assert str(with_tag.id) in ids
    assert str(without_tag.id) not in ids


def test_list_filters_by_conflict(db, author, conflict):
    with_conflict = make_event(db, author=author, conflicts=[conflict])
    other = make_event(db, author=author)

    response = client.get(f"/api/v1/events?conflict={conflict.name}")
    assert response.status_code == 200
    ids = {row["id"] for row in response.json()}
    assert str(with_conflict.id) in ids
    assert str(other.id) not in ids


def test_list_conflict_filter_does_not_match_free_tag_of_same_name(db, author):
    """A free tag named like a conflict must not match `?conflict=`.

    Conflict filtering joins the `conflicts` referential, never the tags table.
    """
    free = Tag(name=f"clash-{uuid.uuid4().hex[:8]}")
    db.add(free)
    db.commit()
    geo = make_event(db, author=author, tags=[free])
    try:
        response = client.get(f"/api/v1/events?conflict={free.name}")
        assert response.status_code == 200
        ids = {row["id"] for row in response.json()}
        assert str(geo.id) not in ids
    finally:
        db.execute(Tag.__table__.delete().where(Tag.id == free.id))
        db.commit()


def test_capture_device_filter_matches_any_source_and_ors_within_the_list(db, author):
    """``?capture_device=`` keeps an event when any of its sources has a listed device."""
    mixed = make_event(
        db, author=author, capture_device="smartphone", secondary_source_urls=["https://t.me/c/2"]
    )
    drone = make_event(db, author=author, capture_device="drone")
    satellite = make_event(db, author=author, capture_device="satellite")

    response = client.get(
        "/api/v1/events",
        params={"capture_device": ["smartphone", "drone"], "author": author.username},
    )
    assert response.status_code == 200
    ids = {row["id"] for row in response.json()}
    assert ids == {str(mixed.id), str(drone.id)}
    assert str(satellite.id) not in ids


def test_role_filter_keeps_events_with_a_source_of_that_role(db, author):
    indirect = make_event(db, author=author)
    indirect.event_sources[0].role = "indirect"
    db.commit()
    direct = make_event(db, author=author)

    def ids(roles: list[str]) -> set[str]:
        response = client.get(
            "/api/v1/events/points",
            params={"bbox": WORLD_BBOX, "role": roles, "author": author.username},
        )
        assert response.status_code == 200
        return {row[0] for row in response.json()}

    assert ids(["indirect"]) == {str(indirect.id)}
    assert ids(["direct", "indirect"]) == {str(indirect.id), str(direct.id)}


def test_tag_filter_matches_a_source_tag(db, author, free_tag):
    """``?tag=`` matches a tag on the event or on any of its sources."""
    on_source = make_event(db, author=author)
    on_source.sources[0].tags = [free_tag]
    db.commit()
    on_event = make_event(db, author=author, tags=[free_tag])
    untagged = make_event(db, author=author)

    response = client.get("/api/v1/events", params={"tag": free_tag.name})
    assert response.status_code == 200
    ids = {row["id"] for row in response.json()}
    assert {str(on_source.id), str(on_event.id)} <= ids
    assert str(untagged.id) not in ids


def test_list_filters_by_author_exact_case_insensitive(db, author):
    """`?author=` matches the username exactly (case-insensitive), not as a fragment."""
    geo = make_event(db, author=author)
    response = client.get(f"/api/v1/events?author={author.username.upper()}")
    assert response.status_code == 200
    assert str(geo.id) in {row["id"] for row in response.json()}
    response = client.get(f"/api/v1/events?author={author.username[2:6]}")
    assert response.status_code == 200
    assert str(geo.id) not in {row["id"] for row in response.json()}


def test_list_rejects_author_with_like_meta(author):
    """Junk vectors (`%`, `;`, ...) and over-length input are rejected before the SQL builder."""
    for bad in ("a%", "a\\b", "a;b", "a b", "a'b", "", "a" * 51):
        response = client.get("/api/v1/events", params={"author": bad})
        assert response.status_code == 422, (
            f"expected 422 for author={bad!r}, got {response.status_code}"
        )


def test_points_rejects_author_with_like_meta(author):
    # One ``params=`` dict: httpx replaces the URL query with it, so a query string
    # would drop ``bbox`` and pass on the missing-parameter 422 instead of the guard.
    response = client.get("/api/v1/events/points", params={"bbox": WORLD_BBOX, "author": "a%"})
    assert response.status_code == 422


def test_list_filters_by_event_date_range(db, author):
    early = make_event(db, author=author, occurred_date=date(2026, 1, 1))
    mid = make_event(db, author=author, occurred_date=date(2026, 6, 1))
    late = make_event(db, author=author, occurred_date=date(2026, 12, 1))

    response = client.get(
        "/api/v1/events?occurred_date_from=2026-05-01&occurred_date_to=2026-09-01"
    )
    assert response.status_code == 200
    ids = {row["id"] for row in response.json()}
    assert str(mid.id) in ids
    assert str(early.id) not in ids
    assert str(late.id) not in ids


def test_list_filters_by_status(db, author):
    """`?status=` narrows within the view; repeatable, any-match."""
    located = make_event(db, author=author)
    detected = make_event(db, author=author, status=STATUS_DRAFT)

    response = client.get("/api/v1/events?status=draft")
    assert response.status_code == 200
    ids = {row["id"] for row in response.json()}
    assert str(detected.id) in ids
    assert str(located.id) not in ids

    response = client.get("/api/v1/events?status=draft&status=geolocated")
    assert response.status_code == 200
    ids = {row["id"] for row in response.json()}
    assert str(detected.id) in ids
    assert str(located.id) in ids


def test_list_rejects_unknown_status(author):
    """A `?status=` typo returns 422 at the boundary, never a silent empty."""
    response = client.get("/api/v1/events?status=located")
    assert response.status_code == 422


def test_list_filters_by_bbox(db, author):
    inside = make_event(db, author=author, lat=48.5, lng=34.5)
    outside = make_event(db, author=author, lat=10.0, lng=10.0)

    # Box around Ukraine area, inside=(48.5, 34.5) is inside, (10, 10) is not.
    response = client.get("/api/v1/events?bbox=45.0,30.0,50.0,40.0")
    assert response.status_code == 200
    ids = {row["id"] for row in response.json()}
    assert str(inside.id) in ids
    assert str(outside.id) not in ids


def test_list_filters_media(db, author):
    """``media`` matches a source file or a proof image of that type, as on ``/points``."""
    from app.models.media import Media

    plain = make_event(db, author=author)
    with_video = make_event(db, author=author)
    with_video.sources[0].media = Media(
        sha256=fake_sha256(), storage_url="s3://x/v.mp4", kind="video"
    )
    proof_only = make_event(db, author=author)
    db.add(
        Media(
            sha256=fake_sha256(), event_id=proof_only.id, storage_url="s3://x/p.jpg", kind="image"
        )
    )
    db.commit()

    def ids(**params) -> set[str]:
        response = client.get("/api/v1/events", params={"author": author.username, **params})
        assert response.status_code == 200, response.text
        return {row["id"] for row in response.json()}

    assert ids(media="video") == {str(with_video.id)}
    assert ids(media="image") == {str(proof_only.id)}
    assert ids(media=["image", "video"]) == {str(with_video.id), str(proof_only.id)}
    assert str(plain.id) in ids()
    assert client.get("/api/v1/events", params={"media": "bogus"}).status_code == 422


def test_list_honours_limit(db, author):
    """``limit`` caps the returned page."""
    for _ in range(3):
        make_event(db, author=author)
    response = client.get("/api/v1/events?limit=2")
    assert response.status_code == 200
    # Three matching rows seeded, so the cap is exact, not just an upper bound.
    assert len(response.json()) == 2


def test_detail_returns_full_shape(db, author, free_tag):
    geo = make_event(db, author=author, lat=48.7, lng=34.7, tags=[free_tag])
    response = client.get(f"/api/v1/events/{geo.id}")
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == str(geo.id)
    assert body["title"] == geo.title
    assert body["coords"]["lat"] == pytest.approx(48.7)
    assert body["coords"]["lng"] == pytest.approx(34.7)
    [source] = body["sources"]
    assert (source["role"], source["capture_device"]) == ("direct", "smartphone")
    assert [link["url"] for link in source["links"]] == ["https://example.com/source"]
    assert body["owner"]["username"] == author.username
    # `AuthorRef` field-set guard: the byline renders these fields off this block.
    assert set(body["owner"]) == {
        "id",
        "username",
        "avatar_url",
    }
    assert [g["username"] for g in body["geolocators"]] == []
    assert any(tag["name"] == free_tag.name for tag in body["tags"])


def test_detail_orders_tags_by_name(db, author):
    suffix = uuid.uuid4().hex[:8]
    late = Tag(name=f"zulu-{suffix}")
    early = Tag(name=f"alpha-{suffix}")
    db.add_all([late, early])
    db.commit()
    geo = make_event(db, author=author, tags=[late, early])
    geo.sources[0].tags = [late, early]
    db.commit()

    try:
        body = client.get(f"/api/v1/events/{geo.id}").json()
        expected = [early.name, late.name]
        assert [tag["name"] for tag in body["tags"]] == expected
        assert [tag["name"] for tag in body["sources"][0]["tags"]] == expected
    finally:
        db.execute(Tag.__table__.delete().where(Tag.id.in_([late.id, early.id])))
        db.commit()


def test_detail_404_for_unknown_id():
    response = client.get(f"/api/v1/events/{uuid.uuid4()}")
    assert response.status_code == 404


def test_detail_404_for_soft_deleted_geo(db, author):
    geo = make_event(db, author=author, deleted=True)
    response = client.get(f"/api/v1/events/{geo.id}")
    assert response.status_code == 404, "soft-deleted geo must surface as 404, not the live shape"


def test_points_requires_bbox():
    """No ``bbox``, no payload: a bare ``curl /events/points`` must not return the catalog."""
    response = client.get("/api/v1/events/points")
    assert response.status_code == 422


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "1,2,3",
        "1,2,3,4,5",
        "foo,bar,baz,qux",
        "95.0,0.0,96.0,1.0",
        "0.0,200.0,1.0,201.0",
        "46.0,30.0,44.0,32.0",
        "44.0,32.0,46.0,30.0",
    ],
    ids=[
        "empty",
        "too-few",
        "too-many",
        "non-numeric",
        "latitude-out-of-range",
        "longitude-out-of-range",
        "south-above-north",
        "west-east-of-east",
    ],
)
def test_points_rejects_malformed_bbox(bad):
    """Every ``parse_bbox`` rejection is a 422, an empty ``bbox`` included."""
    response = client.get(f"/api/v1/events/points?bbox={bad}")
    assert response.status_code == 422, f"expected 422 for bbox={bad!r}"


def test_points_filters_by_bbox(db, author):
    """The viewport, not the catalog, decides what comes back."""
    inside = make_event(db, author=author, lat=48.5, lng=34.5)
    outside = make_event(db, author=author, lat=10.0, lng=10.0)

    response = client.get("/api/v1/events/points?bbox=45.0,30.0,50.0,40.0")
    assert response.status_code == 200
    ids = {row[0] for row in response.json()}
    assert str(inside.id) in ids
    assert str(outside.id) not in ids


def test_points_cache_keys_on_bbox(db, author):
    """Two viewports must not share a cache entry (``bbox`` is part of the key)."""
    make_event(db, author=author, lat=48.5, lng=34.5)
    make_event(db, author=author, lat=10.0, lng=10.0)

    ukraine = client.get("/api/v1/events/points?bbox=45.0,30.0,50.0,40.0")
    africa = client.get("/api/v1/events/points?bbox=5.0,5.0,15.0,15.0")
    assert ukraine.headers.get("x-cache") == "MISS"
    assert africa.headers.get("x-cache") == "MISS", "a different viewport must MISS"
    assert ukraine.content != africa.content
    assert client.get("/api/v1/events/points?bbox=45.0,30.0,50.0,40.0").headers["x-cache"] == "HIT"


def test_points_cache_hits_across_one_grid_cell(db, author):
    """Two viewports inside one grid cell share a cache entry.

    ``snap_bbox`` grows each box onto the server grid before keying, so client
    jitter cannot evict the LRU.
    """
    make_event(db, author=author, lat=48.5, lng=34.5)

    first = client.get("/api/v1/events/points?bbox=45.01,30.01,49.99,39.99")
    second = client.get("/api/v1/events/points?bbox=45.02,30.02,49.98,39.98")
    assert first.headers.get("x-cache") == "MISS"
    assert second.headers.get("x-cache") == "HIT", "same grid cell must share an entry"
    assert first.content == second.content


def test_points_returns_compact_shape(db, author):
    geo = make_event(db, author=author, lat=48.5, lng=34.5)
    response = client.get(f"/api/v1/events/points?bbox={WORLD_BBOX}")
    assert response.status_code == 200
    body = response.json()
    matching = [row for row in body if row[0] == str(geo.id)]
    assert len(matching) == 1
    row = matching[0]
    assert len(row) == 6  # [id, lat, lng, occurred_date, submitted_date, detected]
    assert row[1] == pytest.approx(48.5)
    assert row[2] == pytest.approx(34.5)
    assert row[3] == geo.occurred_date.isoformat()  # ISO YYYY-MM-DD for the timeline
    assert row[4] == geo.created_at.date().isoformat()  # submitted (created_at) day
    assert row[5] == 0  # submitted row → not marked detected


def test_points_null_event_date_serialises_as_null(db, author):
    """A dateless geolocation reaches the map as ``null`` (``.isoformat()`` on None 500ed)."""
    geo = make_event(db, author=author, title="Dateless geo", occurred_date=None, source_url=None)

    response = client.get(f"/api/v1/events/points?bbox={WORLD_BBOX}")
    assert response.status_code == 200
    row = next(r for r in response.json() if r[0] == str(geo.id))
    assert row[3] is None
    assert row[4] == geo.created_at.date().isoformat()


def test_points_excludes_soft_deleted(db, author):
    live = make_event(db, author=author)
    dead = make_event(db, author=author, deleted=True)
    response = client.get(f"/api/v1/events/points?bbox={WORLD_BBOX}")
    ids = {row[0] for row in response.json()}
    assert str(live.id) in ids
    assert str(dead.id) not in ids


def test_detected_row_renders_marked_across_surfaces(db, author):
    geo = make_detection(db, author=author, title="Detected geo", source_url=None)

    # /points: the compact map payload marks it with the detected flag.
    points = client.get(f"/api/v1/events/points?bbox={WORLD_BBOX}").json()
    point = next(r for r in points if r[0] == str(geo.id))
    assert point[5] == 1

    # Detail: status + the distinct origin and origin_url provenance link.
    detail = client.get(f"/api/v1/events/{geo.id}").json()
    assert detail["status"] == "draft"
    assert detail["origin"] == "x_bot"
    assert detail["origin_url"] == "https://x.com/a/status/1"

    # List card: carries status too.
    listing = client.get("/api/v1/events").json()
    item = next(i for i in listing if i["id"] == str(geo.id))
    assert item["status"] == "draft"


def test_points_cache_keys_on_filter_combination(db, author, free_tag):
    """Different filter combos must miss independently, not share a cached response."""
    make_event(db, author=author, tags=[free_tag])
    make_event(db, author=author)

    unfiltered = client.get(f"/api/v1/events/points?bbox={WORLD_BBOX}")
    filtered = client.get(f"/api/v1/events/points?bbox={WORLD_BBOX}&tag={free_tag.name}")
    assert unfiltered.headers.get("x-cache") == "MISS"
    assert filtered.headers.get("x-cache") == "MISS", "different filter must MISS"
    assert len(filtered.json()) < len(unfiltered.json())


def test_points_filters_media(db, author):
    """``media`` matches a source file or a proof image of that type."""
    from app.models.media import Media

    plain = make_event(db, author=author, lat=40.0, lng=40.0)
    with_video = make_event(db, author=author, lat=41.0, lng=41.0)
    with_video.sources[0].media = Media(
        sha256=fake_sha256(), storage_url="s3://x/v.mp4", kind="video"
    )
    proof_only = make_event(db, author=author, lat=42.0, lng=42.0)
    db.add(
        Media(
            sha256=fake_sha256(), event_id=proof_only.id, storage_url="s3://x/p.jpg", kind="image"
        )
    )
    db.commit()

    def ids(query: str) -> set[str]:
        url = f"/api/v1/events/points?bbox={WORLD_BBOX}&author={author.username}&{query}"
        return {row[0] for row in client.get(url).json()}

    assert ids("media=video") == {str(with_video.id)}
    assert ids("media=image") == {str(proof_only.id)}
    assert str(plain.id) not in ids("media=image&media=video")

    # A junk media value is rejected (422), not silently treated as "no match".
    assert client.get(f"/api/v1/events/points?bbox={WORLD_BBOX}&media=bogus").status_code == 422


def _snapshot_part(part: str, query: str = "", **headers: str):
    return client.get(f"/api/v1/events/points/{part}{query}", headers=headers)


def test_point_snapshot_lists_columns_and_ids_in_one_order(db, author):
    geo = make_event(db, author=author, lat=48.123456789, lng=34.5)
    detected = make_detection(db, author=author, title="Detected geo", source_url=None)

    columns = _snapshot_part("columns").json()
    ids = _snapshot_part("ids").json()

    assert columns["version"] == ids["version"]
    for name in ("lat", "lng", "occurred_date", "added_date", "draft"):
        assert len(columns[name]) == len(ids["ids"]), name
    row = ids["ids"].index(str(geo.id))
    assert columns["lat"][row] == 48.123457, "coordinates round to 6 decimals"
    assert columns["lng"][row] == 34.5
    assert columns["occurred_date"][row] == geo.occurred_date.isoformat()
    assert columns["added_date"][row] == geo.created_at.date().isoformat()
    assert columns["draft"][row] == 0
    assert columns["draft"][ids["ids"].index(str(detected.id))] == 1


def test_point_snapshot_needs_no_bbox_and_leaves_out_what_points_leaves_out(db, author):
    live = make_event(db, author=author)
    dead = make_event(db, author=author, deleted=True)
    dateless = make_event(db, author=author, occurred_date=None, source_url=None)

    ids = _snapshot_part("ids").json()["ids"]
    columns = _snapshot_part("columns").json()

    assert str(live.id) in ids
    assert str(dead.id) not in ids
    assert columns["occurred_date"][ids.index(str(dateless.id))] is None


def test_point_snapshot_keys_on_filter_combination(db, author, free_tag):
    tagged = make_event(db, author=author, tags=[free_tag])
    make_event(db, author=author)

    unfiltered = _snapshot_part("ids")
    filtered = _snapshot_part("ids", f"?tag={free_tag.name}")

    assert unfiltered.headers["x-cache"] == "MISS"
    assert filtered.headers["x-cache"] == "MISS", "different filter must MISS"
    assert filtered.json()["ids"] == [str(tagged.id)]
    assert _snapshot_part("columns", f"?tag={free_tag.name}").headers["x-cache"] == "HIT", (
        "the columns and the ids of one filter set share an entry"
    )


def test_point_snapshot_answers_304_until_the_points_change(db, author):
    make_event(db, author=author)
    first = _snapshot_part("columns")
    assert first.headers["cache-control"] == "public, no-cache"

    unchanged = _snapshot_part("columns", **{"If-None-Match": first.headers["etag"]})
    assert unchanged.status_code == 304
    assert unchanged.content == b""

    # A rebuild of the same points keeps the version.
    invalidate_points()
    rebuilt = _snapshot_part("columns", **{"If-None-Match": first.headers["etag"]})
    assert rebuilt.headers["x-cache"] == "MISS"
    assert rebuilt.status_code == 304

    make_event(db, author=author)
    invalidate_points()
    changed = _snapshot_part("columns", **{"If-None-Match": first.headers["etag"]})
    assert changed.status_code == 200
    assert changed.headers["etag"] != first.headers["etag"]


def test_point_snapshot_outlives_a_write_for_its_minimum_age(db, author, monkeypatch):
    make_event(db, author=author)
    first = _snapshot_part("ids")
    assert first.headers["x-cache"] == "MISS"

    monkeypatch.setattr(point_snapshots, "_min_age", 60)
    make_event(db, author=author)
    invalidate_points()
    recent = _snapshot_part("ids")
    assert recent.headers["x-cache"] == "STALE"
    assert recent.content == first.content

    monkeypatch.setattr(point_snapshots, "_min_age", 0)
    rebuilt = _snapshot_part("ids")
    assert rebuilt.headers["x-cache"] == "MISS"
    assert len(rebuilt.json()["ids"]) == len(first.json()["ids"]) + 1


def test_point_snapshot_serves_plain_json_to_a_reader_without_gzip(db, author):
    geo = make_event(db, author=author)

    compressed = _snapshot_part("ids")
    plain = _snapshot_part("ids", **{"Accept-Encoding": "identity"})

    assert compressed.headers["content-encoding"] == "gzip"
    assert "content-encoding" not in plain.headers
    assert str(geo.id) in plain.json()["ids"]
    assert plain.json() == compressed.json()


def _points_key(**filters) -> str:
    from app.services.events.queries import _points_cache_key

    return _points_cache_key(WORLD_BOUNDS, EventFilters(**filters))


@pytest.mark.parametrize(
    "filters",
    [
        {"conflict": ["x"]},
        {"capture_device": ["x"]},
        {"role": ["x"]},
        {"tag": ["x"]},
        {"occurred_date_from": "2024-01-01"},
        {"occurred_date_to": "2024-01-01"},
        {"submitted_from": "2024-01-01"},
        {"submitted_to": "2024-01-01"},
        {"author": "x"},
        {"media": ["video"]},
        {"approved": True},
        {"approved_by": "x"},
    ],
    ids=lambda filters: next(iter(filters)),
)
def test_points_cache_key_covers_each_filter(filters):
    assert _points_key(**filters) != _points_key()
    assert _points_key(**filters) == _points_key(**filters)


def test_points_cache_key_keeps_values_in_their_bucket():
    """The same values spread over other buckets give another key."""
    assert _points_key(conflict=["a"], tag=["b"]) != _points_key(conflict=["b"], tag=["a"])
    assert _points_key(conflict=["a"], tag=["b"]) != _points_key(conflict=["a", "b"])


@pytest.mark.parametrize("bucket", ["conflict", "capture_device", "role", "tag"])
def test_points_cache_key_is_list_order_insensitive(bucket):
    """``?bucket=a&bucket=b`` and ``?bucket=b&bucket=a`` hit the same cache entry."""
    assert _points_key(**{bucket: ["alpha", "beta"]}) == _points_key(**{bucket: ["beta", "alpha"]})


@pytest.mark.parametrize("field", ["author", "approved_by"])
def test_points_cache_key_ignores_approver_case(field):
    assert _points_key(**{field: "Alice"}) == _points_key(**{field: "alice"})


def test_points_projects_created_at_date_in_utc(db, author):
    import orjson
    from fastapi import Request
    from sqlalchemy import text

    from app.database import SessionLocal
    from app.routers.events.read import list_points

    geo = make_event(db, author=author)
    geo.created_at = datetime(2026, 5, 2, 1, 0, tzinfo=UTC)
    db.commit()

    session = SessionLocal()
    try:
        session.execute(text("SET TIME ZONE 'America/New_York'"))
        request = Request(
            {"type": "http", "method": "GET", "path": "/api/v1/events/points", "headers": []}
        )
        response = list_points(
            request=request,
            filters=EventFilters(author=author.username),
            db=session,
            bbox=WORLD_BBOX,
        )
        points = orjson.loads(response.body)
        point = next(row for row in points if row[0] == str(geo.id))
        assert point[4] == "2026-05-02"
    finally:
        session.close()


def test_points_or_within_free_tag_list(db, author):
    """Multiple ``?tag=`` values match geos carrying ANY listed tag (OR, not AND)."""
    tag_a = Tag(name=f"a-{uuid.uuid4().hex[:8]}")
    tag_b = Tag(name=f"b-{uuid.uuid4().hex[:8]}")
    db.add_all([tag_a, tag_b])
    db.commit()

    geo_a = make_event(db, author=author, tags=[tag_a])
    geo_b = make_event(db, author=author, tags=[tag_b])
    geo_none = make_event(db, author=author)

    try:
        response = client.get(
            f"/api/v1/events/points?bbox={WORLD_BBOX}&tag={tag_a.name}&tag={tag_b.name}"
        )
        assert response.status_code == 200
        ids = {row[0] for row in response.json()}
        assert str(geo_a.id) in ids
        assert str(geo_b.id) in ids
        assert str(geo_none.id) not in ids
    finally:
        db.execute(Tag.__table__.delete().where(Tag.id.in_([tag_a.id, tag_b.id])))
        db.commit()


def test_points_or_within_conflict_list(db, author):
    """Multiple ``?conflict=`` values match geos in ANY listed conflict (OR within the list)."""
    conflict_a = Conflict(name=f"ca-{uuid.uuid4().hex[:8]}", is_ongoing=True, origin="manual")
    conflict_b = Conflict(name=f"cb-{uuid.uuid4().hex[:8]}", is_ongoing=True, origin="manual")
    free_same_name = Tag(name=conflict_a.name + "-free")
    db.add_all([conflict_a, conflict_b, free_same_name])
    db.commit()

    geo_a = make_event(db, author=author, conflicts=[conflict_a])
    geo_b = make_event(db, author=author, conflicts=[conflict_b])
    geo_none = make_event(db, author=author, tags=[free_same_name])

    try:
        response = client.get(
            f"/api/v1/events/points?bbox={WORLD_BBOX}&conflict={conflict_a.name}&conflict={conflict_b.name}"
        )
        assert response.status_code == 200
        ids = {row[0] for row in response.json()}
        assert str(geo_a.id) in ids
        assert str(geo_b.id) in ids
        assert str(geo_none.id) not in ids
    finally:
        db.execute(
            Conflict.__table__.delete().where(Conflict.id.in_([conflict_a.id, conflict_b.id]))
        )
        db.execute(Tag.__table__.delete().where(Tag.id == free_same_name.id))
        db.commit()


def test_points_and_across_conflict_and_tag(db, author):
    """``?conflict=X&tag=Y`` returns the intersection (AND across buckets, not a union)."""
    conflict = Conflict(name=f"conf-{uuid.uuid4().hex[:8]}", is_ongoing=True, origin="manual")
    free = Tag(name=f"free-{uuid.uuid4().hex[:8]}")
    db.add_all([conflict, free])
    db.commit()

    matching = make_event(db, author=author, tags=[free], conflicts=[conflict])
    conflict_only = make_event(db, author=author, conflicts=[conflict])
    free_only = make_event(db, author=author, tags=[free])

    try:
        response = client.get(
            f"/api/v1/events/points?bbox={WORLD_BBOX}&conflict={conflict.name}&tag={free.name}"
        )
        assert response.status_code == 200
        ids = {row[0] for row in response.json()}
        assert str(matching.id) in ids
        assert str(conflict_only.id) not in ids
        assert str(free_only.id) not in ids
    finally:
        db.execute(Conflict.__table__.delete().where(Conflict.id == conflict.id))
        db.execute(Tag.__table__.delete().where(Tag.id == free.id))
        db.commit()


def test_points_single_tag_value_back_compat(db, author, free_tag):
    """A single ``?tag=X`` (parsed to ``["X"]``) works with the list-shaped filter."""
    geo = make_event(db, author=author, tags=[free_tag])
    make_event(db, author=author)

    response = client.get(f"/api/v1/events/points?bbox={WORLD_BBOX}&tag={free_tag.name}")
    assert response.status_code == 200
    ids = {row[0] for row in response.json()}
    assert str(geo.id) in ids


# An empty ``bbox`` reads as "filter omitted" on ``/events``, so it is not a malformed shape here.


@pytest.mark.parametrize(
    "bad", ["1,2,3", "46.0,30.0,44.0,32.0"], ids=["too-few-values", "inverted"]
)
def test_bbox_malformed_returns_422(bad):
    """The list route shares the bbox parser; its table sits on the points tests."""
    response = client.get(f"/api/v1/events?bbox={bad}")
    assert response.status_code == 422, f"expected 422 for bbox={bad!r}"

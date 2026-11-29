"""End-to-end tests for ``GET /users/{username}/stats``.

The profile insights aggregation:

* An empty profile returns zeros and an empty activity row.
* A mixed profile splits by status, counts media (sources' files and proof
  images), and tallies conflicts and source kinds (once per event and kind).
* The source-host breakdown reads each event's first source's first link, folds
  ``www.``, keeps the top ``TOP_N`` hosts, tips the rest into
  ``other_hosts_count``, counts source-less events in ``no_source_count``, and
  adds up to ``total_events``.
* The activity row spans the analyst's earliest to latest event date, one
  zero-filled bucket per month, cut to the ``MAX_ACTIVITY_YEARS`` latest years,
  both ends clamped to today (a mistyped future year cannot push real events out).
* Every aggregate covers visible ``geolocated`` and ``detected`` events only;
  soft-deleted, ``requested`` and ``closed`` rows take no part.
* Unknown and soft-deleted usernames 404 like the profile.
"""

from __future__ import annotations

import functools
from datetime import UTC, date, datetime, timedelta

import pytest

from app.models.event import (
    STATUS_CLOSED,
    STATUS_DETECTED,
    STATUS_GEOLOCATED,
    STATUS_REQUESTED,
)
from app.models.source import EventSource, Source, SourceLink
from tests._fixtures import client, make_event


def _month_str(d: date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


# The stats read a null capture_device as unset and a dateless row as off the activity row.
_make_geo = functools.partial(make_event, capture_device=None, occurred_date=None)


# Tests


def test_stats_empty_profile_all_zeros(live_user):
    response = client.get(f"/api/v1/users/{live_user.username}/stats")
    assert response.status_code == 200
    body = response.json()
    assert body["geolocated_count"] == 0
    assert body["detected_count"] == 0
    assert body["total_events"] == 0
    assert body["media_count"] == 0
    assert body["top_conflicts"] == []
    assert body["capture_devices"] == []
    assert body["source_hosts"] == []
    assert body["other_hosts_count"] == 0
    assert body["no_source_count"] == 0
    # No event, no span: the grid is empty, not a window of zeros.
    assert body["activity"] == []


def test_stats_mixed_profile(db, live_user, conflict, free_tag):
    today = datetime.now(UTC).date()
    _make_geo(
        db,
        author=live_user,
        conflicts=[conflict],
        tags=[free_tag],
        with_media=True,
        capture_device="drone",
        occurred_date=today,
    )
    _make_geo(db, author=live_user, conflicts=[conflict], with_media=True, occurred_date=today)
    _make_geo(db, author=live_user, status=STATUS_DETECTED, occurred_date=today)

    response = client.get(f"/api/v1/users/{live_user.username}/stats")
    assert response.status_code == 200
    body = response.json()
    assert body["geolocated_count"] == 2
    assert body["detected_count"] == 1
    assert body["total_events"] == 3
    assert body["media_count"] == 2
    assert body["top_conflicts"] == [{"name": conflict.name, "count": 2}]
    assert body["capture_devices"] == [{"name": "drone", "count": 1}]
    assert body["source_hosts"] == [{"name": "example.com", "count": 3}]
    assert body["activity"] == [{"period": _month_str(today), "count": 3}]


def test_stats_activity_spans_the_analysts_own_dates(db, live_user):
    """The row runs earliest to latest event date, zero-filled between, with no bucket keyed off today."""
    _make_geo(db, author=live_user, occurred_date=date(2025, 3, 9))
    _make_geo(db, author=live_user, occurred_date=date(2025, 3, 22))
    _make_geo(db, author=live_user, occurred_date=date(2025, 6, 1))

    body = client.get(f"/api/v1/users/{live_user.username}/stats").json()
    assert body["activity"] == [
        {"period": "2025-03", "count": 2},
        {"period": "2025-04", "count": 0},
        {"period": "2025-05", "count": 0},
        {"period": "2025-06", "count": 1},
    ]


def test_stats_activity_undated_events_stay_out_of_the_row(db, live_user):
    """A dateless event lands in no bucket and does not stretch the span, but counts in the status split."""
    _make_geo(db, author=live_user, occurred_date=None)
    _make_geo(db, author=live_user, occurred_date=date(2025, 3, 9))

    body = client.get(f"/api/v1/users/{live_user.username}/stats").json()
    assert body["total_events"] == 2
    assert body["activity"] == [{"period": "2025-03", "count": 1}]


def test_stats_activity_no_dated_events_at_all(db, live_user):
    _make_geo(db, author=live_user, occurred_date=None)

    body = client.get(f"/api/v1/users/{live_user.username}/stats").json()
    assert body["total_events"] == 1
    assert body["activity"] == []


def test_stats_activity_keeps_month_granularity_over_a_long_span(db, live_user):
    """A multi-year span stays month by month: more rows, never coarser cells."""
    _make_geo(db, author=live_user, occurred_date=date(2022, 3, 1))
    _make_geo(db, author=live_user, occurred_date=date(2026, 7, 4))

    row = client.get(f"/api/v1/users/{live_user.username}/stats").json()["activity"]
    assert row[0] == {"period": "2022-03", "count": 1}
    assert row[-1] == {"period": "2026-07", "count": 1}
    assert len(row) == (2026 - 2022) * 12 + 7 - 3 + 1
    assert all(bucket["count"] == 0 for bucket in row[1:-1])


def test_stats_activity_caps_the_span_at_ten_calendar_years(db, live_user):
    """Past ten year rows the grid keeps its recent end, starting at January of the oldest
    year shown. Dropped events still count in the totals."""
    _make_geo(db, author=live_user, occurred_date=date(1990, 5, 1))
    _make_geo(db, author=live_user, occurred_date=date(2026, 3, 3))

    body = client.get(f"/api/v1/users/{live_user.username}/stats").json()
    row = body["activity"]
    assert row[0] == {"period": "2017-01", "count": 0}
    assert row[-1] == {"period": "2026-03", "count": 1}
    assert len(row) == 9 * 12 + 3
    assert body["total_events"] == 2


def test_stats_activity_ignores_a_future_occurred_date(db, live_user):
    """A future date takes no bucket and cannot drag the window.

    The ten year cap anchors on the late end, so an un-clamped typo (``2925`` for
    ``2025``) would open the grid on 2916 to 2925 and blank it. The row still
    counts in the status split.
    """
    today = datetime.now(UTC).date()
    real = date(today.year - 1, 3, 1)
    _make_geo(db, author=live_user, occurred_date=real)
    _make_geo(db, author=live_user, occurred_date=date(2925, 6, 1))

    body = client.get(f"/api/v1/users/{live_user.username}/stats").json()
    assert body["total_events"] == 2
    assert body["geolocated_count"] == 2
    # The window runs from the real event to today, not out to 2925.
    row = body["activity"]
    assert row[0] == {"period": _month_str(real), "count": 1}
    assert row[-1]["period"] == _month_str(today)
    assert sum(bucket["count"] for bucket in row) == 1


def test_stats_activity_all_future_dates_draw_no_grid(db, live_user):
    """Only future dates leave no coverage to draw: the grid is empty."""
    _make_geo(db, author=live_user, occurred_date=date(2925, 6, 1))

    body = client.get(f"/api/v1/users/{live_user.username}/stats").json()
    assert body["total_events"] == 1
    assert body["activity"] == []


def test_stats_excludes_soft_deleted_events(db, live_user, conflict):
    today = datetime.now(UTC).date()
    _make_geo(db, author=live_user, occurred_date=today)
    _make_geo(
        db,
        author=live_user,
        conflicts=[conflict],
        capture_device="drone",
        with_media=True,
        deleted=True,
        occurred_date=today,
    )

    body = client.get(f"/api/v1/users/{live_user.username}/stats").json()
    assert body["geolocated_count"] == 1
    assert body["total_events"] == 1
    assert body["media_count"] == 0
    assert body["top_conflicts"] == []
    assert body["capture_devices"] == []
    assert body["source_hosts"] == [{"name": "example.com", "count": 1}]
    assert body["activity"] == [{"period": _month_str(today), "count": 1}]


def test_stats_excludes_requested_calls_for_help(db, live_user, conflict):
    """A ``requested`` row is an open call, not documented work: no aggregate counts it."""
    _make_geo(db, author=live_user, occurred_date=date(2025, 4, 2))
    _make_geo(
        db,
        author=live_user,
        status=STATUS_REQUESTED,
        conflicts=[conflict],
        capture_device="drone",
        with_media=True,
        occurred_date=date(2025, 9, 9),
        source_url="https://requested.example/post",
    )

    body = client.get(f"/api/v1/users/{live_user.username}/stats").json()
    assert body["total_events"] == 1
    assert body["media_count"] == 0
    assert body["top_conflicts"] == []
    assert body["capture_devices"] == []
    assert body["source_hosts"] == [{"name": "example.com", "count": 1}]
    assert body["activity"] == [{"period": "2025-04", "count": 1}]


@pytest.mark.parametrize(
    ("before_closed_status", "source_url"),
    [
        # A detection closed as a duplicate or rejected, with no source.
        (STATUS_DETECTED, None),
        (STATUS_GEOLOCATED, "https://retracted.example/post"),
        (STATUS_REQUESTED, "https://withdrawn.example/post"),
    ],
)
def test_stats_excludes_closed_rows(db, live_user, conflict, before_closed_status, source_url):
    """A ``closed`` row (duplicate, rejected detection, retraction, withdrawn ask) moves no figure."""
    _make_geo(db, author=live_user, occurred_date=date(2025, 4, 2))
    _make_geo(
        db,
        author=live_user,
        status=STATUS_CLOSED,
        before_closed_status=before_closed_status,
        conflicts=[conflict],
        capture_device="drone",
        with_media=True,
        occurred_date=date(2025, 9, 9),
        source_url=source_url,
    )

    body = client.get(f"/api/v1/users/{live_user.username}/stats").json()
    assert body["geolocated_count"] == 1
    assert body["detected_count"] == 0
    assert body["total_events"] == 1
    assert body["media_count"] == 0
    assert body["top_conflicts"] == []
    assert body["capture_devices"] == []
    assert body["source_hosts"] == [{"name": "example.com", "count": 1}]
    assert body["other_hosts_count"] == 0
    assert body["no_source_count"] == 0
    assert body["activity"] == [{"period": "2025-04", "count": 1}]


def test_stats_counts_an_open_detection(db, live_user, conflict):
    """An open ``detected`` row stays in every aggregate, source-less included."""
    _make_geo(
        db,
        author=live_user,
        status=STATUS_DETECTED,
        conflicts=[conflict],
        capture_device="drone",
        with_media=True,
        occurred_date=date(2025, 4, 2),
        source_url=None,
    )

    body = client.get(f"/api/v1/users/{live_user.username}/stats").json()
    assert body["detected_count"] == 1
    assert body["total_events"] == 1
    assert body["media_count"] == 1
    assert body["top_conflicts"] == [{"name": conflict.name, "count": 1}]
    assert body["capture_devices"] == [{"name": "drone", "count": 1}]
    assert body["no_source_count"] == 1
    assert body["activity"] == [{"period": "2025-04", "count": 1}]


# ── Source hosts ──────────────────────────────────────────────────────────


def test_stats_source_hosts_fold_www_and_rank_by_count(db, live_user):
    """The host is lower-cased and a leading ``www.`` dropped, so one platform is one
    entry. Ties break on the host name."""
    for path in range(3):
        _make_geo(db, author=live_user, source_url=f"https://x.com/a/status/{path}")
    _make_geo(db, author=live_user, source_url="https://www.tiktok.com/@a/video/1")
    _make_geo(db, author=live_user, source_url="https://TikTok.com/@a/video/2")
    _make_geo(db, author=live_user, source_url="https://t.me/chan/7")

    body = client.get(f"/api/v1/users/{live_user.username}/stats").json()
    assert body["source_hosts"] == [
        {"name": "x.com", "count": 3},
        {"name": "tiktok.com", "count": 2},
        {"name": "t.me", "count": 1},
    ]
    assert body["other_hosts_count"] == 0
    assert body["no_source_count"] == 0


def test_stats_source_hosts_merge_a_platforms_aliases(db, live_user):
    """A platform's aliases sum into its canonical host; an unknown host is untouched."""
    _make_geo(db, author=live_user, source_url="https://x.com/a/status/1")
    _make_geo(db, author=live_user, source_url="https://twitter.com/a/status/2")
    _make_geo(db, author=live_user, source_url="https://mobile.twitter.com/a/status/3")
    _make_geo(db, author=live_user, source_url="https://youtu.be/abc")
    _make_geo(db, author=live_user, source_url="https://m.youtube.com/watch?v=def")
    _make_geo(db, author=live_user, source_url="https://telegram.me/chan/7")
    _make_geo(db, author=live_user, source_url="https://unknown.example/1")

    body = client.get(f"/api/v1/users/{live_user.username}/stats").json()
    assert body["source_hosts"] == [
        {"name": "x.com", "count": 3},
        {"name": "youtube.com", "count": 2},
        {"name": "t.me", "count": 1},
        {"name": "unknown.example", "count": 1},
    ]
    assert body["other_hosts_count"] == 0


def test_stats_source_hosts_cut_to_five_after_merging(db, live_user):
    """Aliases merge before the ``TOP_N`` cut: ``x.com`` and ``twitter.com`` each tie the
    tail, and as one platform they rank third."""
    for rank, count in enumerate([5, 4, 3, 2, 1]):
        for i in range(count):
            _make_geo(db, author=live_user, source_url=f"https://host{rank}.example/{i}")
    for i in range(2):
        _make_geo(db, author=live_user, source_url=f"https://x.com/a/status/{i}")
        _make_geo(db, author=live_user, source_url=f"https://twitter.com/a/status/{i}")

    body = client.get(f"/api/v1/users/{live_user.username}/stats").json()
    assert body["source_hosts"] == [
        {"name": "host0.example", "count": 5},
        {"name": "host1.example", "count": 4},
        {"name": "x.com", "count": 4},
        {"name": "host2.example", "count": 3},
        {"name": "host3.example", "count": 2},
    ]
    assert body["other_hosts_count"] == 1


def test_stats_source_hosts_keep_five_and_tip_the_tail_into_other(db, live_user):
    """Named segments stop at ``TOP_N``; the rest land in ``other_hosts_count``
    (boundary: five hosts name themselves, six do not)."""
    # Descending counts keep the ranking unambiguous.
    for rank, count in enumerate([6, 5, 4, 3, 2, 1]):
        for i in range(count):
            _make_geo(db, author=live_user, source_url=f"https://host{rank}.example/{i}")

    body = client.get(f"/api/v1/users/{live_user.username}/stats").json()
    assert [row["name"] for row in body["source_hosts"]] == [
        "host0.example",
        "host1.example",
        "host2.example",
        "host3.example",
        "host4.example",
    ]
    assert [row["count"] for row in body["source_hosts"]] == [6, 5, 4, 3, 2]
    assert body["other_hosts_count"] == 1
    assert body["no_source_count"] == 0
    assert sum(row["count"] for row in body["source_hosts"]) + body["other_hosts_count"] == 21


def test_stats_source_hosts_count_a_source_less_detection(db, live_user):
    """A source-less detection and an unparseable stored value land in
    ``no_source_count``, so the breakdown adds up to ``total_events``."""
    _make_geo(db, author=live_user, status=STATUS_DETECTED, source_url=None)
    _make_geo(db, author=live_user, status=STATUS_DETECTED, source_url="not a url")
    _make_geo(db, author=live_user, source_url="https://x.com/a/status/1")

    body = client.get(f"/api/v1/users/{live_user.username}/stats").json()
    assert body["source_hosts"] == [{"name": "x.com", "count": 1}]
    assert body["other_hosts_count"] == 0
    assert body["no_source_count"] == 2
    assert (
        sum(row["count"] for row in body["source_hosts"])
        + body["other_hosts_count"]
        + body["no_source_count"]
        == body["total_events"]
    )


def test_stats_source_hosts_read_the_first_sources_first_link(db, live_user):
    """The host of an event is its first source's (in source order) earliest posted link,
    whatever order the rows were written in."""
    early = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)
    _make_geo(
        db,
        author=live_user,
        sources=[
            EventSource(
                role="context",
                position=2,
                source=Source(
                    capture_device=None,
                    links=[SourceLink(url="https://context.example/1")],
                ),
            ),
            EventSource(
                role="direct",
                position=1,
                source=Source(
                    capture_device=None,
                    captured_at=early + timedelta(hours=1),
                    links=[SourceLink(url="https://later-capture.example/1")],
                ),
            ),
            EventSource(
                role="direct",
                position=0,
                source=Source(
                    capture_device=None,
                    captured_at=early,
                    links=[
                        SourceLink(
                            url="https://repost.example/1", posted_at=early + timedelta(days=1)
                        ),
                        SourceLink(url="https://first-post.example/1", posted_at=early),
                    ],
                ),
            ),
        ],
    )

    body = client.get(f"/api/v1/users/{live_user.username}/stats").json()
    assert body["source_hosts"] == [{"name": "first-post.example", "count": 1}]
    assert body["no_source_count"] == 0


def test_stats_media_count_adds_source_files_and_proof_images(db, live_user):
    """A source's file and a proof image count alike; a URL-only source counts nothing."""
    _make_geo(db, author=live_user, with_media=True, proof_images=2)
    _make_geo(db, author=live_user)

    body = client.get(f"/api/v1/users/{live_user.username}/stats").json()
    assert body["media_count"] == 3


def test_stats_capture_devices_count_each_event_once_per_device(db, live_user):
    """Two sources of one event with the same capture device count once; null counts nowhere."""
    _make_geo(
        db,
        author=live_user,
        sources=[
            EventSource(
                role="direct",
                source=Source(
                    capture_device="drone", links=[SourceLink(url="https://a.example/1")]
                ),
            ),
            EventSource(
                role="direct",
                source=Source(
                    capture_device="drone", links=[SourceLink(url="https://a.example/2")]
                ),
            ),
            EventSource(
                role="context",
                source=Source(capture_device=None, links=[SourceLink(url="https://a.example/3")]),
            ),
        ],
    )
    _make_geo(
        db,
        author=live_user,
        sources=[
            EventSource(
                role="direct",
                source=Source(
                    capture_device="drone", links=[SourceLink(url="https://b.example/1")]
                ),
            ),
            EventSource(
                role="indirect",
                source=Source(
                    capture_device="satellite", links=[SourceLink(url="https://b.example/2")]
                ),
            ),
        ],
    )

    body = client.get(f"/api/v1/users/{live_user.username}/stats").json()
    assert body["capture_devices"] == [
        {"name": "drone", "count": 2},
        {"name": "satellite", "count": 1},
    ]


def test_month_keys_uses_utc_date_instead_of_local_date_today(monkeypatch):
    from app.services import user_stats

    class _FakeDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 6, 1, 0, 15, tzinfo=tz or UTC)

    class _FakeDate(date):
        @classmethod
        def today(cls):
            return date(2026, 5, 31)

    monkeypatch.setattr(user_stats, "datetime", _FakeDatetime)
    monkeypatch.setattr(user_stats, "date", _FakeDate)
    assert user_stats._month_keys(date(2026, 5, 1), date(2026, 6, 1)) == ["2026-05", "2026-06"]

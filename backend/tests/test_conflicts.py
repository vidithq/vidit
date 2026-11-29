"""GET /conflicts: full referential vs used-only view, ordering."""

import uuid
from datetime import UTC, datetime

import pytest

from app.models.conflict import CONFLICT_ESCAPE_NAME, Conflict
from app.models.event import Event
from app.models.user import User
from tests._fixtures import client, make_event
from tests.conftest import login_as


@pytest.fixture
def conflicts_pair(db):
    """One ongoing + one ended conflict, cleaned up after."""
    suffix = uuid.uuid4().hex[:8]
    ongoing = Conflict(
        name=f"ongoing-{suffix}",
        wikidata_id=f"Q9{suffix[:6]}1",
        is_ongoing=True,
        origin="sync",
    )
    ended = Conflict(
        name=f"ended-{suffix}",
        wikidata_id=f"Q9{suffix[:6]}2",
        start_year=1990,
        end_year=1995,
        is_ongoing=False,
        origin="seed",
    )
    db.add_all([ongoing, ended])
    db.commit()
    ids = (ongoing.id, ended.id)
    yield ongoing, ended
    db.execute(Conflict.__table__.delete().where(Conflict.id.in_(ids)))
    db.commit()


def test_list_conflicts_returns_full_referential(conflicts_pair):
    ongoing, ended = conflicts_pair
    response = client.get("/api/v1/conflicts")
    assert response.status_code == 200
    by_id = {row["id"]: row for row in response.json()}
    assert str(ongoing.id) in by_id
    assert str(ended.id) in by_id
    row = by_id[str(ended.id)]
    assert row["start_year"] == 1990
    assert row["end_year"] == 1995
    assert row["is_ongoing"] is False
    assert row["tier"] is None  # never synced, tier unknown


def test_list_conflicts_orders_ongoing_first(conflicts_pair):
    response = client.get("/api/v1/conflicts")
    rows = response.json()
    first_ended_pos = next(i for i, r in enumerate(rows) if not r["is_ongoing"])
    assert all(not r["is_ongoing"] for r in rows[first_ended_pos:])


def test_list_conflicts_used_filters_to_live_events(conflicts_pair, db, make_user):
    ongoing, ended = conflicts_pair
    owner = make_user("conf")
    geo = make_event(
        db,
        author=owner,
        lat=50.0,
        lng=30.0,
        title="used-conflict probe",
        occurred_date=datetime.now(UTC).date(),
        conflicts=[ongoing],
        source_url=None,
    )

    try:
        response = client.get("/api/v1/conflicts", params={"used": "true"})
        assert response.status_code == 200
        ids = {row["id"] for row in response.json()}
        assert str(ongoing.id) in ids
        assert str(ended.id) not in ids
    finally:
        db.execute(Event.__table__.delete().where(Event.id == geo.id))
        db.commit()


@pytest.fixture
def suggested_seed(db, make_user):
    """Commits fresh conflicts and events for suggested-conflicts tests, and cleans both up."""
    made_events: list[Event] = []
    made_conflicts: list[Conflict] = []

    def conflicts(*prefixes: str) -> list[Conflict]:
        rows = [
            Conflict(
                name=f"{p}-{uuid.uuid4().hex[:8]}",
                wikidata_id=f"Q8{uuid.uuid4().hex[:7]}",
                is_ongoing=True,
                origin="sync",
            )
            for p in prefixes
        ]
        db.add_all(rows)
        db.commit()
        made_conflicts.extend(rows)
        return rows

    def event(
        owner: User,
        item_conflicts: list[Conflict],
        *,
        deleted: bool = False,
        hidden: bool = False,
    ) -> None:
        made_events.append(
            make_event(
                db,
                author=owner,
                lat=50.0,
                lng=30.0,
                title="suggested-conflict probe",
                occurred_date=datetime.now(UTC).date(),
                conflicts=item_conflicts,
                source_url=None,
                deleted=deleted,
                hidden=hidden,
            )
        )

    me = make_user("confme")
    other = make_user("confother")
    yield me, login_as(client, me), other, conflicts, event

    if made_events:
        db.execute(Event.__table__.delete().where(Event.id.in_([e.id for e in made_events])))
    if made_conflicts:
        db.execute(
            Conflict.__table__.delete().where(Conflict.id.in_([c.id for c in made_conflicts]))
        )
    db.commit()


def _suggested(headers: dict[str, str], **params) -> list[str]:
    response = client.get("/api/v1/conflicts/suggested", headers=headers, params=params)
    assert response.status_code == 200
    return [row["name"] for row in response.json()]


def test_suggested_conflicts_rank_your_own_uses_first(suggested_seed):
    me, headers, other, conflicts, event = suggested_seed
    mine_twice, mine_once, popular = conflicts("mine2", "mine1", "popular")
    event(me, [mine_twice])
    event(me, [mine_twice, mine_once])
    for _ in range(4):
        event(other, [popular])

    names = _suggested(headers, limit=20)
    assert names[:2] == [mine_twice.name, mine_once.name]
    assert popular.name in names


def test_suggested_conflicts_fall_back_to_the_platform(suggested_seed):
    _, headers, other, conflicts, event = suggested_seed
    more, fewer = conflicts("more", "fewer")
    for _ in range(4):
        event(other, [more])
    event(other, [fewer])

    names = _suggested(headers, limit=20)
    assert names.index(more.name) < names.index(fewer.name)


def test_suggested_conflicts_exclude_other_and_non_visible_events(suggested_seed, db):
    me, headers, _, conflicts, event = suggested_seed
    live, on_deleted, on_hidden = conflicts("live", "deleted", "hidden")
    other_row = db.query(Conflict).filter(Conflict.name == CONFLICT_ESCAPE_NAME).first()
    assert other_row is not None
    for _ in range(3):
        event(me, [other_row])
    event(me, [on_deleted], deleted=True)
    event(me, [on_hidden], hidden=True)
    event(me, [live])

    names = _suggested(headers, limit=20)
    assert names[0] == live.name
    assert CONFLICT_ESCAPE_NAME not in names
    assert on_deleted.name not in names
    assert on_hidden.name not in names


def test_suggested_conflicts_respects_limit(suggested_seed):
    me, headers, _, conflicts, event = suggested_seed
    c1, c2, c3, c4 = conflicts("c1", "c2", "c3", "c4")
    for count, row in [(4, c1), (3, c2), (2, c3), (1, c4)]:
        for _ in range(count):
            event(me, [row])

    assert _suggested(headers) == [c1.name, c2.name, c3.name]
    assert _suggested(headers, limit=2) == [c1.name, c2.name]
    assert (
        client.get("/api/v1/conflicts/suggested", headers=headers, params={"limit": 0}).status_code
        == 422
    )
    assert (
        client.get("/api/v1/conflicts/suggested", headers=headers, params={"limit": 21}).status_code
        == 422
    )


def test_suggested_conflicts_require_auth():
    assert client.get("/api/v1/conflicts/suggested").status_code in {401, 403}

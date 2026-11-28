"""HTTP-level concurrency on the publish of a request.

``services/events.save_version`` takes the row lock first, then compares the posted
``version_no`` with the re-read row, so the loser reads the post-lock version 1 and
gets a clean ``409 version_mismatch``. The first test races two independent ``TestClient`` instances (own
DB sessions, as in
``test_registration_pending.py::test_confirm_is_atomic_under_parallel_use``) so the
requests contend for the lock.

The shared-loop test sends both through one client, as production's single uvicorn
process does: a handler that queries on the loop would stall the whole API. The last
test pins ``database.LOCK_TIMEOUT_MS`` and the 409 that answers it.
"""

from __future__ import annotations

import threading
import time
import uuid
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, text

from app.database import LOCK_TIMEOUT_MS, engine
from app.main import app
from app.models.event import (
    STATUS_GEOLOCATED,
    STATUS_REQUESTED,
    Event,
    EventGeolocator,
)
from app.models.media import Media
from app.models.source import EventSource, Source, SourceLink
from app.models.user import User
from app.services.auth import create_access_token, hash_password
from app.services.auth_cookies import CSRF_COOKIE, CSRF_HEADER, SESSION_COOKIE
from app.services.events import form as events_form
from tests._fixtures import fake_sha256
from tests.conftest import TEST_CSRF_TOKEN, login_as
from tests.events._helpers import (
    client,
    source_spec,
    sources_field,
    staged_proof,
)

# Every wait in the shared-loop test is bounded, so a regression fails instead of
# hanging the suite.
_WAIT_S = 30
# How long ``/health`` may take while a writer waits on the row lock: well
# under the lock timeout, which is how long a stuck loop stays stuck.
_PROBE_S = LOCK_TIMEOUT_MS / 1000 / 2

_POST_URL = "https://example.com/post"


@pytest.fixture
def third_user(db):
    """Either racer can win and become ``owner_id``, so teardown needs the full owner_id
    / requested_by_id sweep from conftest."""
    user = User(
        username=f"race{uuid.uuid4().hex[:8]}",
        email=f"race-{uuid.uuid4().hex}@example.com",
        password_hash=hash_password("password123"),
    )
    db.add(user)
    db.commit()
    user_id = user.id
    yield user
    db.expire_all()
    db.query(EventGeolocator).filter(EventGeolocator.user_id == user_id).delete(
        synchronize_session=False
    )
    db.query(Event).filter(Event.owner_id == user_id).delete(synchronize_session=False)
    db.query(Event).filter(Event.requested_by_id == user_id).delete(synchronize_session=False)
    db.query(User).filter(User.id == user_id).delete(synchronize_session=False)
    db.commit()


def _make_requested_with_media(db, *, author):
    """A ``requested`` event with one filed source; a local copy of
    ``test_requests.py::_make_request``."""
    now = datetime.now(UTC)
    request = Event(
        owner_id=author.id,
        requested_by_id=author.id,
        title="Race target",
        status=STATUS_REQUESTED,
        requested_at=now,
    )
    request.event_sources = [
        EventSource(
            role="direct",
            position=0,
            source=Source(
                capture_device=None,
                links=[
                    SourceLink(url=_POST_URL, posted_at=datetime(2026, 5, 1, 12, 0, tzinfo=UTC))
                ],
                media=Media(
                    sha256=fake_sha256(),
                    storage_url=(
                        f"http://localhost:8000/local-storage/request_uploads/{uuid.uuid4()}/x.jpg"
                    ),
                    kind="image",
                ),
            ),
        )
    ]
    db.add(request)
    db.commit()
    db.refresh(request)
    return request


def _fulfilment_body(conflict, request: Event, fulfiller: User, *, title: str) -> dict[str, object]:
    """The fulfilment JSON body, keeping the requester's source by ``id`` with its file."""
    [source] = request.sources
    return {
        "title": title,
        "lat": 48.5,
        "lng": 34.5,
        "occurred_date": "2026-05-01",
        "version_no": 0,
        "conflict_ids": [str(conflict.id)],
        "proof": staged_proof(fulfiller),
        "sources": sources_field(
            source_spec(_POST_URL, id=str(source.id), media_id=str(source.media.id))
        ),
    }


def test_concurrent_geolocate_exactly_one_wins(db, author, second_user, third_user, conflict):
    """Two analysts fulfil one open request at once: exactly one 200, the other a clean
    ``409 version_mismatch``, never a 500 or two winners."""
    request = _make_requested_with_media(db, author=author)
    request_id = request.id
    body_second = _fulfilment_body(conflict, request, second_user, title="Fulfilled by second_user")
    body_third = _fulfilment_body(conflict, request, third_user, title="Fulfilled by third_user")

    statuses: list[int] = []
    bodies: list[dict] = []
    barrier = threading.Barrier(2)

    def worker(fulfiller, payload: dict[str, object]) -> None:
        c = TestClient(app)
        headers = login_as(c, fulfiller)
        barrier.wait(timeout=2)
        response = c.post(
            f"/api/v1/events/{request_id}/versions",
            headers=headers,
            json=payload,
        )
        statuses.append(response.status_code)
        bodies.append(response.json())

    t1 = threading.Thread(target=worker, args=(second_user, body_second))
    t2 = threading.Thread(target=worker, args=(third_user, body_third))
    t1.start()
    t2.start()
    t1.join(timeout=10)
    t2.join(timeout=10)

    winners = [s for s in statuses if s == 200]
    losers = [s for s in statuses if s == 409]
    assert len(winners) == 1, f"exactly one geolocate must succeed; got {statuses}"
    assert len(losers) == 1, f"the loser must see a clean 409; got {statuses}"
    loser_body = bodies[statuses.index(409)]
    assert loser_body["detail"]["code"] == "version_mismatch"

    # Moved exactly once: geolocated, owned by the winner.
    db.expire_all()
    row = db.query(Event).filter(Event.id == request_id).one()
    assert row.status == STATUS_GEOLOCATED
    assert row.owner_id in (second_user.id, third_user.id)
    assert row.requested_by_id == author.id  # the original poster, untouched

    # Exactly one credit row: the loser left no trace.
    credit = db.query(EventGeolocator).filter(EventGeolocator.event_id == request_id).all()
    assert len(credit) == 1
    assert credit[0].user_id == row.owner_id


def _session_headers(user: User) -> dict[str, str]:
    """``login_as`` for a client two users share: the cookies ride on the request."""
    cookies = f"{SESSION_COOKIE}={create_access_token(user)}; {CSRF_COOKIE}={TEST_CSRF_TOKEN}"
    return {"Cookie": cookies, CSRF_HEADER: TEST_CSRF_TOKEN}


def _lock_waiter_appears(db) -> bool:
    """Whether a backend on this database starts waiting on a lock within ``_WAIT_S``."""
    deadline = time.monotonic() + _WAIT_S
    while time.monotonic() < deadline:
        waiting = db.execute(
            text(
                "SELECT count(*) FROM pg_stat_activity"
                " WHERE datname = current_database() AND wait_event_type = 'Lock'"
            )
        ).scalar_one()
        # pg_stat_activity is snapshotted per transaction: end it to read afresh.
        db.rollback()
        if waiting:
            return True
        time.sleep(0.02)
    return False


def test_a_writer_queued_on_the_row_lock_leaves_the_loop_serving(
    db, author, second_user, third_user, conflict, monkeypatch
):
    """Both geolocates share one event loop, as in production. The waiter's lock wait
    must block only its own worker thread: the loop keeps answering ``/health`` while
    the holder resumes and commits, and the waiter loses on ``version_mismatch``. With a
    handler back on the loop, the stall lasts until ``lock_timeout``."""
    request = _make_requested_with_media(db, author=author)
    request_id = request.id
    holder_body = _fulfilment_body(conflict, request, second_user, title="By holder")
    waiter_body = _fulfilment_body(conflict, request, third_user, title="By waiter")

    holding = threading.Event()
    release = threading.Event()
    attach = events_form.attach_evidence_and_commit

    def paused_attach(*args, **kwargs):
        if not holding.is_set():
            holding.set()
            release.wait(_WAIT_S)
        return attach(*args, **kwargs)

    monkeypatch.setattr(events_form, "attach_evidence_and_commit", paused_attach)

    responses: dict[str, object] = {}
    threads: list[threading.Thread] = []
    loop_statements: list[str] = []

    with TestClient(app) as shared:
        loop_thread = shared.portal.call(threading.current_thread)

        def record(_conn, _cursor, statement, *_args) -> None:
            if threading.current_thread() is loop_thread:
                loop_statements.append(statement)

        def send(name: str, method: str, path: str, **kwargs) -> threading.Thread:
            def run() -> None:
                try:
                    responses[name] = shared.request(method, path, **kwargs)
                except Exception as exc:  # noqa: BLE001 (surfaced by the asserts)
                    responses[name] = exc

            thread = threading.Thread(target=run)
            threads.append(thread)
            thread.start()
            return thread

        def geolocate(name: str, fulfiller: User, payload: dict[str, object]) -> None:
            send(
                name,
                "POST",
                f"/api/v1/events/{request_id}/versions",
                headers=_session_headers(fulfiller),
                json=payload,
            )

        event.listen(engine, "before_cursor_execute", record)
        try:
            geolocate("holder", second_user, holder_body)
            assert holding.wait(_WAIT_S), "the holder never reached the commit"
            geolocate("waiter", third_user, waiter_body)
            assert _lock_waiter_appears(db), "the waiter never queued on the row lock"
            probe = send("health", "GET", "/health")
            probe.join(_PROBE_S)
            health_answered = not probe.is_alive()
        finally:
            release.set()
            for thread in threads:
                thread.join(_WAIT_S)
            event.remove(engine, "before_cursor_execute", record)

    assert health_answered, "/health stalled while a writer waited on the row lock"
    assert loop_statements == [], "queries ran on the event loop"
    holder, waiter = responses["holder"], responses["waiter"]
    assert getattr(holder, "status_code", None) == 200, holder
    assert getattr(waiter, "status_code", None) == 409, waiter
    assert waiter.json()["detail"]["code"] == "version_mismatch"

    db.expire_all()
    row = db.query(Event).filter(Event.id == request_id).one()
    assert row.status == STATUS_GEOLOCATED
    assert row.owner_id == second_user.id
    assert row.requested_by_id == author.id
    credit = db.query(EventGeolocator).filter(EventGeolocator.event_id == request_id).all()
    assert [c.user_id for c in credit] == [second_user.id]


def test_a_lock_wait_past_the_timeout_answers_409(db, author, second_user, conflict):
    """A geolocate behind a lock nobody releases answers the typed ``lock_timeout`` 409
    at ``LOCK_TIMEOUT_MS``, not a 500, and writes nothing. It runs in a thread the
    test stops waiting for after ``_WAIT_S``."""
    request = _make_requested_with_media(db, author=author)
    request_id = request.id
    headers = login_as(client, second_user)
    payload = _fulfilment_body(conflict, request, second_user, title="Never lands")
    responses = []

    def geolocate() -> None:
        responses.append(
            client.post(
                f"/api/v1/events/{request_id}/versions",
                headers=headers,
                json=payload,
            )
        )

    db.query(Event).filter(Event.id == request_id).with_for_update().one()
    sender = threading.Thread(target=geolocate)
    started = time.monotonic()
    sender.start()
    sender.join(_WAIT_S)
    waited = time.monotonic() - started
    db.rollback()
    sender.join(_WAIT_S)

    (response,) = responses
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "lock_timeout"
    assert waited >= LOCK_TIMEOUT_MS / 1000
    db.expire_all()
    assert db.query(Event).filter(Event.id == request_id).one().status == STATUS_REQUESTED

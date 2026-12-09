"""HTTP-level concurrency on publishing a detection.

``services/events.publish_version`` takes the row lock first, then compares the posted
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

from fastapi.testclient import TestClient
from sqlalchemy import event, text

from app.database import LOCK_TIMEOUT_MS, engine
from app.main import app
from app.models.event import (
    STATUS_DETECTED,
    STATUS_GEOLOCATED,
    Event,
    EventGeolocator,
)
from app.models.user import User
from app.services.auth import create_access_token
from app.services.auth_cookies import CSRF_COOKIE, CSRF_HEADER, SESSION_COOKIE
from app.services.events import form as events_form
from tests._fixtures import DETECTION_URL, make_detection, run_in_threads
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


def _publish_body(conflict, detection: Event, publisher: User, *, title: str) -> dict[str, object]:
    """The publish JSON body, keeping the detection's source by ``id`` with its file."""
    [source] = detection.sources
    return {
        "title": title,
        "lat": 48.5,
        "lng": 34.5,
        "occurred_date": "2026-05-01",
        "version_no": 0,
        "conflict_ids": [str(conflict.id)],
        "proof": staged_proof(publisher),
        "sources": sources_field(
            source_spec(
                DETECTION_URL, id=str(source.id), media_id=str(source.media.id), capture_device=None
            )
        ),
    }


def test_concurrent_geolocate_exactly_one_wins(db, author, conflict):
    """Two concurrent publishes of one detection: exactly one 200, the other a clean
    ``409 version_mismatch``, never a 500 or two winners."""
    detection = make_detection(db, author=author, title="Race target", with_media=True)
    event_id = detection.id
    body_one = _publish_body(conflict, detection, author, title="Published first")
    body_two = _publish_body(conflict, detection, author, title="Published second")

    statuses: list[int] = []
    bodies: list[dict] = []

    def worker(barrier, payload: dict[str, object]) -> None:
        c = TestClient(app)
        headers = login_as(c, author)
        barrier.wait(timeout=2)
        response = c.post(
            f"/api/v1/events/{event_id}/versions",
            headers=headers,
            json=payload,
        )
        statuses.append(response.status_code)
        bodies.append(response.json())

    errors = run_in_threads(
        lambda barrier: worker(barrier, body_one),
        lambda barrier: worker(barrier, body_two),
        timeout=10,
    )
    assert errors == []

    winners = [s for s in statuses if s == 200]
    losers = [s for s in statuses if s == 409]
    assert len(winners) == 1, f"exactly one publish must succeed; got {statuses}"
    assert len(losers) == 1, f"the loser must see a clean 409; got {statuses}"
    loser_body = bodies[statuses.index(409)]
    assert loser_body["detail"]["code"] == "version_mismatch"

    # Moved exactly once: geolocated, owned by author.
    db.expire_all()
    row = db.query(Event).filter(Event.id == event_id).one()
    assert row.status == STATUS_GEOLOCATED
    assert row.owner_id == author.id

    # Exactly one credit row: the loser left no trace.
    credit = db.query(EventGeolocator).filter(EventGeolocator.event_id == event_id).all()
    assert len(credit) == 1
    assert credit[0].user_id == author.id


def _session_headers(user: User) -> dict[str, str]:
    """``login_as`` for a client two requests share: the cookies ride on the request."""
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


def test_a_writer_queued_on_the_row_lock_leaves_the_loop_serving(db, author, conflict, monkeypatch):
    """Both writes share one event loop, as in production. The waiter's lock wait
    must block only its own worker thread: the loop keeps answering ``/health`` while
    the holder resumes and commits, and the waiter loses on ``version_mismatch``. With a
    handler back on the loop, the stall lasts until ``lock_timeout``."""
    detection = make_detection(db, author=author, title="Race target", with_media=True)
    event_id = detection.id
    holder_body = _publish_body(conflict, detection, author, title="By holder")
    waiter_body = _publish_body(conflict, detection, author, title="By waiter")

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
                except Exception as exc:
                    responses[name] = exc

            thread = threading.Thread(target=run)
            threads.append(thread)
            thread.start()
            return thread

        def geolocate(name: str, payload: dict[str, object]) -> None:
            send(
                name,
                "POST",
                f"/api/v1/events/{event_id}/versions",
                headers=_session_headers(author),
                json=payload,
            )

        event.listen(engine, "before_cursor_execute", record)
        try:
            geolocate("holder", holder_body)
            assert holding.wait(_WAIT_S), "the holder never reached the commit"
            geolocate("waiter", waiter_body)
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
    row = db.query(Event).filter(Event.id == event_id).one()
    assert row.status == STATUS_GEOLOCATED
    assert row.owner_id == author.id
    credit = db.query(EventGeolocator).filter(EventGeolocator.event_id == event_id).all()
    assert [c.user_id for c in credit] == [author.id]


def test_a_lock_wait_past_the_timeout_answers_409(db, author, conflict):
    """A write behind a lock nobody releases answers the typed ``lock_timeout`` 409
    at ``LOCK_TIMEOUT_MS``, not a 500, and writes nothing. It runs in a thread the
    test stops waiting for after ``_WAIT_S``."""
    detection = make_detection(db, author=author, title="Race target", with_media=True)
    event_id = detection.id
    headers = login_as(client, author)
    payload = _publish_body(conflict, detection, author, title="Never lands")
    responses = []

    def geolocate() -> None:
        responses.append(
            client.post(
                f"/api/v1/events/{event_id}/versions",
                headers=headers,
                json=payload,
            )
        )

    db.query(Event).filter(Event.id == event_id).with_for_update().one()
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
    assert db.query(Event).filter(Event.id == event_id).one().status == STATUS_DETECTED

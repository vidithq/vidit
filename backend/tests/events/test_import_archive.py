"""Endpoint + worker tests for the ``import-archive`` job pipeline.

Tests drain the queue inline with ``run_once``. The happy-path tweet carries a
coordinate but no media, so a ``detected`` row lands with zero S3 work.
"""

from __future__ import annotations

import contextlib
import time
import uuid

import pytest

from app.main import app
from app.models.archive_import_job import ArchiveImportJob
from app.models.event import STATUS_CLOSED, STATUS_DETECTED, Event
from app.services import archive_jobs
from app.services.storage import get_storage
from app.services.tweet_ingest import archive_zip
from tests._fixtures import store_bytes, stored_bytes, zip_bytes
from tests.conftest import login_as
from tests.events._helpers import client

# One geo tweet: a parseable coordinate, no media.
_TWEETS = (
    b"window.YTD.tweets.part0 = ["
    b'{"tweet": {"id_str": "1", '
    b'"full_text": "Strike at 48.012345, 37.802411", '
    b'"created_at": "Wed Nov 12 14:33:00 +0000 2025"}}]'
)


@pytest.fixture(autouse=True)
def _clean_jobs(db):
    yield
    db.query(ArchiveImportJob).delete(synchronize_session=False)
    db.commit()


@pytest.fixture(autouse=True)
def _linked_handle(db, author):
    """Every import needs a linked X handle (see the no-linked-handle test below)."""
    author.x_handle = f"arch{uuid.uuid4().hex[:8]}"
    db.commit()
    return author


def _presign(author) -> dict:
    resp = client.post("/api/v1/events/import-archive/presign", headers=login_as(client, author))
    assert resp.status_code == 200, resp.text
    return resp.json()


def _upload(author, presign: dict, archive: bytes):
    """POST the zip as the browser would; the TestClient takes the URL's path."""
    path = presign["upload"]["url"].removeprefix("http://localhost:8000")
    return client.post(
        path,
        headers=login_as(client, author),
        data=presign["upload"]["fields"],
        files={"file": ("archive.zip", archive, "application/zip")},
    )


def _enqueue(author, upload_key: str, estimated_post_count: int | None = 3):
    return client.post(
        "/api/v1/events/import-archive",
        headers=login_as(client, author),
        json={"upload_key": upload_key, "estimated_post_count": estimated_post_count},
    )


def _post(author, archive: bytes):
    presign = _presign(author)
    uploaded = _upload(author, presign, archive)
    assert uploaded.status_code == 204, uploaded.text
    return _enqueue(author, presign["upload_key"])


def _drain(db) -> int:
    return archive_jobs.run_once(db)


def _import(author, db, archive: bytes) -> dict:
    accepted = _post(author, archive)
    assert accepted.status_code == 202, accepted.text
    job_id = accepted.json()["id"]
    assert _drain(db) == 1
    polled = client.get(f"/api/v1/events/import-archive/{job_id}", headers=login_as(client, author))
    assert polled.status_code == 200
    return polled.json()


def _counts(job: dict) -> dict:
    return {k: job[k] for k in ("created", "updated", "skipped", "failed")}


def test_presign_mints_owner_bound_key_and_upload_target(author):
    presign = _presign(author)
    key = presign["upload_key"]
    assert key.startswith(f"{archive_jobs.STAGING_PREFIX}{author.id}/")
    assert key.endswith(".zip")
    assert archive_jobs.parse_staging_key(key) is not None
    assert presign["upload"]["url"]
    assert presign["upload"]["fields"]["key"] == key
    assert presign["upload"]["fields"]["Content-Type"] == "application/zip"


def test_presign_requires_auth():
    assert client.post("/api/v1/events/import-archive/presign").status_code == 401


def test_presign_is_rate_limited(author):
    # conftest disables the limiter; re-enable it (10/hour on presign).
    limiter = app.state.limiter
    limiter.reset()
    limiter.enabled = True
    try:
        headers = login_as(client, author)
        for _ in range(10):
            assert (
                client.post("/api/v1/events/import-archive/presign", headers=headers).status_code
                == 200
            )
        assert (
            client.post("/api/v1/events/import-archive/presign", headers=headers).status_code == 429
        )
    finally:
        limiter.enabled = False
        limiter.reset()


def test_enqueue_returns_queued_job_for_staged_upload(db, author):
    accepted = _post(author, zip_bytes({"tweets.js": _TWEETS, "account.js": b"private"}))
    assert accepted.status_code == 202, accepted.text
    body = accepted.json()
    assert body["status"] == "queued"
    assert body["estimated_post_count"] == 3  # the client-supplied strip estimate
    assert _counts(body) == {"created": 0, "updated": 0, "skipped": 0, "failed": 0}

    job = db.get(ArchiveImportJob, uuid.UUID(body["id"]))
    assert job is not None and job.owner_id == author.id
    assert stored_bytes(job.zip_key)


def test_job_poll_is_owner_only(db, author, second_user):
    accepted = _post(author, zip_bytes({"tweets.js": _TWEETS}))
    job_id = accepted.json()["id"]
    other = client.get(
        f"/api/v1/events/import-archive/{job_id}", headers=login_as(client, second_user)
    )
    assert other.status_code == 404  # indistinguishable from unknown


def test_enqueue_rejects_reused_upload_key(db, author):
    # A replayed key would race the first job's terminal delete and email a spurious failure.
    presign = _presign(author)
    archive = zip_bytes({"tweets.js": _TWEETS})
    assert _upload(author, presign, archive).status_code == 204
    first = _enqueue(author, presign["upload_key"])
    assert first.status_code == 202
    second = _enqueue(author, presign["upload_key"])
    assert second.status_code == 400
    assert second.json()["detail"]["code"] == "archive_upload_invalid"


def test_enqueue_requires_auth():
    resp = client.post(
        "/api/v1/events/import-archive",
        json={"upload_key": "archive-imports/x/y.zip", "estimated_post_count": 1},
    )
    assert resp.status_code == 401


def test_enqueue_rejects_key_with_no_staged_object(author):
    presign = _presign(author)  # minted but never uploaded
    resp = _enqueue(author, presign["upload_key"])
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "archive_upload_missing"


def test_enqueue_rejects_oversized_staged_object(author, monkeypatch):
    key = archive_jobs.mint_staging_key(author.id)
    store_bytes(zip_bytes({"tweets.js": _TWEETS}), key)
    monkeypatch.setattr(archive_zip, "MAX_UPLOAD_BYTES", 10)
    resp = _enqueue(author, key)
    assert resp.status_code == 413
    assert resp.json()["detail"]["code"] == "archive_too_large"


def test_enqueue_rejects_foreign_and_malformed_keys(author, second_user):
    presign = _presign(second_user)
    assert _upload(second_user, presign, zip_bytes({"tweets.js": _TWEETS})).status_code == 204
    resp = _enqueue(author, presign["upload_key"])
    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "archive_upload_invalid"

    # Arbitrary bucket keys and traversal shapes never reach storage.
    for key in ("../../etc/passwd", "uploads/anything.zip", f"archive-imports/{author.id}.zip"):
        resp = _enqueue(author, key)
        assert resp.status_code == 400, key
        assert resp.json()["detail"]["code"] == "archive_upload_invalid"


def test_dev_upload_rejects_non_staging_key(author):
    presign = _presign(author)
    presign["upload"]["fields"]["key"] = "uploads/escape.zip"
    resp = _upload(author, presign, zip_bytes({"tweets.js": _TWEETS}))
    assert resp.status_code == 400


def test_import_creates_detected_rows_owned_by_caller(db, author, sent_emails):
    job = _import(author, db, zip_bytes({"tweets.js": _TWEETS, "account.js": b"private"}))
    assert job["status"] == "done"
    assert _counts(job) == {"created": 1, "updated": 0, "skipped": 0, "failed": 0}

    rows = db.query(Event).filter(Event.owner_id == author.id).all()
    assert len(rows) == 1
    assert rows[0].status == "detected"
    assert rows[0].detection.from_url  # provenance link set

    assert [e.subject for e in sent_emails] == ["Your X archive import is done"]
    assert author.email == sent_emails[0].to
    row = db.get(ArchiveImportJob, uuid.UUID(job["id"]))
    with pytest.raises(FileNotFoundError):
        stored_bytes(row.zip_key)


def test_reimport_is_idempotent(db, author, sent_emails):
    archive = zip_bytes({"tweets.js": _TWEETS})
    assert _counts(_import(author, db, archive))["created"] == 1
    second = _import(author, db, archive)
    assert _counts(second) == {"created": 0, "updated": 0, "skipped": 1, "failed": 0}


def test_reimport_respects_a_detection_the_analyst_rejected(db, author, sent_emails):
    """A rejection stands: the re-import skips the pair instead of requeueing it."""
    archive = zip_bytes({"tweets.js": _TWEETS})
    first = _import(author, db, archive)
    assert _counts(first) == {"created": 1, "updated": 0, "skipped": 0, "failed": 0}

    detected = db.query(Event).filter(Event.owner_id == author.id).one()
    assert detected.status == STATUS_DETECTED

    close_response = client.post(
        f"/api/v1/events/{detected.id}/close",
        headers=login_as(client, author),
        json={"close_reason": "Bot misread the coordinates"},
    )
    assert close_response.status_code == 200, close_response.text
    assert close_response.json()["before_closed_status"] == STATUS_DETECTED

    second = _import(author, db, archive)
    assert _counts(second) == {"created": 0, "updated": 0, "skipped": 1, "failed": 0}

    db.expire_all()
    rows = db.query(Event).filter(Event.owner_id == author.id).all()
    assert len(rows) == 1
    assert rows[0].id == detected.id
    assert rows[0].status == STATUS_CLOSED
    assert rows[0].before_closed_status == STATUS_DETECTED


def test_malformed_staged_zip_fails_in_the_worker(db, author, sent_emails):
    """Enqueue never opens the staged object, so a non-zip lands as a ``failed`` job, not a 4xx."""
    accepted = _post(author, b"not a zip at all")
    assert accepted.status_code == 202
    assert _drain(db) == 1

    job = db.get(ArchiveImportJob, uuid.UUID(accepted.json()["id"]))
    db.refresh(job)
    assert job.status == "failed"
    assert job.error == "MalformedArchiveError"
    assert [e.subject for e in sent_emails] == ["Your X archive import failed"]


def test_worker_fails_job_whose_staged_object_vanished(db, author, sent_emails):
    """An object deleted between enqueue and claim fails the job instead of raising."""
    accepted = _post(author, zip_bytes({"tweets.js": _TWEETS}))
    job = db.get(ArchiveImportJob, uuid.UUID(accepted.json()["id"]))
    get_storage().delete_many([job.zip_key])

    assert _drain(db) == 1
    db.refresh(job)
    assert job.status == "failed"
    assert job.error == "staged object missing"
    assert [e.subject for e in sent_emails] == ["Your X archive import failed"]


def test_worker_fails_a_job_whose_owner_was_deactivated(db, author, sent_emails):
    """Third spelling of the bot's ``no_account`` rule: a job queued before suspension fails."""
    accepted = _post(author, zip_bytes({"tweets.js": _TWEETS}))
    author.is_active = False
    db.commit()

    assert _drain(db) == 1
    job = db.get(ArchiveImportJob, uuid.UUID(accepted.json()["id"]))
    db.refresh(job)
    assert job.status == "failed"
    assert job.error == "owner gone"
    assert db.query(Event).filter(Event.owner_id == author.id).all() == []


def test_fail_does_not_email_a_deactivated_owner(db, author, sent_emails):
    accepted = _post(author, zip_bytes({"tweets.js": _TWEETS}))
    job = db.get(ArchiveImportJob, uuid.UUID(accepted.json()["id"]))
    author.is_active = False
    db.commit()

    archive_jobs._fail(db, job, "attempt budget spent")
    db.refresh(job)
    assert job.status == "failed"
    assert sent_emails == []


def test_worker_fails_a_job_whose_owner_has_no_linked_handle(db, author, sent_emails):
    """No fallback to the Vidit username: provenance permalinks are written from the handle."""
    accepted = _post(author, zip_bytes({"tweets.js": _TWEETS}))
    author.x_handle = None
    db.commit()

    assert _drain(db) == 1
    job = db.get(ArchiveImportJob, uuid.UUID(accepted.json()["id"]))
    db.refresh(job)
    assert job.status == "failed"
    assert job.error == "owner has no linked X handle"
    assert db.query(Event).filter(Event.owner_id == author.id).all() == []
    assert [e.subject for e in sent_emails] == ["Your X archive import failed"]


def test_failed_run_lands_failed_and_notifies(db, author, sent_emails, monkeypatch):
    def _boom(*args, **kwargs):
        raise RuntimeError("backfill exploded")

    monkeypatch.setattr(archive_jobs, "backfill_from_archive", _boom)
    accepted = _post(author, zip_bytes({"tweets.js": _TWEETS}))
    assert _drain(db) == 1

    job = db.get(ArchiveImportJob, uuid.UUID(accepted.json()["id"]))
    db.refresh(job)
    assert job.status == "failed"
    assert "RuntimeError" in (job.error or "")
    assert [e.subject for e in sent_emails] == ["Your X archive import failed"]
    with pytest.raises(FileNotFoundError):
        stored_bytes(job.zip_key)


def test_worker_reclaims_stale_running_job_and_caps_attempts(db, author, sent_emails):
    """A stale ``running`` job is reclaimed; spent attempts fail it (poison-pill guard)."""
    accepted = _post(author, zip_bytes({"tweets.js": _TWEETS}))
    job = db.get(ArchiveImportJob, uuid.UUID(accepted.json()["id"]))

    from datetime import UTC, datetime

    stale = datetime.now(UTC) - archive_jobs.STALE_RUNNING_AFTER * 2
    job.status = "running"
    job.started_at = stale
    job.attempt_count = 1
    db.commit()

    claimed = archive_jobs.claim_next(db)
    assert claimed is not None and claimed.id == job.id
    assert claimed.attempt_count == 2

    claimed.status = "running"
    claimed.started_at = stale
    claimed.attempt_count = archive_jobs.MAX_ATTEMPTS
    db.commit()
    assert archive_jobs.claim_next(db) is None
    db.refresh(job)
    assert job.status == "failed"
    assert job.error == "attempt budget spent"
    assert [e.subject for e in sent_emails] == ["Your X archive import failed"]


def test_worker_heartbeat_restamps_started_at(db, author, sent_emails, monkeypatch):
    """The heartbeat keeps a long import inside the stale window."""
    from datetime import timedelta

    monkeypatch.setattr(archive_jobs, "HEARTBEAT_INTERVAL", timedelta(milliseconds=10))

    def _slow_backfill(*args, **kwargs):
        time.sleep(0.08)  # several heartbeat ticks
        raise RuntimeError("stop after heartbeats")

    monkeypatch.setattr(archive_jobs, "backfill_from_archive", _slow_backfill)
    accepted = _post(author, zip_bytes({"tweets.js": _TWEETS}))
    job = db.get(ArchiveImportJob, uuid.UUID(accepted.json()["id"]))

    claimed = archive_jobs.claim_next(db)
    claimed_at = claimed.started_at
    with contextlib.suppress(RuntimeError):
        archive_jobs.process(db, claimed)
    db.expire_all()
    refreshed = db.get(ArchiveImportJob, job.id)
    assert refreshed.started_at is not None and claimed_at is not None
    assert refreshed.started_at > claimed_at


def test_job_carries_estimate_and_live_progress(db, author, sent_emails):
    accepted = _post(author, zip_bytes({"tweets.js": _TWEETS}))
    body = accepted.json()
    assert body["estimated_post_count"] >= 1
    assert body["processed_detection_count"] == 0 and body["detection_count"] is None

    assert _drain(db) == 1
    polled = client.get(
        f"/api/v1/events/import-archive/{body['id']}", headers=login_as(client, author)
    ).json()
    assert polled["status"] == "done"
    assert polled["processed_detection_count"] == 1
    assert polled["detection_count"] == 1


def test_process_stops_heartbeat_before_fail_and_handles_head_size_error(
    db, author, sent_emails, monkeypatch
):
    from datetime import timedelta

    monkeypatch.setattr(archive_jobs, "HEARTBEAT_INTERVAL", timedelta(milliseconds=5))
    heartbeat_threads: list = []
    real_thread = archive_jobs.threading.Thread

    def capture_thread(*args, **kwargs):
        t = real_thread(*args, **kwargs)
        heartbeat_threads.append(t)
        return t

    monkeypatch.setattr(archive_jobs.threading, "Thread", capture_thread)

    def _boom(*args, **kwargs):
        time.sleep(0.02)
        raise RuntimeError("boom")

    monkeypatch.setattr(archive_jobs, "backfill_from_archive", _boom)

    alive_during_fail: list[bool] = []
    real_fail = archive_jobs._fail

    def spy_fail(session, job_row, error):
        alive_during_fail.extend(t.is_alive() for t in heartbeat_threads)
        return real_fail(session, job_row, error)

    monkeypatch.setattr(archive_jobs, "_fail", spy_fail)

    assert _post(author, zip_bytes({"tweets.js": _TWEETS})).status_code == 202
    assert _drain(db) == 1
    assert alive_during_fail == [False]

    # Failure inside get_storage().head_size is also landed as failed.
    class _BrokenStorage:
        def head_size(self, _key: str) -> int | None:
            raise OSError("s3 unavailable")

    accepted2 = _post(author, zip_bytes({"tweets.js": _TWEETS}))
    monkeypatch.setattr(archive_jobs, "get_storage", lambda: _BrokenStorage())
    assert _drain(db) == 1
    job2 = db.get(ArchiveImportJob, uuid.UUID(accepted2.json()["id"]))
    db.refresh(job2)
    assert job2.status == "failed"
    assert job2.error == "OSError"


def test_run_once_rolls_back_between_jobs_and_respects_stop_event(
    db, author, sent_emails, monkeypatch
):
    import threading

    from sqlalchemy import text

    first_id = uuid.UUID(_post(author, zip_bytes({"tweets.js": _TWEETS})).json()["id"])
    second_id = uuid.UUID(_post(author, zip_bytes({"tweets.js": _TWEETS})).json()["id"])

    real_process = archive_jobs.process
    calls = 0

    def fail_leaving_dirty_session(session, job):
        nonlocal calls
        calls += 1
        if calls == 1:
            with contextlib.suppress(Exception):
                session.execute(text("SELECT 1 / 0"))
            raise RuntimeError("dirty transaction failure")
        return real_process(session, job)

    monkeypatch.setattr(archive_jobs, "process", fail_leaving_dirty_session)
    assert archive_jobs.run_once(db) == 2

    db.expire_all()
    assert db.get(ArchiveImportJob, second_id).status == "done"

    # stop_event stops run_once between claimed jobs.
    third_id = uuid.UUID(_post(author, zip_bytes({"tweets.js": _TWEETS})).json()["id"])
    fourth_id = uuid.UUID(_post(author, zip_bytes({"tweets.js": _TWEETS})).json()["id"])
    stop = threading.Event()
    calls = 0

    def process_then_stop(session, job):
        nonlocal calls
        calls += 1
        real_process(session, job)
        stop.set()

    monkeypatch.setattr(archive_jobs, "process", process_then_stop)
    assert archive_jobs.run_once(db, stop=stop) == 1
    db.expire_all()
    assert db.get(ArchiveImportJob, third_id).status == "done"
    assert db.get(ArchiveImportJob, fourth_id).status == "queued"
    assert db.get(ArchiveImportJob, first_id) is not None

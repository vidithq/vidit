"""Shared pytest fixtures and helpers.

slowapi's in-memory limiter is process-level state, and TestClient uses
``testclient`` as the remote address for every request, so a per-router limit
would spill between tests and produce spurious 429s. The autouse fixture below
disables the single shared limiter so tests stay deterministic; the rate-limit
tests re-enable it explicitly.

Every test process runs on its own clone of a template database that the first
process migrates to alembic head: each pytest-xdist worker under its worker id,
a serial run under ``serial``. The DATABASE_URL database only names the server
and the clone prefix; no test touches it. Each process drops its clone when it
ends, and the template stays for the next run. The rewrite below runs at import
time because ``app.database`` binds its engine at import.

Stored files never reach the developer's ``.local-storage``: each process gets a throwaway
root before the app import (which mounts the root it reads), removed when the run ends, and
the autouse :func:`_empty_local_storage` empties it before every test.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

_XDIST_WORKER = os.environ.get("PYTEST_XDIST_WORKER")
_RUN = _XDIST_WORKER or "serial"
# Set by the first process and inherited by xdist workers, so all agree on the base URL.
_BASE_URL_ENV = "VIDIT_TEST_BASE_DB_URL"


def _swap_db(url: str, name: str) -> str:
    parts = urlsplit(url)
    return urlunsplit(parts._replace(path=f"/{name}"))


def _db_name(url: str) -> str:
    return urlsplit(url).path.lstrip("/")


def _run_db_url(base_url: str, run: str) -> str:
    return _swap_db(base_url, f"{_db_name(base_url)}_test_{run}")


def _template_db_url(base_url: str) -> str:
    return _swap_db(base_url, f"{_db_name(base_url)}_test_tpl")


_SESSION_STORAGE_ROOT = tempfile.mkdtemp(prefix="vidit-test-storage-")
os.environ["LOCAL_STORAGE_DIR"] = _SESSION_STORAGE_ROOT

from app.config import settings  # noqa: E402

_BASE_URL = os.environ.setdefault(_BASE_URL_ENV, settings.database_url)
settings.database_url = _run_db_url(_BASE_URL, _RUN)

import functools  # noqa: E402
import uuid  # noqa: E402
from datetime import UTC, datetime  # noqa: E402

import bcrypt  # noqa: E402
import psycopg2  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from limits import parse_many  # noqa: E402

# The production cost of 12 spends ~170 ms per hash and nearly doubles the suite's runtime.
# Patched before the app import so DUMMY_PASSWORD_HASH is built at the same cost.
bcrypt.gensalt = functools.partial(bcrypt.gensalt, 4)

from app.database import SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models.conflict import Conflict  # noqa: E402
from app.models.invite_code import InviteCode  # noqa: E402
from app.models.pending_registration import PendingRegistration  # noqa: E402
from app.models.tag import Tag, event_tags  # noqa: E402
from app.models.user import User  # noqa: E402
from app.ratelimit import AUTHENTICATED_READ_SCOPE  # noqa: E402
from app.schema_gate import script_directory  # noqa: E402
from app.services import email  # noqa: E402
from app.services.auth import create_access_token, hash_password  # noqa: E402
from app.services.auth_cookies import CSRF_COOKIE, CSRF_HEADER, SESSION_COOKIE  # noqa: E402
from app.services.tweet_ingest import retry, x_post  # noqa: E402
from tests._fixtures import client as shared_client  # noqa: E402
from tests._fixtures import reap_users  # noqa: E402

TEST_CSRF_TOKEN = "test-csrf-token"
DEFAULT_PASSWORD = "password123"

# Serializes worker clones: Postgres refuses concurrent CREATE DATABASE from one template.
_CLONE_LOCK_KEY = 74_215_301


def _admin_conn(base_url: str):
    conn = psycopg2.connect(_swap_db(base_url, "postgres"))
    conn.autocommit = True
    return conn


def _alembic_script_head() -> str:
    head = script_directory().get_current_head()
    assert head is not None, "no alembic head found"
    return head


def _template_version(template_url: str) -> str | None:
    """The template's alembic revision, or None when missing or pre-baseline."""
    try:
        with psycopg2.connect(template_url) as conn, conn.cursor() as cur:
            cur.execute("SELECT version_num FROM alembic_version")
            row = cur.fetchone()
            return row[0] if row else None
    except psycopg2.Error:
        return None


def _refresh_template(base_url: str) -> None:
    """Build the template database at alembic head, or reuse it when its revision is current."""
    template_url = _template_db_url(base_url)
    if _template_version(template_url) == _alembic_script_head():
        return
    template = _db_name(template_url)
    # No ``with conn:`` around DDL: psycopg2's connection context manager
    # wraps a transaction block even on an autocommit connection, and
    # DROP/CREATE DATABASE refuse to run inside one.
    conn = _admin_conn(base_url)
    try:
        with conn.cursor() as cur:
            cur.execute(f'DROP DATABASE IF EXISTS "{template}" WITH (FORCE)')
            cur.execute(f'CREATE DATABASE "{template}"')
    finally:
        conn.close()
    conn = psycopg2.connect(template_url)
    try:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("CREATE EXTENSION IF NOT EXISTS postgis")
    finally:
        conn.close()
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        env={**os.environ, "DATABASE_URL": template_url},
        check=True,
        capture_output=True,
    )


def _create_run_db(base_url: str, run: str) -> None:
    run_db = _db_name(_run_db_url(base_url, run))
    template = _db_name(_template_db_url(base_url))
    conn = _admin_conn(base_url)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_lock(%s)", (_CLONE_LOCK_KEY,))
            try:
                cur.execute(f'DROP DATABASE IF EXISTS "{run_db}" WITH (FORCE)')
                cur.execute(f'CREATE DATABASE "{run_db}" TEMPLATE "{template}"')
            finally:
                cur.execute("SELECT pg_advisory_unlock(%s)", (_CLONE_LOCK_KEY,))
    finally:
        conn.close()


def _drop_run_db(base_url: str, run: str) -> None:
    engine.dispose()
    conn = _admin_conn(base_url)
    try:
        with conn.cursor() as cur:
            cur.execute(
                f'DROP DATABASE IF EXISTS "{_db_name(_run_db_url(base_url, run))}" WITH (FORCE)'
            )
    finally:
        conn.close()


def _runs_tests(config: pytest.Config) -> bool:
    """False in the xdist controller, which hands every test to its workers."""
    return bool(_XDIST_WORKER) or not getattr(config.option, "numprocesses", None)


def pytest_configure(config: pytest.Config) -> None:
    if not _XDIST_WORKER:
        _refresh_template(_BASE_URL)
    if _runs_tests(config):
        _create_run_db(_BASE_URL, _RUN)


def pytest_unconfigure(config: pytest.Config) -> None:
    if _runs_tests(config):
        _drop_run_db(_BASE_URL, _RUN)
    shutil.rmtree(_SESSION_STORAGE_ROOT, ignore_errors=True)


def login_as(client: TestClient, user: User) -> dict[str, str]:
    """Set the session and CSRF cookies on ``client`` for ``user``; return the
    ``X-CSRF-Token`` header dict to echo on mutating calls.

    Skips the ``/auth/login`` round-trip. The JWT carries the current
    ``token_version``, so bumping it afterwards invalidates the cookie.
    """
    token = create_access_token(user)
    client.cookies.set(SESSION_COOKIE, token)
    client.cookies.set(CSRF_COOKIE, TEST_CSRF_TOKEN)
    return {CSRF_HEADER: TEST_CSRF_TOKEN}


@pytest.fixture(autouse=True)
def retry_sleeps(monkeypatch):
    """Record the ingest retry sleeps (``retry.BACKOFF_S``) instead of waiting.

    Autouse; request it by name to assert the schedule a fetch spent.
    """
    slept: list[float] = []
    monkeypatch.setattr(retry, "_sleep", slept.append)
    return slept


@pytest.fixture(autouse=True)
def _disable_rate_limiter():
    limiter = app.state.limiter
    previous = limiter.enabled
    limiter.enabled = False
    yield
    limiter.enabled = previous


@pytest.fixture(autouse=True)
def _empty_local_storage(monkeypatch) -> None:
    """Point storage at the process's local root and empty it, so each test starts with no file.

    Emptied, not swapped: the app mounts the root, and serves the dev staging upload into it,
    from the path it read at import.
    """
    root = Path(_SESSION_STORAGE_ROOT)
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir()
    monkeypatch.setattr(settings, "storage_backend", "local")
    monkeypatch.setattr(settings, "local_storage_dir", str(root))


@pytest.fixture(autouse=True)
def _clear_shared_state():
    """The shared client's cookie jar and the X post cache are process-wide: a leftover
    cookie authenticates the next test as a deleted user, a cached post answers another
    test's read."""
    shared_client.cookies.clear()
    x_post._cache_clear()
    yield
    shared_client.cookies.clear()
    x_post._cache_clear()


@pytest.fixture(autouse=True)
def _x_bearer_token(monkeypatch):
    """Every X post read needs the bearer token; the mock transports ignore its value."""
    monkeypatch.setattr(settings, "x_bot_bearer_token", "test-bearer")


@pytest.fixture
def terms_file(monkeypatch, tmp_path):
    """Put an instance with Terms of Service in force: ``terms_file(version)`` replaces them."""

    def publish(version: str) -> None:
        path = tmp_path / f"terms-{version}.md"
        path.write_text(f'---\nversion: "{version}"\n---\n\n## Rules\n\nBe kind.\n')
        monkeypatch.setattr(settings, "terms_file", str(path))

    publish("1.0")
    return publish


@pytest.fixture
def client() -> TestClient:
    return shared_client


@pytest.fixture
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


@functools.cache
def _default_password_hash() -> str:
    return hash_password(DEFAULT_PASSWORD)


@pytest.fixture
def user_ids(db):
    """Ids of the users the test made, reaped with the rows they left
    (``_fixtures.reap_users``) when it ends; append a user the app created."""
    ids: list[uuid.UUID] = []
    yield ids
    reap_users(db, ids)


@pytest.fixture
def make_user(db, user_ids):
    """``make_user(prefix, password=..., username=..., **columns)``: a committed user, reaped at
    teardown. ``username`` replaces the one built from ``prefix``."""

    def make(
        prefix: str = "u",
        *,
        password: str = DEFAULT_PASSWORD,
        username: str | None = None,
        **columns,
    ) -> User:
        tag = uuid.uuid4().hex
        columns.setdefault(
            "password_hash",
            _default_password_hash() if password == DEFAULT_PASSWORD else hash_password(password),
        )
        user = User(
            username=username or f"{prefix}{tag[:8]}",
            email=f"{prefix}-{tag}@example.com",
            **columns,
        )
        db.add(user)
        db.commit()
        user_ids.append(user.id)
        return user

    return make


@pytest.fixture
def admin_user(make_user) -> User:
    return make_user("adm", is_admin=True)


@pytest.fixture
def regular_user(make_user) -> User:
    return make_user("usr")


@pytest.fixture
def author(make_user) -> User:
    return make_user("auth")


@pytest.fixture
def second_user(make_user) -> User:
    return make_user("oth")


@pytest.fixture
def live_user(make_user) -> User:
    return make_user("live")


@pytest.fixture
def soft_deleted_user(make_user) -> User:
    return make_user("gone", deleted_at=datetime.now(UTC))


@pytest.fixture
def sent_emails(monkeypatch) -> list[email.Email]:
    """Every ``email.send`` call, in order, instead of a delivery."""
    sent: list[email.Email] = []
    monkeypatch.setattr(email, "send", lambda message, **_kw: sent.append(message))
    return sent


@pytest.fixture
def make_tag(db):
    created: list[uuid.UUID] = []

    def make(name: str = "tag") -> Tag:
        tag = Tag(name=f"{name}-{uuid.uuid4().hex[:8]}")
        db.add(tag)
        db.commit()
        db.refresh(tag)
        created.append(tag.id)
        return tag

    yield make
    if created:
        db.rollback()
        db.execute(event_tags.delete().where(event_tags.c.tag_id.in_(created)))
        db.execute(Tag.__table__.delete().where(Tag.id.in_(created)))
        db.commit()


@pytest.fixture
def free_tag(make_tag) -> Tag:
    return make_tag()


@pytest.fixture
def make_conflict(db):
    created: list[uuid.UUID] = []

    def make(
        name: str = "conflict",
        wikidata_id: str | None = None,
        *,
        is_ongoing: bool = True,
        origin: str = "manual",
    ) -> Conflict:
        row = Conflict(
            name=f"{name}-{uuid.uuid4().hex[:6]}",
            wikidata_id=wikidata_id,
            is_ongoing=is_ongoing,
            origin=origin,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        created.append(row.id)
        return row

    yield make
    if created:
        db.rollback()
        db.execute(Conflict.__table__.delete().where(Conflict.id.in_(created)))
        db.commit()


@pytest.fixture
def conflict(make_conflict) -> Conflict:
    return make_conflict()


@pytest.fixture
def fresh_invite(db):
    invite = InviteCode(code=f"test-invite-{uuid.uuid4().hex}")
    db.add(invite)
    db.commit()
    invite_id = invite.id
    yield invite
    db.rollback()
    db.execute(
        PendingRegistration.__table__.delete().where(
            PendingRegistration.invite_code_id == invite_id
        )
    )
    db.execute(InviteCode.__table__.delete().where(InviteCode.id == invite_id))
    db.commit()


@pytest.fixture
def live_limiter():
    limiter = app.state.limiter
    limiter.reset()
    limiter.enabled = True
    try:
        yield limiter
    finally:
        limiter.enabled = False
        limiter.reset()


@pytest.fixture
def low_read_quota(monkeypatch) -> int:
    """Lower the shared authenticated read quota to a small cap while keeping slowapi's full path live."""
    quota = 5
    low_item = parse_many(f"{quota}/hour")[0]
    for limits in app.state.limiter._route_limits.values():
        for lim in limits:
            if lim.scope == AUTHENTICATED_READ_SCOPE:
                monkeypatch.setattr(lim, "limit", low_item)
    return quota

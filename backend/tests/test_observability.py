"""``observability``: what a captured Sentry event carries, and how a log record prints.

Sentry tests boot the SDK with an in-memory transport, then reset the global
client. Logging tests isolate and restore root/uvicorn logger state in-process;
only the ``import app.main`` startup test spawns a fresh interpreter.
"""

from __future__ import annotations

import io
import json
import logging
import os
import re
import subprocess
import sys
import uuid
from contextlib import contextmanager
from pathlib import Path

import pytest
import sentry_sdk
import uvicorn.config
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sentry_sdk.transport import Transport
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.config import Settings, settings
from app.database import engine
from app.dependencies import get_db
from app.main import app
from app.middleware.request_id import REQUEST_ID_HEADER
from app.observability import configure_logging, init_sentry, request_id


class _CapturingTransport(Transport):
    def __init__(self) -> None:
        super().__init__()
        self.events: list[dict] = []

    def capture_envelope(self, envelope) -> None:
        event = envelope.get_event()
        if event is not None:
            self.events.append(event)


@pytest.fixture
def sentry_events(monkeypatch):
    transport = _CapturingTransport()
    real_init = sentry_sdk.init
    monkeypatch.setattr(settings, "sentry_dsn", "https://public@example.invalid/1")
    monkeypatch.setattr(
        sentry_sdk, "init", lambda **options: real_init(**options, transport=transport)
    )
    init_sentry()
    yield transport.events
    sentry_sdk.get_client().close()
    sentry_sdk.get_global_scope().set_client(None)


def _fail(new_password: str) -> None:
    raise RuntimeError("boom")


def test_captured_exception_carries_no_frame_variables(sentry_events):
    secret = uuid.uuid4().hex
    try:
        _fail(secret)
    except RuntimeError as exc:
        sentry_sdk.capture_exception(exc)
    sentry_sdk.flush()

    (event,) = sentry_events
    frames = [
        frame for value in event["exception"]["values"] for frame in value["stacktrace"]["frames"]
    ]
    assert frames
    assert all("vars" not in frame for frame in frames)
    assert secret not in json.dumps(event, default=str)


def test_server_error_event_carries_no_request_body(sentry_events):
    api = FastAPI()

    @api.post("/fail")
    def fail(body: dict[str, str]) -> None:
        raise RuntimeError("boom")

    secret = uuid.uuid4().hex
    client = TestClient(api, raise_server_exceptions=False)
    response = client.post("/fail", json={"new_password": secret})
    sentry_sdk.flush()

    assert response.status_code == 500
    assert sentry_events
    assert secret not in json.dumps(sentry_events, default=str)


def test_server_error_event_carries_the_request_id(sentry_events):
    def unreachable_db():
        raise RuntimeError("database unreachable")

    app.dependency_overrides[get_db] = unreachable_db
    try:
        response = TestClient(app, raise_server_exceptions=False).get(
            "/api/v1/tags", headers={REQUEST_ID_HEADER: "req-sentry"}
        )
    finally:
        del app.dependency_overrides[get_db]
    sentry_sdk.flush()

    assert response.headers[REQUEST_ID_HEADER] == "req-sentry"
    (event,) = sentry_events
    assert event["tags"]["request_id"] == "req-sentry"


# <timestamp> <level> <logger> [<request id>] <message>
_LOG_LINE = re.compile(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3} (\S+) (\S+) \[([^]]+)\] (.*)")

# Uvicorn applies its logging config before it imports the app; building its
# ``Config`` does the same here.
_UVICORN = "import logging, uvicorn.config\nuvicorn.config.Config('app.main:app'{options})\n"


def _parse_log_lines(output: str) -> list[tuple[str, ...]]:
    lines = [_LOG_LINE.fullmatch(line) for line in output.splitlines()]
    assert all(lines), output
    return [line.groups() for line in lines if line]


def _run(script: str, *, log_level: str = "INFO") -> tuple[list[tuple[str, ...]], ...]:
    """What a fresh interpreter prints for ``script``, parsed into ``LOG_FORMAT`` tuples."""
    result = subprocess.run(
        [sys.executable, "-W", "ignore", "-c", script],
        cwd=Path(__file__).resolve().parents[1],
        env={**os.environ, "LOG_LEVEL": log_level},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    return (_parse_log_lines(result.stdout), _parse_log_lines(result.stderr))


@contextmanager
def _clean_logging_state(monkeypatch):
    """Isolate root, app and uvicorn loggers inside the test call, after pytest attaches caplog."""
    root = logging.getLogger()
    saved_root = (list(root.handlers), root.level)
    logger_names = ("app", "uvicorn", "uvicorn.access", "uvicorn.error", "uvicorn.asgi", "httpx")
    saved_loggers = {
        name: (list(lg.handlers), lg.level, lg.propagate)
        for name in logger_names
        for lg in (logging.getLogger(name),)
    }

    stdout, stderr = io.StringIO(), io.StringIO()
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "stderr", stderr)
    monkeypatch.setattr(settings, "log_level", "INFO")
    token = request_id.set(None)

    root.handlers = []
    root.setLevel(logging.WARNING)
    for name in logger_names:
        lg = logging.getLogger(name)
        lg.handlers = []
        lg.setLevel(logging.NOTSET)
        lg.propagate = True

    try:
        yield stdout, stderr
    finally:
        request_id.reset(token)
        for lg in [root, *(logging.getLogger(name) for name in logger_names)]:
            for handler in lg.handlers:
                handler.close()
        root.handlers, root_level = saved_root
        root.setLevel(root_level)
        for name, (handlers, level, propagate) in saved_loggers.items():
            lg = logging.getLogger(name)
            lg.handlers = handlers
            lg.setLevel(level)
            lg.propagate = propagate


def test_each_record_prints_once_on_one_line_with_its_request_id(monkeypatch):
    with _clean_logging_state(monkeypatch) as (stdout, stderr):
        uvicorn.config.Config("app.main:app")
        configure_logging()
        logging.getLogger("app.services.email").info("outside a request")
        logging.getLogger("httpx").info("library chatter below WARNING")
        logging.getLogger("uvicorn.error").info("Application startup complete.")
        request_id.set("req-7")
        logging.getLogger("app.routers.auth").warning("inside a request")
        logging.getLogger("uvicorn.access").info(
            '%s - "%s %s HTTP/%s" %d', "127.0.0.1:5000", "GET", "/health", "1.1", 200
        )
        logging.getLogger("uvicorn.error").error("Exception in ASGI application")

    assert _parse_log_lines(stdout.getvalue()) == [
        ("INFO", "app.services.email", "-", "outside a request"),
        ("INFO", "uvicorn.error", "-", "Application startup complete."),
        ("INFO", "uvicorn.access", "req-7", '127.0.0.1:5000 - "GET /health HTTP/1.1" 200'),
    ]
    assert _parse_log_lines(stderr.getvalue()) == [
        ("WARNING", "app.routers.auth", "req-7", "inside a request"),
        ("ERROR", "uvicorn.error", "req-7", "Exception in ASGI application"),
    ]


def test_log_level_sets_the_level_of_the_app_loggers_in_any_case(monkeypatch):
    with _clean_logging_state(monkeypatch) as (stdout, stderr):
        monkeypatch.setattr(settings, "log_level", Settings(log_level="warning").log_level)
        uvicorn.config.Config("app.main:app")
        configure_logging()
        logging.getLogger("app.services.bot").info("below the level")
        logging.getLogger("app.services.bot").warning("at the level")

    assert _parse_log_lines(stdout.getvalue()) == []
    assert [message for *_, message in _parse_log_lines(stderr.getvalue())] == ["at the level"]


def test_the_api_prints_app_records_under_uvicorn():
    stdout, stderr = _run(
        _UVICORN.format(options="")
        + "import app.main\n"
        + "logging.getLogger('app.services.email').info('after the import')\n",
        log_level="info",
    )

    assert ("INFO", "app.services.email", "-", "after the import") in stdout


def test_no_access_log_keeps_the_access_log_off(monkeypatch):
    with _clean_logging_state(monkeypatch) as (stdout, stderr):
        uvicorn.config.Config("app.main:app", access_log=False)
        configure_logging()
        logging.getLogger("uvicorn.access").info("GET /health 200")
        logging.getLogger("app.services.bot").info("still printed")

    assert [message for *_, message in _parse_log_lines(stdout.getvalue())] == ["still printed"]
    assert _parse_log_lines(stderr.getvalue()) == []


def test_a_root_logger_set_up_by_log_config_is_kept(monkeypatch):
    with _clean_logging_state(monkeypatch) as (stdout, stderr):
        logging.basicConfig(stream=sys.stdout, format="custom %(message)s")
        configure_logging()
        logging.getLogger("app.services.bot").warning("kept")

    assert (stdout.getvalue(), stderr.getvalue()) == ("custom kept\n", "")


def test_database_error_text_carries_no_bound_parameters():
    secret = uuid.uuid4().hex
    with engine.connect() as conn, pytest.raises(DBAPIError) as caught:
        # A runtime error: the server's own message quotes no query text.
        conn.execute(text("SELECT 1 / 0, CAST(:value AS text)"), {"value": secret})
    assert secret not in str(caught.value)

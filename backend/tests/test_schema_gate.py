"""The schema gate holds a scheduler service while the database is behind the alembic head."""

from __future__ import annotations

import logging

import pytest

from app import schema_gate
from app.database import engine


def _head_and_behind() -> tuple[str, str | None]:
    """The head and a state behind it: the previous revision, or an unstamped database."""
    script = schema_gate.script_directory()
    head = script.get_current_head()
    assert head is not None
    revisions = [rev.revision for rev in script.walk_revisions()]
    return head, revisions[1] if len(revisions) > 1 else None


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0
        self.slept: list[float] = []

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def test_a_database_at_head_passes_without_waiting():
    clock = _Clock()
    schema_gate.wait_for_schema_head(engine, sleep=clock.sleep, clock=lambda: clock.now)
    assert clock.slept == []


def test_a_database_behind_head_waits_until_the_migration_lands(monkeypatch):
    head, behind = _head_and_behind()
    seen = iter([None, behind, behind, head])
    monkeypatch.setattr(schema_gate, "_db_revision", lambda _engine: next(seen))
    clock = _Clock()

    schema_gate.wait_for_schema_head(engine, sleep=clock.sleep, clock=lambda: clock.now)

    assert clock.slept == [schema_gate.POLL_SECONDS] * 3


def test_a_database_ahead_of_the_code_passes(monkeypatch):
    monkeypatch.setattr(
        schema_gate, "_db_revision", lambda _engine: "a_revision_from_a_later_commit"
    )
    clock = _Clock()
    schema_gate.wait_for_schema_head(engine, sleep=clock.sleep, clock=lambda: clock.now)
    assert clock.slept == []


def test_a_migration_that_never_lands_exits_non_zero_and_logs_error(monkeypatch, caplog):
    _, behind = _head_and_behind()
    monkeypatch.setattr(schema_gate, "_db_revision", lambda _engine: behind)
    clock = _Clock()

    with caplog.at_level(logging.ERROR, logger="app.schema_gate"), pytest.raises(SystemExit):
        schema_gate.wait_for_schema_head(engine, sleep=clock.sleep, clock=lambda: clock.now)

    assert clock.now >= schema_gate.TIMEOUT_SECONDS
    assert any(
        record.levelno == logging.ERROR and "schema still at" in record.getMessage().lower()
        for record in caplog.records
    )

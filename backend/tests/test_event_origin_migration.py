"""Migration ``a9c1e3f5b7d9`` adds ``events.origin`` and backfills existing rows."""

import json
import uuid

import psycopg2
import pytest

from tests._migrations import alembic, database_at

REVISION = "a9c1e3f5b7d9"
DOWN_REVISION = "f5a7b9c1d3e5"


@pytest.fixture
def pre_origin_db():
    with database_at("event_origin", DOWN_REVISION) as url:
        yield url


def test_upgrade_adds_origin_backfills_and_downgrades(pre_origin_db):
    user_id = str(uuid.uuid4())
    ev_manual = str(uuid.uuid4())
    ev_archive = str(uuid.uuid4())
    ev_bot = str(uuid.uuid4())
    ev_paste = str(uuid.uuid4())
    ev_null_via = str(uuid.uuid4())
    ev_osa = str(uuid.uuid4())
    ev_azimut = str(uuid.uuid4())
    ev_det_with_osa = str(uuid.uuid4())

    with psycopg2.connect(pre_origin_db) as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO users (id, username, email, password_hash, is_active, created_at) "
            "VALUES (%s, 'u', 'u@example.com', 'x', true, now())",
            (user_id,),
        )
        events = [
            (ev_manual, None, {}),
            (ev_archive, None, {}),
            (ev_bot, None, {}),
            (ev_paste, None, {}),
            (ev_null_via, None, {}),
            (ev_osa, str(uuid.uuid4()), {}),
            (ev_azimut, str(uuid.uuid4()), {"_osa": {"origin": {"tool": "Azimut"}}}),
            (ev_det_with_osa, str(uuid.uuid4()), {"_osa": {"origin": {"tool": "azimut"}}}),
        ]
        for eid, osa_id, exts in events:
            cur.execute(
                "INSERT INTO events (id, owner_id, title, proof, status, version_no, detected_at, "
                "osa_id, osa_extensions, created_at, updated_at) "
                "VALUES (%s, %s, 't', '', 'detected', 0, now(), %s, %s::jsonb, now(), now())",
                (eid, user_id, osa_id, json.dumps(exts)),
            )

        detections = [
            (ev_archive, "archive", "https://x.com/u/status/1"),
            (ev_bot, "bot", "https://x.com/u/status/2"),
            (ev_paste, "paste", "https://x.com/u/status/3"),
            (ev_null_via, None, "https://x.com/u/status/4"),
            (ev_det_with_osa, "bot", "https://x.com/u/status/5"),
        ]
        for eid, via, from_url in detections:
            cur.execute(
                "INSERT INTO event_detections (event_id, via, from_url) VALUES (%s, %s, %s)",
                (eid, via, from_url),
            )

    alembic(pre_origin_db, "upgrade", REVISION)

    with psycopg2.connect(pre_origin_db) as conn, conn.cursor() as cur:
        cur.execute("SELECT id::text, origin FROM events")
        assert dict(cur.fetchall()) == {
            ev_manual: "manual",
            ev_archive: "x_archive",
            ev_bot: "x_bot",
            ev_paste: "x_bot",
            ev_null_via: "x_bot",
            ev_osa: "osa",
            ev_azimut: "azimut",
            ev_det_with_osa: "x_bot",
        }

        with pytest.raises(psycopg2.errors.CheckViolation):
            cur.execute(
                "UPDATE events SET origin = 'unknown' WHERE id = %s",
                (ev_manual,),
            )
        conn.rollback()

    alembic(pre_origin_db, "downgrade", DOWN_REVISION)

    with psycopg2.connect(pre_origin_db) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'events' AND column_name = 'origin'"
        )
        assert cur.fetchall() == []

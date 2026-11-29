"""Migration ``c1d3e5f7a9b1`` adds standalone source columns, backfills owners, and downgrades."""

import uuid

import psycopg2
import pytest

from tests._migrations import alembic, database_at

REVISION = "c1d3e5f7a9b1"
DOWN_REVISION = "a9c1e3f5b7d9"


@pytest.fixture
def pre_standalone_db():
    with database_at("standalone_sources", DOWN_REVISION) as url:
        yield url


def test_upgrade_backfills_source_owners_checks_constraints_and_downgrades(pre_standalone_db):
    user_a = str(uuid.uuid4())
    user_b = str(uuid.uuid4())
    event_id = str(uuid.uuid4())
    case_id = str(uuid.uuid4())
    site_id = str(uuid.uuid4())
    ev_source_id = str(uuid.uuid4())
    case_source_id = str(uuid.uuid4())
    site_source_id = str(uuid.uuid4())
    orphan_source_id = str(uuid.uuid4())

    with psycopg2.connect(pre_standalone_db) as conn, conn.cursor() as cur:
        for uid, uname in ((user_a, "owner_a"), (user_b, "owner_b")):
            cur.execute(
                "INSERT INTO users (id, username, email, password_hash, is_active, created_at) "
                "VALUES (%s, %s, %s, 'x', true, now())",
                (uid, uname, f"{uname}@example.com"),
            )
        cur.execute(
            "INSERT INTO events (id, owner_id, title, proof, status, version_no, detected_at, created_at, updated_at) "
            "VALUES (%s, %s, 'Ev', '', 'detected', 0, now(), now(), now())",
            (event_id, user_a),
        )
        cur.execute(
            "INSERT INTO cases (id, owner_id, title, description, description_text, created_at, updated_at) "
            "VALUES (%s, %s, 'Case', '<p>x</p>', 'x', now(), now())",
            (case_id, user_b),
        )
        cur.execute(
            "INSERT INTO sites (id, owner_id, name, kind, created_at, updated_at) "
            "VALUES (%s, %s, 'Base', 'airbase', now(), now())",
            (site_id, user_a),
        )
        for sid in (ev_source_id, case_source_id, orphan_source_id):
            cur.execute(
                "INSERT INTO sources (id, title, created_at, updated_at) "
                "VALUES (%s, 'src', now(), now())",
                (sid,),
            )
        cur.execute(
            "INSERT INTO sources (id, site_id, author_id, capture_device, captured_at, title, created_at, updated_at) "
            "VALUES (%s, %s, %s, 'satellite', now(), 'sat', now(), now())",
            (site_source_id, site_id, user_a),
        )
        cur.execute(
            "INSERT INTO event_sources (event_id, source_id, role, position) VALUES (%s, %s, 'direct', 0)",
            (event_id, ev_source_id),
        )
        cur.execute(
            "INSERT INTO case_sources (case_id, source_id, position, added_at) VALUES (%s, %s, 0, now())",
            (case_id, case_source_id),
        )

    alembic(pre_standalone_db, "upgrade", REVISION)

    with psycopg2.connect(pre_standalone_db) as conn, conn.cursor() as cur:
        cur.execute("SELECT id::text, owner_id::text, is_standalone FROM sources")
        rows = {sid: (owner_id, is_standalone) for sid, owner_id, is_standalone in cur.fetchall()}
        assert rows == {
            ev_source_id: (user_a, False),
            case_source_id: (user_b, False),
            site_source_id: (None, False),
            orphan_source_id: (None, False),
        }

        with pytest.raises(psycopg2.errors.CheckViolation):
            cur.execute("UPDATE sources SET is_standalone = true WHERE id = %s", (site_source_id,))
        conn.rollback()

        # Source content report target is allowed, and two targets together fail the check.
        report_id = str(uuid.uuid4())
        cur.execute(
            "INSERT INTO content_reports (id, source_id, reason, created_at) "
            "VALUES (%s, %s, 'other', now())",
            (report_id, ev_source_id),
        )
        conn.commit()
        with pytest.raises(psycopg2.errors.CheckViolation):
            cur.execute(
                "INSERT INTO content_reports (id, event_id, source_id, reason, created_at) "
                "VALUES (%s, %s, %s, 'other', now())",
                (str(uuid.uuid4()), event_id, ev_source_id),
            )
        conn.rollback()

    alembic(pre_standalone_db, "downgrade", DOWN_REVISION)

    with psycopg2.connect(pre_standalone_db) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'sources' "
            "AND column_name IN ('owner_id', 'is_standalone', 'copied_from_source_id', 'deleted_at', 'hidden_at')"
        )
        assert cur.fetchall() == []
        cur.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'content_reports' AND column_name = 'source_id'"
        )
        assert cur.fetchall() == []

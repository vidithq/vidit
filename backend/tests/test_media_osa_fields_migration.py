"""Migration ``f8b0d2e4a6c8`` adds OSA media columns and backfills ``mime`` from stored paths."""

import uuid

import psycopg2
import pytest

from tests._migrations import alembic, database_at

REVISION = "f8b0d2e4a6c8"
DOWN_REVISION = "e6a8c0d2f4b6"


@pytest.fixture
def pre_osa_media_db():
    with database_at("media_osa_fields", DOWN_REVISION) as url:
        yield url


def test_upgrade_adds_columns_backfills_mime_and_downgrades(pre_osa_media_db):
    user_id = str(uuid.uuid4())
    event_id = str(uuid.uuid4())
    source_id = str(uuid.uuid4())
    media_rows = [
        (str(uuid.uuid4()), None, event_id, "https://cdn.example/proof/a.jpg"),
        (str(uuid.uuid4()), None, event_id, "https://cdn.example/proof/b.JPEG?v=2#frag"),
        (str(uuid.uuid4()), None, event_id, "https://cdn.example/proof/c.png"),
        (str(uuid.uuid4()), None, event_id, "https://cdn.example/proof/d.webp"),
        (str(uuid.uuid4()), None, event_id, "https://cdn.example/proof/e.gif"),
        (str(uuid.uuid4()), None, event_id, "https://cdn.example/proof/f.mp4"),
        (str(uuid.uuid4()), None, event_id, "https://cdn.example/proof/g.webm"),
        (str(uuid.uuid4()), None, event_id, "https://cdn.example/proof/h.mov"),
        (str(uuid.uuid4()), None, event_id, "https://cdn.example/proof/i.pdf"),
        (str(uuid.uuid4()), source_id, None, "https://cdn.example/uploads/blob"),
    ]
    upload_rows = [
        (str(uuid.uuid4()), "uploads/u1.jpg", "image"),
        (str(uuid.uuid4()), "uploads/u2.mp4", "video"),
        (str(uuid.uuid4()), "uploads/u3.bin", "image"),
    ]

    with psycopg2.connect(pre_osa_media_db) as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO users (id, username, email, password_hash, is_active, created_at) "
            "VALUES (%s, 'u', 'u@example.com', 'x', true, now())",
            (user_id,),
        )
        cur.execute(
            "INSERT INTO events (id, owner_id, title, proof, status, version_no, detected_at, "
            "created_at, updated_at) VALUES (%s, %s, 't', '', 'detected', 0, now(), now(), now())",
            (event_id, user_id),
        )
        cur.execute(
            "INSERT INTO sources (id, event_id, title, level, kind, position, created_at, "
            "updated_at) VALUES (%s, %s, '', 'direct', 'other', 0, now(), now())",
            (source_id, event_id),
        )
        for media_id, src_id, evt_id, url in media_rows:
            cur.execute(
                "INSERT INTO media (id, source_id, event_id, storage_url, kind, sha256, created_at) "
                "VALUES (%s, %s, %s, %s, 'image', repeat('a', 64), now())",
                (media_id, src_id, evt_id, url),
            )
        for upload_id, key, kind in upload_rows:
            cur.execute(
                "INSERT INTO uploads (id, uploader_id, storage_key, kind, purpose, sha256, "
                "created_at, expires_at) "
                "VALUES (%s, %s, %s, %s, 'source', repeat('b', 64), now(), now() + interval '1 day')",
                (upload_id, user_id, key, kind),
            )

    alembic(pre_osa_media_db, "upgrade", REVISION)

    with psycopg2.connect(pre_osa_media_db) as conn, conn.cursor() as cur:
        cur.execute("SELECT storage_url, mime, original_sha256, credit, license FROM media")
        by_url = {url: (mime, orig, credit, lic) for url, mime, orig, credit, lic in cur.fetchall()}
        assert by_url == {
            "https://cdn.example/proof/a.jpg": ("image/jpeg", None, None, None),
            "https://cdn.example/proof/b.JPEG?v=2#frag": ("image/jpeg", None, None, None),
            "https://cdn.example/proof/c.png": ("image/png", None, None, None),
            "https://cdn.example/proof/d.webp": ("image/webp", None, None, None),
            "https://cdn.example/proof/e.gif": ("image/gif", None, None, None),
            "https://cdn.example/proof/f.mp4": ("video/mp4", None, None, None),
            "https://cdn.example/proof/g.webm": ("video/webm", None, None, None),
            "https://cdn.example/proof/h.mov": ("video/quicktime", None, None, None),
            "https://cdn.example/proof/i.pdf": ("application/pdf", None, None, None),
            "https://cdn.example/uploads/blob": (None, None, None, None),
        }

        cur.execute("SELECT storage_key, mime, original_sha256 FROM uploads")
        assert dict((k, (m, o)) for k, m, o in cur.fetchall()) == {
            "uploads/u1.jpg": ("image/jpeg", None),
            "uploads/u2.mp4": ("video/mp4", None),
            "uploads/u3.bin": (None, None),
        }

        cur.execute(
            "SELECT 1 FROM pg_indexes WHERE tablename = 'media' AND indexname = 'ix_media_original_sha256'"
        )
        assert cur.fetchone() is not None

    alembic(pre_osa_media_db, "downgrade", DOWN_REVISION)

    with psycopg2.connect(pre_osa_media_db) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'media' AND column_name IN ('original_sha256', 'mime', 'credit', 'license')"
        )
        assert cur.fetchall() == []
        cur.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'uploads' AND column_name IN ('original_sha256', 'mime')"
        )
        assert cur.fetchall() == []

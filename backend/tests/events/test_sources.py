"""Event sources: several per event with roles and capture devices, shared sources, the publish
floor, the caps, the two-layer upload, a file named by id, archived links, the derived graphic
flag, the source filters and search."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from io import BytesIO

import pytest
from PIL import Image

from app.config import settings
from app.models.event import Event
from app.models.media import Media
from app.models.source import EventSource, Source, SourceLink
from app.models.upload import Upload
from app.schemas.media import MediaRead
from app.services import uploads as uploads_service
from tests._fixtures import (
    TINY_JPEG,
    gif_bytes,
    make_event,
    storage_key,
    stored_bytes,
    stored_keys,
    stored_path,
)
from tests.conftest import login_as
from tests.events._helpers import (
    WORLD_BBOX,
    client,
    filed_source,
    source_spec,
    sources_field,
    stage_file,
    staged_proof,
)


def _create(user, conflict, sources, **overrides):
    payload = {
        "title": "Strike",
        "lat": 48.5,
        "lng": 34.5,
        "occurred_date": "2026-05-01",
        "proof": staged_proof(user),
        "conflict_ids": [str(conflict.id)],
        "sources": sources,
        **overrides,
    }
    return client.post(
        "/api/v1/events",
        headers=login_as(client, user),
        json=payload,
    )


def test_an_event_holds_several_sources_in_the_posted_order(author, conflict):
    later = stage_file(author)
    earlier = stage_file(author)
    indirect = stage_file(author)
    sources = sources_field(
        source_spec("https://ctx.example/article", role="context", capture_device=None),
        source_spec(
            "https://x.com/a/status/2",
            upload_id=later,
            captured_at="2026-05-01T10:00",
            title="Second angle",
        ),
        source_spec(
            "https://sat.example/after",
            role="indirect",
            capture_device="satellite",
            upload_id=indirect,
        ),
        source_spec(
            "https://t.me/c/1",
            upload_id=earlier,
            capture_device="drone",
            captured_at="2026-05-01T09:00",
            capture_position={"lat": 48.4, "lng": 34.4},
        ),
    )
    response = _create(author, conflict, sources)
    assert response.status_code == 201, response.text
    read = response.json()["sources"]
    assert [(s["role"], s["links"][0]["url"]) for s in read] == [
        ("context", "https://ctx.example/article"),
        ("direct", "https://x.com/a/status/2"),
        ("indirect", "https://sat.example/after"),
        ("direct", "https://t.me/c/1"),
    ]
    assert read[3]["capture_device"] == "drone"
    assert read[3]["capture_position"] == {"lat": 48.4, "lng": 34.4}
    assert read[1]["title"] == "Second angle"
    assert read[0]["media"] is None and read[0]["capture_device"] is None
    assert all(s["media"] is not None for s in read[1:])
    # The first source is a link. Its position rules out later sources for previews.
    assert response.json()["thumbnail"]["role"] == "proof"
    assert response.json()["thumbnail"]["storage_url"] in response.json()["proof"]


def test_an_edit_that_moves_the_sources_saves_their_new_order(author, conflict):
    created = _create(
        author,
        conflict,
        sources_field(
            source_spec("https://a.example", upload_id=stage_file(author)),
            source_spec("https://b.example", role="context"),
            source_spec("https://c.example", role="context"),
        ),
    )
    assert created.status_code == 201, created.text
    a, b, c = created.json()["sources"]

    def kept(source: dict) -> dict:
        media = source["media"]["id"] if source["media"] else None
        return source_spec(
            source["links"][0]["url"], id=source["id"], role=source["role"], media_id=media
        )

    edited = client.post(
        f"/api/v1/events/{created.json()['id']}/versions",
        headers=login_as(client, author),
        json={
            "title": "Where?",
            "lat": 48.5,
            "lng": 34.5,
            "occurred_date": "2026-05-01",
            "conflict_ids": [str(conflict.id)],
            "proof": created.json()["proof"],
            "sources": sources_field(kept(c), kept(a), kept(b)),
        },
    )
    assert edited.status_code == 200, edited.text
    assert [s["id"] for s in edited.json()["sources"]] == [c["id"], a["id"], b["id"]]
    read = client.get(f"/api/v1/events/{created.json()['id']}")
    assert [s["id"] for s in read.json()["sources"]] == [c["id"], a["id"], b["id"]]


@pytest.mark.parametrize("legacy", ["article", "official_statement", "other", "unknown"])
def test_legacy_non_capture_devices_are_rejected(author, conflict, legacy):
    sources = sources_field(source_spec(upload_id=stage_file(author), capture_device=legacy))
    assert _create(author, conflict, sources).status_code == 422


def test_one_url_list_holds_the_same_media_posted_in_several_places(author, conflict):
    sources = sources_field(
        source_spec(
            None,
            upload_id=stage_file(author),
            links=[
                {"url": "https://x.com/a/status/1", "posted_at": "2026-05-01T12:00"},
                {"url": "https://t.me/c/1", "posted_at": "2026-05-01T08:00"},
                {"url": "  "},
                {"url": "https://x.com/a/status/1"},
            ],
        )
    )
    response = _create(author, conflict, sources)
    assert response.status_code == 201, response.text
    links = response.json()["sources"][0]["links"]
    # Blanks and repeats dropped, ordered by post time.
    assert [link["url"] for link in links] == ["https://t.me/c/1", "https://x.com/a/status/1"]


# ── Publish floor ────────────────────────────────────────────────────────────


def test_context_sources_alone_do_not_publish(author, conflict):
    sources = sources_field(source_spec("https://ctx.example", role="context", capture_device=None))
    response = _create(author, conflict, sources)
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "source_required"


def test_a_direct_source_without_its_file_does_not_publish(author, conflict):
    response = _create(author, conflict, sources_field(source_spec()))
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "source_file_required"


def test_a_context_source_may_be_a_url_only(author, conflict):
    sources = sources_field(
        source_spec(upload_id=stage_file(author)),
        source_spec("https://news.example/report", role="context", capture_device=None),
    )
    assert _create(author, conflict, sources).status_code == 201


def test_capture_device_is_optional_and_accepts_osa_values(author, conflict):
    """``capture_device`` may be omitted or null for non-capture or unknown devices."""
    response = _create(author, conflict, filed_source(author, capture_device=None))
    assert response.status_code == 201, response.text
    assert response.json()["sources"][0]["capture_device"] is None


def test_a_media_only_source_publishes_and_an_empty_source_is_refused(author, conflict):
    media_only = _create(
        author, conflict, sources_field(source_spec(None, upload_id=stage_file(author)))
    )
    assert media_only.status_code == 201, media_only.text
    assert media_only.json()["sources"][0]["links"] == []
    assert media_only.json()["sources"][0]["media"] is not None

    empty = _create(
        author,
        conflict,
        sources_field(
            source_spec(upload_id=stage_file(author)),
            source_spec(None, role="context", capture_device=None),
        ),
    )
    assert empty.status_code == 400
    assert empty.json()["detail"]["code"] == "source_link_required"


def test_a_machine_detection_is_exempt_until_published(db, author):
    """A detection may hold a file-less source (or none); its sources are ``direct``."""
    row = make_event(db, author=author, status="draft", capture_device=None)
    assert [
        (link.role, link.source.capture_device, link.source.media) for link in row.event_sources
    ] == [("direct", None, None)]
    bare = make_event(db, author=author, status="draft", source_url=None)
    assert bare.sources == []


# Caps


def test_more_than_ten_sources_is_refused(author, conflict):
    sources = sources_field(
        source_spec(upload_id=stage_file(author)),
        *(source_spec(f"https://ctx.example/{i}", role="context") for i in range(10)),
    )
    response = _create(author, conflict, sources)
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "too_many_sources"


def test_more_than_ten_links_on_a_source_is_refused(author, conflict):
    links = [{"url": f"https://mirror.example/{i}"} for i in range(11)]
    sources = sources_field(source_spec(None, upload_id=stage_file(author), links=links))
    response = _create(author, conflict, sources)
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "too_many_source_links"


def test_a_source_url_must_be_a_web_link(author, conflict):
    response = _create(author, conflict, filed_source(author, url="javascript:alert(1)"))
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "invalid_source_url"


def test_a_malformed_sources_field_is_a_422(author, conflict):
    response = _create(author, conflict, [{"role": "primary"}])
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"][:3] == ["body", "sources", 0]


def test_one_source_takes_one_file(author, conflict):
    spec = source_spec(upload_id=stage_file(author), media_id=str(uuid.uuid4()))
    assert _create(author, conflict, sources_field(spec)).status_code == 422


# ── Two-layer upload ─────────────────────────────────────────────────────────


def test_an_upload_is_staged_then_taken_by_the_write(db, author, conflict):
    login_as(client, author)
    staged = client.post(
        "/api/v1/uploads",
        headers=login_as(client, author),
        files={"file": ("strike.jpg", TINY_JPEG, "image/jpeg")},
    )
    assert staged.status_code == 201, staged.text
    [body] = staged.json()
    assert body["kind"] == "image" and body["purpose"] == "source"
    assert body["original_filename"] == "strike.jpg"
    assert datetime.fromisoformat(body["expires_at"]) > datetime.now(UTC) + timedelta(hours=23)
    assert stored_path(storage_key(body["storage_url"])).exists()

    response = _create(author, conflict, sources_field(source_spec(upload_id=body["id"])))
    assert response.status_code == 201, response.text
    media = response.json()["sources"][0]["media"]
    assert media["storage_url"] == body["storage_url"]
    assert media["original_filename"] == "strike.jpg"
    db.expire_all()
    assert db.get(Upload, uuid.UUID(body["id"])) is None

    # Taken once: a second write naming it finds nothing.
    again = _create(author, conflict, sources_field(source_spec(upload_id=body["id"])))
    assert again.status_code == 400
    assert again.json()["detail"]["code"] == "upload_not_found"


def test_an_upload_is_its_uploaders_alone(author, second_user, conflict):
    upload_id = stage_file(second_user)
    response = _create(author, conflict, sources_field(source_spec(upload_id=upload_id)))
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "upload_not_found"


def test_an_unknown_upload_is_refused(author, conflict):
    response = _create(author, conflict, sources_field(source_spec(upload_id=str(uuid.uuid4()))))
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "upload_not_found"


def test_a_proof_upload_cannot_be_named_as_a_source_file(author, conflict):
    staged = client.post(
        "/api/v1/uploads",
        headers=login_as(client, author),
        data={"purpose": "proof"},
        files={"file": ("proof.jpg", TINY_JPEG, "image/jpeg")},
    ).json()[0]
    assert staged["purpose"] == "proof"
    response = _create(author, conflict, sources_field(source_spec(upload_id=staged["id"])))
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "upload_not_found"


def test_an_expired_upload_is_refused_and_reaped(db, author, conflict):
    upload_id = stage_file(author)
    row = db.get(Upload, uuid.UUID(upload_id))
    key = row.storage_key
    row.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    db.commit()

    response = _create(author, conflict, sources_field(source_spec(upload_id=upload_id)))
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "upload_expired"

    assert stored_path(key).exists()
    assert uploads_service.reap_expired_uploads(db) >= 1
    db.expire_all()
    assert db.get(Upload, uuid.UUID(upload_id)) is None
    assert not stored_path(key).exists()


def test_an_upload_refuses_a_disallowed_type(author):
    response = client.post(
        "/api/v1/uploads",
        headers=login_as(client, author),
        files={"file": ("notes.txt", b"hello", "text/plain")},
    )
    assert response.status_code == 400
    assert response.json()["detail"] == {
        "code": "invalid_file",
        "message": "Images and videos only.",
    }


def test_an_upload_refuses_an_oversized_file_in_megabytes(author, monkeypatch):
    monkeypatch.setattr(settings, "max_video_size", 2**20)
    response = client.post(
        "/api/v1/uploads",
        headers=login_as(client, author),
        files={"file": ("big.mp4", b"\x00" * (2**20 + 1), "video/mp4")},
    )
    assert response.status_code == 400
    assert response.json()["detail"] == {
        "code": "invalid_file",
        "message": "1 MB at most for a video.",
    }


def test_staged_uploads_are_capped_per_account(db, author, monkeypatch):
    monkeypatch.setattr(uploads_service, "MAX_PENDING_UPLOADS_PER_USER", 1)
    stage_file(author)
    response = client.post(
        "/api/v1/uploads",
        headers=login_as(client, author),
        files={"file": ("b.jpg", TINY_JPEG, "image/jpeg")},
    )
    assert response.status_code == 429
    assert response.json()["detail"]["code"] == "too_many_uploads"


def _post_gif(user, frames: int, filename: str = "comparison.gif"):
    return client.post(
        "/api/v1/uploads",
        headers=login_as(client, user),
        files={"file": (filename, gif_bytes(frames), "image/gif")},
    )


def test_a_gif_is_staged_as_one_png_per_frame(db, author, conflict):
    response = _post_gif(author, 2)
    assert response.status_code == 201, response.text
    items = response.json()
    assert [i["original_filename"] for i in items] == ["comparison-1.png", "comparison-2.png"]
    assert {i["kind"] for i in items} == {"image"}
    for index, item in enumerate(items):
        key = storage_key(item["storage_url"])
        assert key.endswith(".png")
        frame = Image.open(BytesIO(stored_bytes(key)))
        assert frame.format == "PNG"
        assert frame.convert("RGB").getpixel((0, 0)) == (40 * index, 0, 0)

    # Each frame is a file of its own: two sources take one each.
    specs = [source_spec(upload_id=item["id"]) for item in items]
    created = _create(author, conflict, sources_field(*specs))
    assert created.status_code == 201, created.text
    assert {s["media"]["storage_url"] for s in created.json()["sources"]} == {
        item["storage_url"] for item in items
    }


def test_a_single_frame_gif_is_staged_as_one_png(author):
    response = _post_gif(author, 1, filename="scan.gif")
    assert response.status_code == 201, response.text
    [item] = response.json()
    assert item["original_filename"] == "scan.png"
    assert storage_key(item["storage_url"]).endswith(".png")


def test_a_gif_past_the_frame_cap_is_refused_for_a_video(db, author):
    before = db.query(Upload).count()
    response = _post_gif(author, 7)
    assert response.status_code == 400
    detail = response.json()["detail"]
    assert detail["code"] == "evidence_processing_failed"
    assert "7 frames" in detail["message"] and "MP4" in detail["message"]
    assert db.query(Upload).count() == before
    assert not any(key.startswith("uploads/") for key in stored_keys())


def test_each_gif_frame_counts_toward_the_staged_file_cap(db, author, monkeypatch):
    monkeypatch.setattr(uploads_service, "MAX_PENDING_UPLOADS_PER_USER", 2)
    stage_file(author)
    response = _post_gif(author, 2)
    assert response.status_code == 429
    assert response.json()["detail"]["code"] == "too_many_uploads"


# ── A file named by id ───────────────────────────────────────────────────────


def test_another_events_file_cannot_be_named(author, second_user, conflict):
    first = _create(author, conflict, filed_source(author))
    media_id = first.json()["sources"][0]["media"]["id"]
    response = _create(second_user, conflict, sources_field(source_spec(media_id=media_id)))
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "source_media_not_found"


def test_a_source_may_take_a_sibling_sources_file(author, conflict):
    """A source naming the file of another source of the event takes it with its graphic
    flag, on the same stored object."""
    created = _create(
        author,
        conflict,
        sources_field(
            source_spec("https://example.com/a", upload_id=stage_file(author), is_graphic=True),
            source_spec("https://example.com/b", role="context"),
        ),
    )
    assert created.status_code == 201, created.text
    body = created.json()
    filed = next(s for s in body["sources"] if s["media"] is not None)
    bare = next(s for s in body["sources"] if s["media"] is None)
    response = client.post(
        f"/api/v1/events/{body['id']}/versions",
        headers=login_as(client, author),
        json={
            "title": "Strike",
            "lat": 48.5,
            "lng": 34.5,
            "occurred_date": "2026-05-01",
            "proof": body["proof"],
            "conflict_ids": [str(conflict.id)],
            "sources": sources_field(
                source_spec(
                    links=[{"url": "https://example.com/a"}, {"url": "https://example.com/b"}],
                    id=bare["id"],
                    media_id=filed["media"]["id"],
                )
            ),
        },
    )
    assert response.status_code == 200, response.text
    [merged] = response.json()["sources"]
    assert merged["id"] == bare["id"]
    assert merged["media"]["storage_url"] == filed["media"]["storage_url"]
    assert merged["is_graphic"] is True
    assert stored_path(storage_key(filed["media"]["storage_url"])).exists()


def test_an_event_edit_keeps_the_replaced_file_on_the_earlier_version(db, author, conflict):
    created = _create(author, conflict, filed_source(author))
    assert created.status_code == 201, created.text
    source = created.json()["sources"][0]
    key = storage_key(source["media"]["storage_url"])
    replacement = stage_file(author)
    edited = client.post(
        f"/api/v1/events/{created.json()['id']}/versions",
        headers=login_as(client, author),
        json={
            "title": "Where?",
            "lat": 48.5,
            "lng": 34.5,
            "occurred_date": "2026-05-01",
            "conflict_ids": [str(conflict.id)],
            "proof": created.json()["proof"],
            "sources": sources_field(source_spec(id=source["id"], upload_id=replacement)),
        },
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["sources"][0]["id"] == source["id"]
    assert stored_path(key).exists()
    db.expire_all()
    [earlier] = db.query(Source).filter(Source.head_id == uuid.UUID(source["id"])).all()
    assert earlier.media is not None and storage_key(earlier.media.storage_url) == key


def test_a_source_kept_by_id_keeps_its_file_and_a_dropped_one_stays_in_sources(
    db, author, conflict
):
    created = _create(
        author,
        conflict,
        sources_field(
            source_spec(upload_id=stage_file(author)),
            source_spec("https://ctx.example", role="context"),
        ),
    )
    assert created.status_code == 201, created.text
    kept, dropped = created.json()["sources"]
    edited = client.post(
        f"/api/v1/events/{created.json()['id']}/versions",
        headers=login_as(client, author),
        json={
            "title": "Where?",
            "lat": 48.5,
            "lng": 34.5,
            "occurred_date": "2026-05-01",
            "conflict_ids": [str(conflict.id)],
            "proof": created.json()["proof"],
            "sources": sources_field(
                source_spec(id=kept["id"], media_id=kept["media"]["id"], title="Renamed")
            ),
        },
    )
    assert edited.status_code == 200, edited.text
    [only] = edited.json()["sources"]
    assert (only["id"], only["title"], only["media"]["id"]) == (
        kept["id"],
        "Renamed",
        kept["media"]["id"],
    )
    assert db.get(Source, uuid.UUID(dropped["id"])) is not None


def test_a_foreign_source_id_is_refused(db, author, conflict):
    other = make_event(db, author=author)
    response = _create(
        author,
        conflict,
        sources_field(source_spec(id=str(other.sources[0].id), upload_id=stage_file(author))),
    )
    # A create has no stored sources, so any id names none of them.
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "source_not_found"


# ── Archived links ───────────────────────────────────────────────────────────


SNAPSHOT = "https://web.archive.org/web/20260501120000/https://example.com/source"


def test_a_link_carries_its_archived_copy(author, conflict):
    response = _create(author, conflict, filed_source(author, snapshot_url=SNAPSHOT))
    assert response.status_code == 201, response.text
    archived = response.json()["sources"][0]["links"][0]["archived"]
    assert archived["url"] == SNAPSHOT and archived["provider"] == "wayback"
    assert archived["archived_at"] is not None


def test_a_paste_that_is_not_a_snapshot_is_refused(author, conflict):
    response = _create(
        author, conflict, filed_source(author, snapshot_url="https://example.com/copy")
    )
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "snapshot_provider_not_allowed"


# ── Graphic flag ─────────────────────────────────────────────────────────────


def test_an_event_is_graphic_when_one_source_is(db, author, conflict):
    sources = sources_field(
        source_spec(upload_id=stage_file(author)),
        source_spec("https://x.com/b", upload_id=stage_file(author), is_graphic=True),
    )
    created = _create(author, conflict, sources)
    assert created.status_code == 201, created.text
    assert created.json()["is_graphic"] is True
    assert [s["is_graphic"] for s in created.json()["sources"]] == [False, True]
    listed = client.get("/api/v1/events", params={"author": author.username})
    assert listed.json()[0]["is_graphic"] is True
    plain = make_event(db, author=author)
    assert plain.is_graphic is False
    assert db.query(Event).filter(Event.is_graphic, Event.owner_id == author.id).count() == 1


# ── Filters and search ───────────────────────────────────────────────────────


def test_the_capture_device_and_role_filters_narrow_the_lists_and_the_map(db, author):
    drone = make_event(db, author=author, capture_device="drone")
    phone = make_event(db, author=author, capture_device="smartphone")
    for path, extra in (("/api/v1/events", {}), ("/api/v1/events/points", {"bbox": WORLD_BBOX})):
        by_device = client.get(
            path, params={"capture_device": "drone", "author": author.username, **extra}
        )
        assert by_device.status_code == 200, by_device.text
        ids = {row["id"] if isinstance(row, dict) else row[0] for row in by_device.json()}
        assert str(drone.id) in ids and str(phone.id) not in ids
    by_role = client.get("/api/v1/events", params={"role": "indirect", "author": author.username})
    assert by_role.json() == []
    assert client.get("/api/v1/events", params={"capture_device": "periscope"}).status_code == 422
    assert client.get("/api/v1/events", params={"role": "primary"}).status_code == 422


def test_a_shared_source_carries_independent_roles_across_two_events(db, author, conflict):
    shared = Source(
        capture_device="drone",
        is_graphic=True,
        links=[SourceLink(url="https://t.me/shared/1")],
    )
    direct_event = make_event(
        db,
        author=author,
        sources=[EventSource(source=shared, role="direct", position=0)],
    )
    context_event = make_event(
        db,
        author=author,
        sources=[EventSource(source=shared, role="context", position=0)],
    )

    direct_read = client.get(f"/api/v1/events/{direct_event.id}").json()
    context_read = client.get(f"/api/v1/events/{context_event.id}").json()
    assert direct_read["sources"][0]["id"] == context_read["sources"][0]["id"] == str(shared.id)
    assert direct_read["sources"][0]["role"] == "direct"
    assert context_read["sources"][0]["role"] == "context"
    assert direct_read["is_graphic"] is True and context_read["is_graphic"] is True

    direct_ids = {
        row["id"]
        for row in client.get(
            "/api/v1/events", params={"role": "direct", "author": author.username}
        ).json()
    }
    context_ids = {
        row["id"]
        for row in client.get(
            "/api/v1/events", params={"role": "context", "author": author.username}
        ).json()
    }
    assert direct_ids == {str(direct_event.id)}
    assert context_ids == {str(context_event.id)}

    # Replacing sources on one event detaches the join row but leaves the shared source intact for the other.
    edited = client.post(
        f"/api/v1/events/{context_event.id}/versions",
        headers=login_as(client, author),
        json={
            "title": "Detached",
            "lat": 48.5,
            "lng": 34.5,
            "occurred_date": "2026-05-01",
            "proof": staged_proof(author),
            "conflict_ids": [str(conflict.id)],
            "sources": filed_source(author, url="https://example.com/replacement"),
        },
    )
    assert edited.status_code == 200, edited.text
    db.expire_all()
    assert db.get(Source, shared.id) is not None
    still_direct = client.get(f"/api/v1/events/{direct_event.id}").json()
    assert still_direct["sources"][0]["id"] == str(shared.id)


def test_osa_source_capture_device_and_link_precision_round_trip(author, conflict):
    spec = source_spec(
        None,
        capture_device="body_cam",
        upload_id=stage_file(author),
        links=[
            {
                "url": "https://t.me/localwitness/42",
                "posted_at": "2026-05-01T00:00:00Z",
                "posted_at_precision": "day",
                "snapshot_url": SNAPSHOT,
            }
        ],
    )
    created = _create(author, conflict, sources_field(spec))
    assert created.status_code == 201, created.text
    [src] = created.json()["sources"]
    assert src["capture_device"] == "body_cam"
    [link] = src["links"]
    assert link["posted_at_precision"] == "day"
    assert link["archived"]["provider"] == "wayback"


def test_search_matches_source_titles_and_urls(db, author):
    geo = make_event(db, author=author, title="Bridge", source_url="https://t.me/frontline/4242")
    geo.sources[0].title = "Thermal footage"
    db.commit()
    for q in ("thermal", "t.me/frontline/4242"):
        response = client.get("/api/v1/search", params={"q": q, "type": "event"})
        assert response.status_code == 200
        assert str(geo.id) in {hit["id"] for hit in response.json()["hits"]}, q


def test_a_proof_image_is_a_media_row_of_the_event_not_of_a_source(db, author, conflict):
    created = _create(author, conflict, filed_source(author))
    event = db.get(Event, uuid.UUID(created.json()["id"]))
    proof = [m for m in event.media]
    assert len(proof) == 1 and proof[0].source_id is None and proof[0].role == "proof"
    assert db.query(Media).filter(Media.source_id == event.sources[0].id).one().role == "source"


def test_the_media_read_names_a_source_file_and_a_proof_image(db, author, conflict):
    created = _create(author, conflict, filed_source(author))
    assert created.json()["sources"][0]["media"]["role"] == "source"
    event = db.get(Event, uuid.UUID(created.json()["id"]))
    assert [MediaRead.model_validate(m).role for m in event.media] == ["proof"]


# ── Imagery warnings ─────────────────────────────────────────────────────────


MAPS_LINK = "https://www.google.com/maps/@47.09,37.54,500m/data=!3m1!1e3"


def test_an_imagery_source_carries_warnings_and_still_publishes(author, conflict):
    sources = sources_field(
        source_spec(upload_id=stage_file(author)),
        source_spec(MAPS_LINK, role="context", capture_device="satellite"),
        source_spec("https://aerial.example/frame/1", role="context", capture_device="aircraft"),
    )
    response = _create(author, conflict, sources)
    assert response.status_code == 201, response.text
    footage, satellite, aircraft = response.json()["sources"]
    assert footage["warnings"] == []
    assert [(w["code"], w["url"]) for w in satellite["warnings"]] == [
        ("provider_not_reopenable", MAPS_LINK),
        ("capture_date_missing", None),
    ]
    assert aircraft["capture_device"] == "aircraft"
    assert [w["code"] for w in aircraft["warnings"]] == ["provider_unknown", "capture_date_missing"]
    read = client.get(f"/api/v1/events/{response.json()['id']}").json()
    assert read["sources"][1]["warnings"] == satellite["warnings"]


def test_the_check_names_each_links_provider_and_the_warnings(author):
    earth = "https://earth.google.com/web/@47.09,37.54,50a,2000d,35y,0h,0t,0r"
    response = client.post(
        "/api/v1/sources/check",
        headers=login_as(client, author),
        json={
            "capture_device": "satellite",
            "captured_at": "2024-07-12T10:00",
            "links": [{"url": earth}, {"url": "https://news.example/a", "snapshot_url": None}],
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    first, second = body["links"]
    assert first["provider"]["id"] == "google_earth"
    assert first["provider"]["credit"] and first["provider"]["help"]
    assert second == {"url": "https://news.example/a", "provider": None}
    assert [(w["code"], w["url"]) for w in body["warnings"]] == [("permalink_shape", earth)]


def test_the_check_needs_an_account_and_an_imagery_device(author):
    assert (
        client.post("/api/v1/sources/check", json={"capture_device": "satellite"}).status_code
        == 401
    )
    response = client.post(
        "/api/v1/sources/check",
        headers=login_as(client, author),
        json={"capture_device": "drone"},
    )
    assert response.status_code == 422


def test_cited_source_clips_round_trip_version_and_foreign_source(author, make_user, conflict):
    clips = [{"start_s": 3.5, "end_s": 8.0}, {"start_s": 14.2, "end_s": 19.0}]
    spec = {**source_spec(upload_id=stage_file(author)), "clips": clips}
    created = _create(author, conflict, sources_field(spec))
    assert created.status_code == 201, created.text
    event_id = created.json()["id"]
    source_id = created.json()["sources"][0]["id"]
    assert created.json()["sources"][0]["clips"] == clips

    updated_clips = [{"start_s": 5.0, "end_s": 9.5}]
    body = created.json()
    edit = client.post(
        f"/api/v1/events/{event_id}/versions",
        headers=login_as(client, author),
        json={
            "title": body["title"],
            "lat": body["coords"]["lat"],
            "lng": body["coords"]["lng"],
            "occurred_date": body["occurred_date"],
            "conflict_ids": [str(conflict.id)],
            "proof": body["proof"],
            "note": "Narrow clip range",
            "sources": sources_field(
                {
                    "id": source_id,
                    "role": "direct",
                    "clips": updated_clips,
                    "links": [{"url": body["sources"][0]["links"][0]["url"]}],
                    "media_id": body["sources"][0]["media"]["id"],
                }
            ),
        },
    )
    assert edit.status_code == 200, edit.text
    assert edit.json()["version_no"] == 2
    assert edit.json()["sources"][0]["clips"] == updated_clips

    versions_resp = client.get(f"/api/v1/events/{event_id}/versions/1")
    assert versions_resp.status_code == 200
    assert versions_resp.json()["snapshot"]["sources"][0]["clips"] == clips

    # Another analyst citing the same source sets their own clips without editing the source.
    other = make_user("clipciter")
    other_clips = [{"start_s": 21.0, "end_s": 25.5}]
    other_event = _create(
        other,
        conflict,
        sources_field({"source_id": source_id, "role": "direct", "clips": other_clips}),
    )
    assert other_event.status_code == 201, other_event.text
    assert other_event.json()["sources"][0]["clips"] == other_clips
    assert client.get(f"/api/v1/events/{event_id}").json()["sources"][0]["clips"] == updated_clips


@pytest.mark.parametrize(
    "bad_clips",
    [
        [],
        [{"start_s": -1.0, "end_s": 4.0}],
        [{"start_s": 5.0, "end_s": 5.0}],
        [{"start_s": 8.0, "end_s": 4.0}],
        [{"start_s": 4.0, "end_s": 10.0}, {"start_s": 9.0, "end_s": 12.0}],
        [{"start_s": 10.0, "end_s": 14.0}, {"start_s": 2.0, "end_s": 5.0}],
    ],
)
def test_cited_source_invalid_clips_are_rejected(author, conflict, bad_clips):
    spec = {**source_spec(upload_id=stage_file(author)), "clips": bad_clips}
    response = _create(author, conflict, sources_field(spec))
    assert response.status_code == 422

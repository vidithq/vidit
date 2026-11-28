"""Write path for ``POST /events``: JSON validation, the conflict floor, and staged
proof-image intake. The sources and their floor are covered in ``test_sources.py``.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from io import BytesIO

from PIL import Image

from app.config import settings
from app.models.event import Event
from app.models.media import Media
from app.models.upload import Upload
from app.services.evidence_processing import UNREADABLE_IMAGE_MESSAGE
from app.services.sanitize import extract_image_srcs
from tests._fixtures import TINY_JPEG, gif_bytes, storage_key, stored_path
from tests.conftest import login_as
from tests.events._helpers import (
    WORLD_BBOX,
    client,
    filed_source,
    proof_html,
    source_spec,
    sources_field,
    stage_file,
    stage_proof,
    staged_proof,
)


def _body(author, conflict=None, *, sources=None, proof=None, **overrides):
    """The minimal happy-path JSON create body: one direct source and one staged proof image."""
    payload = {
        "title": "x",
        "lat": 0.0,
        "lng": 0.0,
        "occurred_date": "2026-05-01",
        "proof": proof if proof is not None else staged_proof(author),
        "sources": sources if sources is not None else filed_source(author),
    }
    if conflict is not None:
        payload["conflict_ids"] = [str(conflict.id)]
    payload.update(overrides)
    return payload


def _post(author, payload):
    return client.post(
        "/api/v1/events",
        headers=login_as(client, author),
        json=payload,
    )


def _use_local_storage(monkeypatch, tmp_path) -> None:
    from app.services import storage as storage_module

    monkeypatch.setattr(storage_module.settings, "storage_backend", "local")
    monkeypatch.setattr(storage_module.settings, "local_storage_dir", str(tmp_path))


def test_create_requires_authentication():
    """Anon POST short-circuits in the dependency before body parsing."""
    response = client.post("/api/v1/events")
    assert response.status_code == 401


def test_create_requires_the_sources_field(author, conflict):
    """``sources`` is required: FastAPI 422s before the handler runs."""
    payload = _body(author, conflict)
    del payload["sources"]
    assert _post(author, payload).status_code == 422


def test_create_rejects_invalid_latitude(author):
    """A malformed coordinate 400s before the write."""
    response = _post(author, _body(author, lat=95.0))
    assert response.status_code == 400
    detail = response.json()["detail"]
    assert detail["code"] == "invalid_coordinates"
    assert "Latitude" in detail["message"]


def test_create_rejects_a_capture_position_off_the_globe(author, conflict):
    sources = filed_source(author, capture_position={"lat": 10.0, "lng": 190.0})
    response = _post(author, _body(author, conflict, sources=sources))
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "invalid_coordinates"


def test_create_rejects_invalid_occurred_date(author):
    """A bad ``occurred_date`` is a 422 at the Pydantic boundary."""
    response = _post(author, _body(author, occurred_date="not-a-date"))
    assert response.status_code == 422
    assert any(err["loc"] == ["body", "occurred_date"] for err in response.json()["detail"])


def test_create_rejects_offset_occurred_time(author, conflict):
    """``occurred_time`` stores a naive UTC time of day; an offset is a 422."""
    response = _post(author, _body(author, conflict, occurred_time="14:30:00Z"))
    assert response.status_code == 422
    assert any(err["loc"] == ["body", "occurred_time"] for err in response.json()["detail"])


def test_create_rejects_blank_title(author, conflict):
    response = _post(author, _body(author, conflict, title="   "))
    assert response.status_code == 422
    assert any(err["loc"] == ["body", "title"] for err in response.json()["detail"])


def test_list_rejects_malformed_date_filter(author):
    """A bad ``submitted_to`` is a 422, not a 500 from a malformed Postgres timestamp."""
    response = client.get(
        f"/api/v1/events/points?bbox={WORLD_BBOX}&submitted_to=not-a-date",
        headers=login_as(client, author),
    )
    assert response.status_code == 422
    # Junk after the date is rejected too: the datetime tolerance covers only a T or
    # space separated tail.
    glued = client.get(
        f"/api/v1/events/points?bbox={WORLD_BBOX}&occurred_date_from=2026-05-0199",
        headers=login_as(client, author),
    )
    assert glued.status_code == 422


def test_create_rejects_too_many_proof_images(author, conflict):
    """A proof citing past ``max_proof_images_per_event`` images is rejected with 422."""
    urls = [stage_proof(author, filename=f"p-{i}.jpg") for i in range(11)]
    proof = "".join(f'<img src="{url}">' for url in urls)
    response = _post(author, _body(author, conflict, proof=proof))
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["code"] == "too_many_files"
    assert "proof images" in detail["message"]


def test_a_gif_staged_as_proof_splits_into_png_frames_with_no_derivatives(db, author, conflict):
    staged = client.post(
        "/api/v1/uploads",
        headers=login_as(client, author),
        data={"purpose": "proof"},
        files={"file": ("compare.gif", gif_bytes(2), "image/gif")},
    )
    assert staged.status_code == 201, staged.text
    items = staged.json()
    assert len(items) == 2
    assert all(item["purpose"] == "proof" for item in items)
    assert [item["original_filename"] for item in items] == ["compare-1.png", "compare-2.png"]
    for item in items:
        key = storage_key(item["storage_url"])
        assert key.startswith("proof/") and key.endswith(".png")
        assert not stored_path(key.replace(".png", "_thumb.jpg")).exists()
        assert not stored_path(key.replace(".png", "_hero.jpg")).exists()

    proof = "<p>Before and after.</p>" + "".join(
        f'<img src="{item["storage_url"]}" alt="Depot">' for item in items
    )
    response = _post(author, _body(author, conflict, proof=proof))
    assert response.status_code == 201, response.text
    body = response.json()
    srcs = extract_image_srcs(body["proof"])
    assert srcs == [item["storage_url"] for item in items]
    assert body["proof"].count('alt="Depot"') == 2

    rows = db.query(Media).filter(
        Media.event_id == uuid.UUID(body["id"]), Media.source_id.is_(None)
    )
    by_url = {m.storage_url: m.original_filename for m in rows}
    assert [by_url[src] for src in srcs] == ["compare-1.png", "compare-2.png"]


def test_each_gif_frame_counts_toward_the_proof_image_ceiling(author, conflict, monkeypatch):
    monkeypatch.setattr(settings, "max_proof_images_per_event", 1)
    staged = client.post(
        "/api/v1/uploads",
        headers=login_as(client, author),
        data={"purpose": "proof"},
        files={"file": ("compare.gif", gif_bytes(2), "image/gif")},
    )
    assert staged.status_code == 201, staged.text
    proof = "".join(f'<img src="{item["storage_url"]}">' for item in staged.json())
    response = _post(author, _body(author, conflict, proof=proof))
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "too_many_files"


def test_proof_upload_rejects_video(author):
    """A proof upload takes images only: a video could never render in the proof body."""
    response = client.post(
        "/api/v1/uploads",
        headers=login_as(client, author),
        data={"purpose": "proof"},
        files={"file": ("clip.mp4", b"\x00\x00\x00 ftypmp42", "video/mp4")},
    )
    assert response.status_code == 400
    detail = response.json()["detail"]
    assert detail["code"] == "invalid_file"
    assert detail["message"] == "A proof takes images only."


def test_create_rejects_a_proof_over_a_sanitiser_cap(author):
    """A proof past the sanitiser's tag-count cap is ``invalid_proof``."""
    response = _post(author, _body(author, proof="<br>" * 10_001))
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "invalid_proof"


def test_create_rejects_proof_without_image(author, conflict):
    """A proof body with no inline image 400s."""
    response = _post(author, _body(author, conflict, proof="<p>words only</p>"))
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "proof_image_required"


def test_create_rejects_unknown_proof_upload_url(author, conflict):
    """A proof URL on the media host that matches no staged proof upload is ``upload_not_found``."""
    bogus = f"http://localhost:8000/local-storage/proof/{author.id}/{uuid.uuid4()}.jpg"
    response = _post(author, _body(author, conflict, proof=proof_html(bogus)))
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "upload_not_found"


def test_create_rejects_another_users_staged_proof_upload(author, second_user, conflict):
    """A staged proof upload belongs to its uploader alone."""
    other_url = stage_proof(second_user)
    response = _post(author, _body(author, conflict, proof=proof_html(other_url)))
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "upload_not_found"


def test_create_rejects_expired_proof_upload(db, author, conflict):
    staged = client.post(
        "/api/v1/uploads",
        headers=login_as(client, author),
        data={"purpose": "proof"},
        files={"file": ("proof-1.jpg", TINY_JPEG, "image/jpeg")},
    ).json()[0]
    row = db.get(Upload, uuid.UUID(staged["id"]))
    row.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    db.commit()

    response = _post(author, _body(author, conflict, proof=proof_html(staged["storage_url"])))
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "upload_expired"


def test_create_rejects_a_source_upload_cited_as_proof_image(author, conflict):
    """A ``purpose=source`` upload cannot be promoted as a proof image."""
    staged = client.post(
        "/api/v1/uploads",
        headers=login_as(client, author),
        files={"file": ("footage.jpg", TINY_JPEG, "image/jpeg")},
    ).json()[0]
    response = _post(author, _body(author, conflict, proof=proof_html(staged["storage_url"])))
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "upload_not_found"


def test_create_rejects_missing_conflict(author):
    response = _post(author, _body(author))
    assert response.status_code == 400
    detail = response.json()["detail"]
    assert detail["code"] == "conflict_required"
    assert "conflict" in detail["message"].lower()


def test_create_rejects_an_unknown_conflict(author):
    """A bogus conflict id resolves to nothing and fails like an empty list."""
    response = _post(author, _body(author, conflict_ids=[str(uuid.uuid4())]))
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "conflict_required"


def test_create_needs_no_tag(author, conflict):
    """A conflict and the evidence publish; tags are optional."""
    response = _post(author, _body(author, conflict))
    assert response.status_code == 201, response.text
    assert response.json()["tags"] == []


def test_create_succeeds_with_full_floor(db, author, conflict, free_tag, tmp_path, monkeypatch):
    """The staged proof upload promotes to a proof media row beside the source's file and
    leaves the ``uploads`` table."""
    _use_local_storage(monkeypatch, tmp_path)
    sources = filed_source(author, capture_position={"lat": 48.6, "lng": 34.6})
    proof_url = stage_proof(author)

    response = _post(
        author,
        _body(
            author,
            conflict,
            sources=sources,
            proof=proof_html(proof_url),
            title="valid create",
            lat=48.5,
            lng=34.5,
            tag_ids=[str(free_tag.id)],
        ),
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert [t["name"] for t in body["tags"]] == [free_tag.name]
    assert [c["name"] for c in body["conflicts"]] == [conflict.name]
    assert body["status"] == "geolocated"
    assert body["coords"] == {"lat": 48.5, "lng": 34.5}
    [source] = body["sources"]
    assert source["capture_position"] == {"lat": 48.6, "lng": 34.6}
    # The creator is the owner AND the first geolocator (durable credit).
    assert body["owner"]["username"] == author.username
    assert [g["username"] for g in body["geolocators"]] == [author.username]
    srcs = extract_image_srcs(body["proof"])
    assert srcs == [proof_url]

    rows = db.query(Media).filter(Media.event_id == uuid.UUID(body["id"])).all()
    proof_row = next(m for m in rows if m.source_id is None)
    assert proof_row.storage_url == proof_url
    assert proof_row.sha256 and len(proof_row.sha256) == 64
    assert proof_row.original_filename == "proof-1.jpg"
    assert db.query(Upload).filter(Upload.uploader_id == author.id).count() == 0
    assert db.query(Media).filter(Media.source_id == uuid.UUID(source["id"])).one().id == (
        uuid.UUID(source["media"]["id"])
    )


def test_create_round_trips_link_posted_at_and_occurred_time(
    db, author, conflict, tmp_path, monkeypatch
):
    """A link's ``posted_at`` and the event's ``occurred_time`` round-trip; an omitted
    ``occurred_time`` is null."""
    _use_local_storage(monkeypatch, tmp_path)

    def _base():
        sources = filed_source(author, url="https://t.me/c/1", posted_at="2026-05-03T08:15")
        return _body(author, conflict, sources=sources, title="with source time")

    with_time = _post(author, {**_base(), "occurred_time": "14:30"})
    assert with_time.status_code == 201, with_time.text
    [link] = with_time.json()["sources"][0]["links"]
    assert link["posted_at"].startswith("2026-05-03T08:15")
    assert with_time.json()["occurred_time"] == "14:30:00"

    without = _post(author, _base())
    assert without.status_code == 201, without.text
    assert without.json()["occurred_time"] is None


def test_create_accepts_missing_occurred_date(db, author, conflict, tmp_path, monkeypatch):
    """An omitted ``occurred_date`` reads as Unknown."""
    _use_local_storage(monkeypatch, tmp_path)
    payload = _body(author, conflict, title="date unknown")
    del payload["occurred_date"]

    response = _post(author, payload)
    assert response.status_code == 201, response.text
    assert response.json()["occurred_date"] is None


def test_proof_upload_rejects_corrupt_image_and_leaves_no_orphan(db, author, tmp_path, monkeypatch):
    """A corrupt proof upload fails at staging and leaves no file in storage."""
    _use_local_storage(monkeypatch, tmp_path)
    response = client.post(
        "/api/v1/uploads",
        headers=login_as(client, author),
        data={"purpose": "proof"},
        files={"file": ("proof-1.jpg", b"\xff\xd8\xff\xd9", "image/jpeg")},
    )
    assert response.status_code == 400
    detail = response.json()["detail"]
    assert detail["code"] == "evidence_processing_failed"
    assert detail["message"]

    proof_dir = tmp_path / "proof"
    leaked = list(proof_dir.rglob("*.jpg")) if proof_dir.exists() else []
    assert leaked == [], f"Orphans after failed proof upload: {leaked}"
    assert db.query(Upload).filter(Upload.uploader_id == author.id).count() == 0


def test_failed_create_leaves_staged_uploads_for_retry(db, author, conflict, tmp_path, monkeypatch):
    """A failed event write leaves both staged source and proof uploads intact for a retry."""
    _use_local_storage(monkeypatch, tmp_path)
    upload_id = stage_file(author)
    proof_url = stage_proof(author)

    failed = _post(
        author,
        _body(
            author,
            sources=sources_field(source_spec(upload_id=upload_id)),
            proof=proof_html(proof_url),
            title="retry test",
        ),
    )
    assert failed.status_code == 400
    assert failed.json()["detail"]["code"] == "conflict_required"
    assert db.query(Event).filter(Event.owner_id == author.id).count() == 0

    retry = _post(
        author,
        _body(
            author,
            conflict,
            sources=sources_field(source_spec(upload_id=upload_id)),
            proof=proof_html(proof_url),
            title="retry test",
        ),
    )
    assert retry.status_code == 201, retry.text


def test_an_upload_names_the_accepted_formats_when_refusing_an_image(author):
    """An undecodable file is refused whatever type it declares, naming the allowed
    formats."""
    tiff = BytesIO()
    Image.new("RGB", (4, 4)).save(tiff, format="TIFF")

    response = client.post(
        "/api/v1/uploads",
        headers=login_as(client, author),
        files={"file": ("scan.png", tiff.getvalue(), "image/png")},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == {
        "code": "evidence_processing_failed",
        "message": UNREADABLE_IMAGE_MESSAGE,
    }

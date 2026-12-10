"""OSA media fields: ``original_sha256`` and ``mime`` across uploads, events, proof images,
sites, and detection imports."""

from __future__ import annotations

import hashlib
import uuid
from datetime import date
from io import BytesIO

from PIL import Image

from app.models.event import STATUS_DRAFT, Event
from app.models.media import Media
from app.services.detection import persist_detections
from app.services.evidence_processing import strip_metadata
from app.services.storage import content_sha256, get_storage
from app.services.tweet_ingest import (
    Detection,
    ParsedCoord,
    ParsedMedia,
    Resolution,
)
from tests._fixtures import TINY_MP4, gif_bytes, make_event, store_bytes
from tests.conftest import login_as
from tests.events._helpers import (
    client,
    proof_html,
    source_spec,
    sources_field,
    stage_file,
)


def _exif_jpeg() -> bytes:
    """A 4x4 JPEG carrying a minimal EXIF block so stripping re-encodes it to different bytes."""
    img = Image.new("RGB", (4, 4), "navy")
    buf = BytesIO()
    exif = (
        b"Exif\x00\x00"
        b"II*\x00"
        b"\x08\x00\x00\x00"
        b"\x01\x00"
        b"\x12\x01"
        b"\x03\x00"
        b"\x01\x00\x00\x00"
        b"\x01\x00\x00\x00"
        b"\x00\x00\x00\x00"
    )
    img.save(buf, format="JPEG", quality=85, exif=exif)
    return buf.getvalue()


def _stripped_png() -> bytes:
    """A minimal PNG whose bytes survive ``strip_metadata`` unchanged."""
    img = Image.new("RGB", (4, 4), "red")
    buf = BytesIO()
    img.save(buf, format="PNG")
    return strip_metadata(buf.getvalue(), "image/png")


def _upload(user, content: bytes, filename: str, content_type: str, *, purpose: str | None = None):
    data = {"purpose": purpose} if purpose is not None else {}
    return client.post(
        "/api/v1/uploads",
        headers=login_as(client, user),
        data=data,
        files={"file": (filename, content, content_type)},
    )


def test_upload_records_original_sha256_and_mime_when_reencoded(author):
    raw = _exif_jpeg()
    raw_digest = hashlib.sha256(raw).hexdigest()

    response = _upload(author, raw, "camera.jpg", "image/jpeg")
    assert response.status_code == 201, response.text
    [staged] = response.json()

    assert staged["mime"] == "image/jpeg"
    assert staged["original_sha256"] == raw_digest
    assert staged["sha256"] != raw_digest


def test_upload_records_null_original_sha256_when_bytes_unchanged_and_for_gif_and_video(author):
    png = _stripped_png()
    png_resp = _upload(author, png, "clean.png", "image/png")
    assert png_resp.status_code == 201, png_resp.text
    [png_item] = png_resp.json()
    assert png_item["mime"] == "image/png"
    assert png_item["original_sha256"] is None
    assert png_item["sha256"] == hashlib.sha256(png).hexdigest()

    gif_resp = _upload(author, gif_bytes(2), "anim.gif", "image/gif")
    assert gif_resp.status_code == 201, gif_resp.text
    frames = gif_resp.json()
    assert len(frames) == 2
    assert all(frame["mime"] == "image/png" for frame in frames)
    assert all(frame["original_sha256"] is None for frame in frames)

    video_resp = _upload(author, TINY_MP4, "clip.mp4", "video/mp4")
    assert video_resp.status_code == 201, video_resp.text
    [video_item] = video_resp.json()
    assert video_item["mime"] == "video/mp4"
    assert video_item["original_sha256"] is None
    assert video_item["sha256"] == hashlib.sha256(TINY_MP4).hexdigest()


def test_event_create_populates_osa_fields_on_source_and_proof_media(db, author, conflict):
    raw_source = _exif_jpeg()
    raw_proof = _exif_jpeg()
    [src_up] = _upload(author, raw_source, "src.jpg", "image/jpeg").json()
    [prf_up] = _upload(author, raw_proof, "prf.jpg", "image/jpeg", purpose="proof").json()

    response = client.post(
        "/api/v1/events",
        headers=login_as(client, author),
        json={
            "title": "Strike",
            "lat": 48.5,
            "lng": 34.5,
            "occurred_date": "2026-05-01",
            "proof": proof_html(prf_up["storage_url"]),
            "conflict_ids": [str(conflict.id)],
            "sources": sources_field(
                source_spec(
                    "https://example.com/1",
                    upload_id=src_up["id"],
                )
            ),
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    src_media = body["sources"][0]["media"]
    assert src_media["sha256"] == src_up["sha256"]
    assert src_media["original_sha256"] == hashlib.sha256(raw_source).hexdigest()
    assert src_media["mime"] == "image/jpeg"

    geo = db.get(Event, uuid.UUID(body["id"]))
    assert geo is not None
    [proof_row] = geo.media
    assert proof_row.sha256 == prf_up["sha256"]
    assert proof_row.original_sha256 == hashlib.sha256(raw_proof).hexdigest()
    assert proof_row.mime == "image/jpeg"


def test_from_proof_carries_original_sha256_and_mime_to_staged_source_upload(db, author, conflict):
    raw = _exif_jpeg()
    [prf_up] = _upload(author, raw, "prf.jpg", "image/jpeg", purpose="proof").json()
    ev = client.post(
        "/api/v1/events",
        headers=login_as(client, author),
        json={
            "title": "Locate this",
            "lat": 48.5,
            "lng": 34.5,
            "occurred_date": "2026-05-01",
            "conflict_ids": [str(conflict.id)],
            "proof": proof_html(prf_up["storage_url"]),
            "sources": sources_field(
                source_spec("https://example.com/1", upload_id=stage_file(author))
            ),
        },
    )
    assert ev.status_code == 201, ev.text
    event_id = ev.json()["id"]

    copied = client.post(
        "/api/v1/uploads/from-proof",
        headers=login_as(client, author),
        json={"event_id": event_id, "url": prf_up["storage_url"]},
    )
    assert copied.status_code == 201, copied.text
    staged = copied.json()
    assert staged["mime"] == "image/jpeg"
    assert staged["original_sha256"] == hashlib.sha256(raw).hexdigest()
    assert staged["sha256"] == prf_up["sha256"]


def test_site_create_carries_mime_and_original_sha256(author):
    raw = _exif_jpeg()
    [up] = _upload(author, raw, "sat.jpg", "image/jpeg").json()
    copernicus = (
        "https://browser.dataspace.copernicus.eu/?zoom=14&lat=10&lng=30&datasetId=S2_L2A_CDAS"
        "&layerId=1_TRUE_COLOR&fromTime=2025-01-01T00:00:00.000Z&toTime=2025-01-01T23:59:59.999Z"
    )
    ring = [[29.9, 9.9], [30.1, 9.9], [30.1, 10.1], [29.9, 10.1], [29.9, 9.9]]

    response = client.post(
        "/api/v1/sites",
        headers=login_as(client, author),
        json={
            "name": "Depot",
            "kind": "depot",
            "contour": {"type": "Polygon", "coordinates": [ring]},
            "source": {
                "captured_at": "2025-01-01T10:00:00Z",
                "links": [{"url": copernicus}],
                "upload_id": up["id"],
            },
        },
    )
    assert response.status_code == 201, response.text
    media = response.json()["sources"][0]["media"]
    assert media["mime"] == "image/jpeg"
    assert media["original_sha256"] == hashlib.sha256(raw).hexdigest()


def test_detection_import_populates_and_preserves_original_sha256_and_mime(db, author):
    src_raw = _exif_jpeg()
    prf_raw = _exif_jpeg()
    files = {
        "https://pbs.twimg.com/media/src.jpg": (src_raw, "image/jpeg"),
        "https://pbs.twimg.com/media/prf.jpg": (prf_raw, "image/jpeg"),
    }

    def fetch_media(parsed: ParsedMedia) -> tuple[bytes, str] | None:
        return files.get(parsed.remote_url)

    detection = Detection(
        detected_from_post_id=1001,
        detected_from_url="https://x.com/a/status/1001",
        detected_post_at=None,
        thread_tweet_ids=[1001],
        coordinate=ParsedCoord(lat=48.5, lng=34.5),
        title="Detected strike",
        occurred_date=date(2026, 5, 1),
        source_url="https://x.com/a/status/1001",
        source_posted_at=None,
        source_media=[ParsedMedia(kind="image", remote_url="https://pbs.twimg.com/media/src.jpg")],
        proof_media=[ParsedMedia(kind="image", remote_url="https://pbs.twimg.com/media/prf.jpg")],
        proof_text="Evidence",
    )

    outcome = persist_detections(
        db,
        owner=author,
        resolution=Resolution(detections=[detection], refusals={}),
        origin="x_archive",
        fetch_media=fetch_media,
    )
    assert len(outcome.created) == 1
    geo = db.get(Event, outcome.created[0])
    assert geo is not None
    src_media = geo.sources[0].media
    assert src_media is not None
    assert src_media.mime == "image/jpeg"
    assert src_media.original_sha256 == hashlib.sha256(src_raw).hexdigest()
    assert src_media.sha256 != src_media.original_sha256
    [prf_media] = geo.media
    assert prf_media.mime == "image/jpeg"
    assert prf_media.original_sha256 == hashlib.sha256(prf_raw).hexdigest()

    updated_detection = Detection(
        detected_from_post_id=1001,
        detected_from_url="https://x.com/a/status/1001",
        detected_post_at=None,
        thread_tweet_ids=[1001],
        coordinate=ParsedCoord(lat=48.5, lng=34.5),
        title="Detected strike",
        occurred_date=date(2026, 5, 1),
        source_url="https://x.com/a/status/1002",
        source_posted_at=None,
        source_media=[ParsedMedia(kind="image", remote_url="https://pbs.twimg.com/media/src.jpg")],
        proof_media=[ParsedMedia(kind="image", remote_url="https://pbs.twimg.com/media/prf.jpg")],
        proof_text="Evidence",
    )
    reimport = persist_detections(
        db,
        owner=author,
        resolution=Resolution(detections=[updated_detection], refusals={}),
        origin="x_archive",
        fetch_media=fetch_media,
    )
    assert reimport.updated == [geo.id]
    db.expire_all()
    geo_after = db.get(Event, geo.id)
    assert geo_after is not None
    copied = geo_after.sources[0].media
    assert copied is not None
    assert copied.mime == "image/jpeg"
    assert copied.original_sha256 == hashlib.sha256(src_raw).hexdigest()


def test_proof_media_fallback_to_storage_key_when_mime_null(db, author):
    """Legacy proof rows with NULL mime still copy cleanly via ``POST /uploads/from-proof``."""
    raw = _exif_jpeg()
    key = "proof/u/legacy.jpg"
    store_bytes(raw, key)
    url = get_storage().public_url(key)
    geo = make_event(db, author=author, status=STATUS_DRAFT, source_url="https://example.com/s")
    db.add(
        Media(
            event_id=geo.id,
            storage_url=url,
            kind="image",
            sha256=content_sha256(raw),
            mime=None,
            original_filename="legacy.jpg",
        )
    )
    geo.proof = f'<p>Legacy</p><img src="{url}">'
    db.commit()

    response = client.post(
        "/api/v1/uploads/from-proof",
        headers=login_as(client, author),
        json={"event_id": str(geo.id), "url": url},
    )
    assert response.status_code == 201, response.text
    assert response.json()["mime"] == "image/jpeg"

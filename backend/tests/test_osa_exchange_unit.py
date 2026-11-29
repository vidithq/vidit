"""Pure-Python unit tests for OSA 0.4.0 Markdown conversion, export assembly, and ZIP packaging."""

from __future__ import annotations

import hashlib
import io
import json
import uuid
import zipfile
from datetime import UTC, date, datetime, time
from types import SimpleNamespace

import osa
import pytest
from geoalchemy2.shape import from_shape
from shapely.geometry import Point, Polygon

from app.config import settings
from app.services.osa.errors import (
    InvalidOsaArchiveError,
    InvalidOsaDocumentError,
    OsaArchiveTooLargeError,
)
from app.services.osa.export import OSA_DOCUMENT_SCHEMA, build_osa_document
from app.services.osa.markdown import html_to_osa_markdown, osa_markdown_to_html
from app.services.osa.package import (
    MAX_OSA_JSON_BYTES,
    build_osa_zip,
    is_zip_payload,
    read_osa_json_bytes,
    read_osa_zip_bytes,
)

_NOW = datetime(2026, 5, 1, 12, 0, 0, tzinfo=UTC)


def _fake_user(username: str = "analyst") -> SimpleNamespace:
    return SimpleNamespace(id=uuid.uuid4(), username=username, deleted_at=None)


def _fake_media(
    data: bytes = b"fake-jpeg-bytes",
    *,
    mime: str = "image/jpeg",
    kind: str = "image",
    filename: str = "shot.jpg",
    url: str = "https://cdn.example.com/uploads/shot.jpg",
    credit: str | None = "Analyst",
    license_val: str | None = "CC-BY-4.0",
    original_sha256: str | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        storage_url=url,
        kind=kind,
        sha256=hashlib.sha256(data).hexdigest(),
        original_sha256=original_sha256,
        mime=mime,
        credit=credit,
        license=license_val,
        original_filename=filename,
        created_at=_NOW,
    )


def _fake_source(
    *,
    osa_id: uuid.UUID | None = None,
    url: str | None = "https://example.com/post/1",
    media: SimpleNamespace | None = None,
    posted_at: datetime | None = _NOW,
    posted_at_precision: str = "instant",
    snapshot_url: str
    | None = "https://web.archive.org/web/20260501120000/https://example.com/post/1",
    archive_provider: str | None = "wayback",
    archived_at: datetime | None = _NOW,
    extensions: dict | None = None,
) -> SimpleNamespace:
    links = (
        [
            SimpleNamespace(
                url=url,
                posted_at=posted_at,
                posted_at_precision=posted_at_precision,
                snapshot_url=snapshot_url,
                archive_provider=archive_provider,
                archived_at=archived_at,
            )
        ]
        if url
        else []
    )
    return SimpleNamespace(
        id=uuid.uuid4(),
        osa_id=osa_id,
        title="Eyewitness clip",
        capture_device="smartphone",
        is_graphic=False,
        publisher_name="Local Channel",
        publisher_platform="telegram",
        publisher_url="https://t.me/localchannel",
        license="CC-BY-4.0",
        origin_tool="azimut",
        origin_url="https://azimut.example/sources/1",
        osa_extensions=extensions or {},
        links=links,
        tags=[SimpleNamespace(name="bridge")],
        media=media,
    )


def _fake_event(
    owner: SimpleNamespace,
    sources: list[tuple[SimpleNamespace, str | None]],
    *,
    coords: tuple[float, float] | None = (48.4647, 35.0462),
    proof_html: str = "<p>Matched <strong>tower</strong> and <s>old</s> road.</p>",
    proof_media: list[SimpleNamespace] | None = None,
    times: list[SimpleNamespace] | None = None,
    proof_points: list[SimpleNamespace] | None = None,
    occurred_date: date | None = None,
    occurred_time: time | None = None,
    osa_id: uuid.UUID | None = None,
    extensions: dict | None = None,
    withdrawn_at: datetime | None = None,
    withdrawn_reason: str | None = None,
    geolocators: list[SimpleNamespace] | None = None,
) -> SimpleNamespace:
    footprint = from_shape(
        Polygon([(35.04, 48.46), (35.05, 48.46), (35.05, 48.47), (35.04, 48.47), (35.04, 48.46)]),
        srid=4326,
    )
    return SimpleNamespace(
        id=uuid.uuid4(),
        osa_id=osa_id,
        title="Strike near water tower",
        coords=from_shape(Point(coords[1], coords[0]), srid=4326) if coords else None,
        location_confidence="certain",
        location_radius_m=25.0,
        location_footprint=footprint if coords else None,
        occurred_date=occurred_date,
        occurred_time=occurred_time,
        times=times or [],
        proof=proof_html,
        media=proof_media or [],
        proof_points=proof_points or [],
        topics=["Q110999040"],
        tags=[SimpleNamespace(name="infrastructure")],
        license="CC-BY-4.0",
        origin_tool="vidit",
        origin_url="https://vidit.example/events/1",
        withdrawn_at=withdrawn_at,
        withdrawn_reason=withdrawn_reason,
        osa_extensions=extensions or {},
        owner=owner,
        geolocators=geolocators or [],
        event_sources=[
            SimpleNamespace(source=src, role=role, position=idx)
            for idx, (src, role) in enumerate(sources)
        ],
        created_at=_NOW,
        updated_at=_NOW,
    )


# ── Markdown <-> HTML ────────────────────────────────────────────────────────


def test_html_to_osa_markdown_strips_images_and_raw_html():
    from markdown_it import MarkdownIt

    html = (
        "<h2>Method</h2><p><strong>Bold</strong> <em>italic</em> <s>strike</s> "
        '<code>x&lt;y</code></p><img src="https://cdn.example.com/a.jpg">'
        "<script>alert(1)</script><p>Literal &lt;script&gt;tag&lt;/script&gt; and 2 &lt; 3</p>"
    )
    md = html_to_osa_markdown(html)
    assert "## Method" in md
    assert "**Bold**" in md
    assert "*italic*" in md
    assert "~~strike~~" in md
    assert "`x<y`" in md
    assert "a.jpg" not in md
    assert "alert(1)" not in md
    assert r"\<script>" in md
    assert "2 < 3" in md
    # Even a CommonMark parser with raw HTML enabled must emit zero HTML tokens.
    tokens = MarkdownIt("commonmark", {"html": True}).enable("strikethrough").parse(md)
    all_types = {tok.type for tok in tokens} | {
        child.type for tok in tokens for child in (tok.children or ())
    }
    assert not (all_types & {"html_block", "html_inline"})


def test_osa_markdown_to_html_escapes_raw_html_and_normalises_headings():
    md = (
        "# Top Heading\n\n#### Deep Heading\n\n"
        "**Bold** ~~gone~~ [ok](https://example.com) [bad](javascript:alert(1))\n\n"
        "<script>alert(1)</script><img src=x onerror=alert(1)>"
    )
    html = osa_markdown_to_html(md, allow_images=False)
    assert "<h2>Top Heading</h2>" in html
    assert "<h3>Deep Heading</h3>" in html
    assert "<strong>Bold</strong>" in html
    assert "<s>gone</s>" in html
    assert 'href="https://example.com"' in html
    assert 'href="javascript:' not in html
    assert "<script>" not in html
    assert "<img" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html


# ── Export assembly ──────────────────────────────────────────────────────────


def test_build_osa_document_for_rich_event_validates_with_osa(monkeypatch):
    monkeypatch.setattr(settings, "frontend_url", "https://vidit.example")
    owner = _fake_user("alice")
    co_author = _fake_user("bob")
    src_osa_id = uuid.uuid4()
    ev_osa_id = uuid.uuid4()
    src_media = _fake_media(b"src-bytes", filename="video.mp4", mime="video/mp4", kind="video")
    proof_img = _fake_media(
        b"proof-bytes",
        filename="match.jpg",
        url="https://cdn.example.com/proof/match.jpg",
    )
    src = _fake_source(
        osa_id=src_osa_id,
        media=src_media,
        posted_at_precision="day",
        extensions={"azimut:note": "verified"},
    )
    time_row = SimpleNamespace(
        value="2026-05-01T10:00:00Z",
        role="observed",
        source_id=src.id,
        confidence="probable",
        position=0,
        osa_extensions={"azimut:clock": "shadow"},
    )
    point_row = SimpleNamespace(
        coords=from_shape(Point(35.047, 48.465), srid=4326),
        role="camera",
        label="Filming balcony",
        source_id=src.id,
        confidence="certain",
        position=0,
        osa_extensions={"azimut:bearing": 140},
    )
    event = _fake_event(
        owner,
        [(src, "direct")],
        osa_id=ev_osa_id,
        proof_html=f'<p>Matched <s>old</s> tower.</p><img src="{proof_img.storage_url}">',
        proof_media=[proof_img],
        times=[time_row],
        proof_points=[point_row],
        extensions={"vidit:custom": {"v": 1}},
        geolocators=[SimpleNamespace(user=co_author)],
    )

    doc, media_index = build_osa_document(events=[event], created_at=_NOW)
    osa.validate(doc)

    assert doc["$schema"] == OSA_DOCUMENT_SCHEMA
    assert doc["producer"]["tool"] == "vidit"
    assert len(doc["events"]) == 1
    assert len(doc["sources"]) == 1

    ev = doc["events"][0]
    assert ev["id"] == str(ev_osa_id)
    assert ev["vidit:custom"] == {"v": 1}
    assert ev["authors"] == [
        {"name": "alice", "url": "https://vidit.example/profile/alice"},
        {"name": "bob", "url": "https://vidit.example/profile/bob"},
    ]
    assert ev["time"] == [
        {
            "value": "2026-05-01T10:00:00Z",
            "role": "observed",
            "source": str(src_osa_id),
            "confidence": "probable",
            "azimut:clock": "shadow",
        }
    ]
    assert ev["proof"]["text"] == "Matched ~~old~~ tower."
    assert len(ev["proof"]["media"]) == 1
    assert ev["proof"]["points"][0]["source"] == str(src_osa_id)
    assert ev["proof"]["points"][0]["azimut:bearing"] == 140

    exported_src = doc["sources"][0]
    assert exported_src["id"] == str(src_osa_id)
    assert exported_src["links"][0]["posted_at"] == "2026-05-01"
    assert exported_src["azimut:note"] == "verified"
    assert set(media_index.keys()) == {src_media.sha256, proof_img.sha256}


def test_build_osa_document_synthesizes_time_and_omits_author_url_without_base(monkeypatch):
    monkeypatch.setattr(settings, "frontend_url", "")
    owner = _fake_user("alice")
    src = _fake_source()
    event = _fake_event(
        owner,
        [(src, "direct")],
        occurred_date=date(2026, 4, 20),
        occurred_time=time(8, 15, 0),
    )

    doc, _ = build_osa_document(events=[event], created_at=_NOW)
    osa.validate(doc)
    assert doc["events"][0]["time"] == [{"value": "2026-04-20T08:15:00Z", "role": "occurred"}]
    assert doc["events"][0]["authors"] == [{"name": "alice"}]


def test_build_osa_document_case_with_uncited_source_and_empty_case():
    owner = _fake_user("alice")
    uncited = _fake_source(url="https://example.com/collected")
    skipped_event = _fake_event(owner, [(uncited, "direct")], coords=None)

    case = SimpleNamespace(
        id=uuid.uuid4(),
        osa_id=uuid.uuid4(),
        title="Collected dossier",
        description="<p>Notes on <strong>leads</strong>.</p>",
        topics=["Q110999040"],
        tags=[SimpleNamespace(name="dossier")],
        license="CC-BY-4.0",
        origin_tool=None,
        origin_url=None,
        withdrawn_at=None,
        withdrawn_reason=None,
        osa_extensions={"vidit:board": "north"},
        owner=owner,
        case_sources=[
            SimpleNamespace(
                source=uncited,
                source_id=uncited.id,
                position=0,
                osa_extensions={"azimut:pin": True},
            )
        ],
        created_at=_NOW,
        updated_at=_NOW,
    )

    doc, _ = build_osa_document(cases=[(case, [skipped_event])], created_at=_NOW)
    osa.validate(doc)
    assert doc["events"] == []
    assert len(doc["sources"]) == 1
    assert doc["cases"][0]["sources"] == [{"id": str(uncited.id), "azimut:pin": True}]
    assert doc["cases"][0]["description"] == "Notes on **leads**."
    assert doc["cases"][0]["vidit:board"] == "north"

    # Completely empty case (no events, no sources) is also valid in OSA 0.4.0.
    empty_case = SimpleNamespace(**{**case.__dict__, "case_sources": [], "description": ""})
    empty_doc, _ = build_osa_document(cases=[(empty_case, [])], created_at=_NOW)
    osa.validate(empty_doc)
    assert empty_doc["events"] == []
    assert empty_doc["sources"] == []
    assert "events" not in empty_doc["cases"][0]
    assert "sources" not in empty_doc["cases"][0]


def test_build_osa_document_standalone_source_and_zip_round_trip():
    media_bytes = b"standalone-clip-bytes"
    src_media = _fake_media(media_bytes, filename="clip.jpg")
    src = _fake_source(
        osa_id=uuid.uuid4(),
        media=src_media,
        extensions={"azimut:source_tag": "raw"},
    )

    doc, media_index = build_osa_document(sources=[src], created_at=_NOW)
    osa.validate(doc)

    assert doc["$schema"] == "https://open-geolocation.org/osa/schemas/0.4.0/document.schema.json"
    assert doc["events"] == []
    assert "cases" not in doc
    assert len(doc["sources"]) == 1
    assert doc["sources"][0]["id"] == str(src.osa_id)
    assert doc["sources"][0]["azimut:source_tag"] == "raw"
    assert set(media_index.keys()) == {src_media.sha256}

    parsed_json = read_osa_json_bytes(json.dumps(doc).encode("utf-8"))
    assert parsed_json.document["events"] == []
    assert len(parsed_json.document["sources"]) == 1

    zip_bytes = build_osa_zip(doc, {src_media.sha256: (media_bytes, "image/jpeg")})
    pkg_doc = osa.read_package(io.BytesIO(zip_bytes))
    assert pkg_doc["events"] == []
    assert pkg_doc["sources"][0]["id"] == str(src.osa_id)
    parsed_zip = read_osa_zip_bytes(zip_bytes)
    assert parsed_zip.files == {src_media.sha256: media_bytes}

    # A source with neither links nor media fails validation as an empty document.
    bare_source = _fake_source(url=None, media=None)
    with pytest.raises(osa.ValidationError) as exc_info:
        build_osa_document(sources=[bare_source], created_at=_NOW)
    assert exc_info.value.validator == "osa_empty_document"


# ── Package handling & safety ────────────────────────────────────────────────


def test_zip_round_trip_and_mismatched_digest_skipped():
    owner = _fake_user("alice")
    good_bytes = b"valid-image-bytes"
    src_media = _fake_media(good_bytes, filename="good.jpg")
    src = _fake_source(media=src_media)
    event = _fake_event(owner, [(src, "direct")])
    doc, _ = build_osa_document(events=[event], created_at=_NOW)

    # Include valid media + one mismatched entry that build_osa_zip must omit.
    zip_bytes = build_osa_zip(
        doc,
        {
            src_media.sha256: (good_bytes, "image/jpeg"),
            "0" * 64: (b"wrong-bytes", "image/png"),
        },
    )
    assert is_zip_payload(zip_bytes, filename="bundle.osa.zip")
    osa.read_package(io.BytesIO(zip_bytes))
    parsed = read_osa_zip_bytes(zip_bytes)
    assert parsed.document["events"][0]["id"] == doc["events"][0]["id"]
    assert parsed.files == {src_media.sha256: good_bytes}


def test_invalid_osa_json_returns_structured_errors():
    with pytest.raises(InvalidOsaDocumentError) as exc_info:
        read_osa_json_bytes(b'{"events": []}')
    assert exc_info.value.code == "invalid_osa_document"
    assert exc_info.value.status_code == 422
    assert exc_info.value.errors
    assert "code" in exc_info.value.errors[0]
    assert "path" in exc_info.value.errors[0]


def test_oversized_osa_json_rejected():
    with pytest.raises(OsaArchiveTooLargeError):
        read_osa_json_bytes(b" " * (MAX_OSA_JSON_BYTES + 1))


def test_zip_safety_rejects_traversal_and_bad_digest():
    # Path traversal
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("../escape.txt", b"boom")
    with pytest.raises(InvalidOsaArchiveError):
        read_osa_zip_bytes(buf.getvalue())

    # Tampered file digest inside valid package structure
    owner = _fake_user("alice")
    expected_bytes = b"expected-bytes"
    src_media = _fake_media(expected_bytes)
    doc, _ = build_osa_document(
        events=[_fake_event(owner, [(_fake_source(media=src_media), "direct")])]
    )
    tampered = io.BytesIO()
    with zipfile.ZipFile(tampered, "w") as zf:
        zf.writestr(osa.PACKAGE_DOCUMENT, json.dumps(doc))
        zf.writestr(f"files/{src_media.sha256}.jpg", b"tampered-bytes")
    with pytest.raises(InvalidOsaDocumentError) as exc_info:
        read_osa_zip_bytes(tampered.getvalue())
    assert exc_info.value.errors[0]["code"] == "osa_package_digest"

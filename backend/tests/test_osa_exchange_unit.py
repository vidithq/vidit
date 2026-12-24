"""Pure-Python unit tests for OSA 0.5.0 Markdown conversion, passive JSONB round-trip, export
assembly, and ZIP packaging."""

from __future__ import annotations

import copy
import hashlib
import io
import json
import uuid
import zipfile
from datetime import UTC, date, datetime, time
from types import SimpleNamespace
from unittest.mock import MagicMock

import osa
import pytest
from geoalchemy2.shape import from_shape
from shapely.geometry import Point

from app.config import settings
from app.schemas.osa import extract_occurred_date_time, time_value_from_occurred
from app.services.osa.errors import (
    InvalidOsaArchiveError,
    InvalidOsaDocumentError,
    OsaArchiveTooLargeError,
    OsaExportTooLargeError,
)
from app.services.osa.export import OSA_DOCUMENT_SCHEMA, build_osa_document
from app.services.osa.extensions import (
    INTERNAL_OSA_KEY,
    build_osa_extensions,
    split_osa_extensions,
)
from app.services.osa.markdown import html_to_osa_markdown, osa_markdown_to_html
from app.services.osa.package import (
    MAX_OSA_JSON_BYTES,
    MediaStreamError,
    iter_osa_zip,
    read_osa_json_bytes,
    read_osa_zip_bytes,
)
from tests._osa import POLYGON, build_osa_zip, rich_event_passive, rich_source_passive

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
    original_sha256: str | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        storage_url=url,
        kind=kind,
        sha256=hashlib.sha256(data).hexdigest(),
        original_sha256=original_sha256,
        mime=mime,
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
    capture_position: tuple[float, float] | None = None,
    captured_at: datetime | None = None,
    is_graphic: bool = False,
    extensions: dict | None = None,
    passive: dict | None = None,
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
    default_passive = {
        "publisher": {
            "name": "Local Channel",
            "platform": "telegram",
            "url": "https://t.me/localchannel",
        },
        "license": "CC-BY-4.0",
        "origin": {"tool": "azimut", "url": "https://azimut.example/sources/1"},
    }
    merged_passive = default_passive if passive is None else passive
    return SimpleNamespace(
        id=uuid.uuid4(),
        osa_id=osa_id,
        head_id=None,
        version_no=1,
        title="Eyewitness clip",
        capture_device="smartphone",
        capture_position=(
            from_shape(Point(capture_position[1], capture_position[0]), srid=4326)
            if capture_position is not None
            else None
        ),
        captured_at=captured_at,
        is_graphic=is_graphic,
        hidden_at=None,
        osa_extensions=build_osa_extensions(extensions or {}, merged_passive),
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
    occurred_date: date | None = None,
    occurred_time: time | None = None,
    osa_id: uuid.UUID | None = None,
    extensions: dict | None = None,
    passive: dict | None = None,
    geolocators: list[SimpleNamespace] | None = None,
) -> SimpleNamespace:
    default_passive = {
        "location": {
            "confidence": "certain",
            "radius_m": 25.0,
            "footprint": POLYGON,
        },
        "topics": ["Q110999040"],
        "license": "CC-BY-4.0",
        "origin": {"tool": "vidit", "url": "https://vidit.example/events/1"},
    }
    merged_passive = default_passive if passive is None else passive
    return SimpleNamespace(
        id=uuid.uuid4(),
        osa_id=osa_id,
        title="Strike near water tower",
        coords=from_shape(Point(coords[1], coords[0]), srid=4326) if coords else None,
        occurred_date=occurred_date,
        occurred_time=occurred_time,
        proof=proof_html,
        media=proof_media or [],
        tags=[SimpleNamespace(name="infrastructure")],
        osa_extensions=build_osa_extensions(extensions or {}, merged_passive),
        owner=owner,
        geolocators=geolocators or [],
        event_sources=[
            SimpleNamespace(source=src, role=role, clips=None, position=idx)
            for idx, (src, role) in enumerate(sources)
        ],
        created_at=_NOW,
        updated_at=_NOW,
    )


def _contains_key(obj: object, target: str) -> bool:
    if isinstance(obj, dict):
        if target in obj:
            return True
        return any(_contains_key(v, target) for v in obj.values())
    if isinstance(obj, list):
        return any(_contains_key(item, target) for item in obj)
    return False


# Time projection helpers


def test_occurred_date_time_projection_round_trips():
    assert time_value_from_occurred(None, None) is None
    assert time_value_from_occurred(None, time(12, 0)) is None
    assert time_value_from_occurred(date(2026, 3, 14), None) == "2026-03-14"
    assert time_value_from_occurred(date(2026, 3, 14), time(14, 30, 0)) == "2026-03-14T14:30:00Z"

    assert extract_occurred_date_time("2026-03-14") == (date(2026, 3, 14), None)
    assert extract_occurred_date_time("2026-03-14~") == (date(2026, 3, 14), None)
    assert extract_occurred_date_time("../2026-03-14") == (date(2026, 3, 14), None)
    assert extract_occurred_date_time("2026-03-14T14:30:00Z") == (
        date(2026, 3, 14),
        time(14, 30, 0),
    )
    assert extract_occurred_date_time("2026-03-14T01:30:00+03:00") == (
        date(2026, 3, 13),
        time(22, 30, 0),
    )
    assert extract_occurred_date_time("2026-03") == (None, None)
    assert extract_occurred_date_time("2026") == (None, None)


# Extension splitting helpers


def test_split_and_build_osa_extensions_isolates_internal_key():
    stored = build_osa_extensions(
        {"azimut:note": "keep", "_osa": "ignored", "plain": "ignored"},
        {"license": "CC-BY-4.0", "topics": ["Q110999040"]},
    )
    assert stored == {
        "azimut:note": "keep",
        INTERNAL_OSA_KEY: {"license": "CC-BY-4.0", "topics": ["Q110999040"]},
    }
    passive, third_party = split_osa_extensions(stored)
    assert passive == {"license": "CC-BY-4.0", "topics": ["Q110999040"]}
    assert third_party == {"azimut:note": "keep"}
    assert INTERNAL_OSA_KEY not in third_party


# Markdown <-> HTML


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


def test_html_to_osa_markdown_enforces_sanitize_guards():
    deep = "<blockquote>" * 40 + "x" + "</blockquote>" * 40
    with pytest.raises(ValueError, match="max nesting depth"):
        html_to_osa_markdown(deep)
    assert html_to_osa_markdown('<p><a href="mailto:a@example.com">mail</a></p>') == "mail"


# Export assembly and passive JSONB reconciliation


def test_build_osa_document_for_rich_event_validates_with_osa_and_hides_internal_key(monkeypatch):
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
    passive = rich_event_passive(str(src_osa_id), proof_img.sha256)
    src = _fake_source(
        osa_id=src_osa_id,
        media=src_media,
        posted_at_precision="day",
        capture_position=(48.465, 35.047),
        extensions={"azimut:note": "verified"},
        passive=rich_source_passive(),
    )
    event = _fake_event(
        owner,
        [(src, "direct")],
        osa_id=ev_osa_id,
        proof_html=f'<p>Matched <s>old</s> tower.</p><img src="{proof_img.storage_url}">',
        proof_media=[proof_img],
        occurred_date=date(2026, 5, 1),
        occurred_time=time(10, 0),
        extensions={"vidit:custom": {"v": 1}},
        passive=passive,
        geolocators=[SimpleNamespace(user=co_author)],
    )

    doc, media_index = build_osa_document(events=[event], created_at=_NOW)
    osa.validate(doc)
    assert not _contains_key(doc, INTERNAL_OSA_KEY)

    assert doc["$schema"] == OSA_DOCUMENT_SCHEMA
    assert doc["producer"]["tool"] == "vidit"
    assert len(doc["events"]) == 1
    assert len(doc["sources"]) == 1

    ev = doc["events"][0]
    assert ev["id"] == str(ev_osa_id)
    assert ev["vidit:custom"] == {"v": 1}
    assert ev["location"]["example:method"] == "satellite_match"
    assert ev["authors"] == [
        {"name": "alice", "url": "https://vidit.example/profile/alice"},
        {"name": "bob", "url": "https://vidit.example/profile/bob"},
    ]
    assert ev["time"] == passive["time"]
    assert ev["proof"]["text"] == "Matched ~~old~~ tower."
    assert ev["proof"]["media"][0]["credit"] == "analyst_a"
    assert ev["proof"]["media"][0]["license"] == "CC-BY-4.0"
    assert ev["proof"]["points"][0]["source"] == str(src_osa_id)
    assert ev["proof"]["points"][0]["azimut:fov"] == 65

    exported_src = doc["sources"][0]
    assert exported_src["id"] == str(src_osa_id)
    assert exported_src["links"][0]["posted_at"] == "2026-05-01"
    assert exported_src["media"]["credit"] == "Reporter"
    assert exported_src["media"]["license"] == "CC-BY-4.0"
    assert exported_src["azimut:note"] == "verified"
    assert "graphic" not in exported_src
    assert set(media_index.keys()) == {src_media.sha256, proof_img.sha256}


def test_time_reconciliation_vidit_edits_win_and_dangling_observed_pruned(monkeypatch):
    monkeypatch.setattr(settings, "frontend_url", "")
    owner = _fake_user("alice")
    kept_src = _fake_source(osa_id=uuid.uuid4())
    removed_src_id = str(uuid.uuid4())

    # 1. Matching occurred_date preserves approximate suffix and confidence, while pruning dangling observed.
    ev = _fake_event(
        owner,
        [(kept_src, "direct")],
        occurred_date=date(2026, 3, 14),
        occurred_time=None,
        passive={
            "time": [
                {"value": "2026-03-14~", "role": "occurred", "confidence": "probable"},
                {
                    "value": "2026-03-14T08:30:00Z",
                    "role": "observed",
                    "source": removed_src_id,
                },
                {
                    "value": "2026-03-14T09:00:00Z",
                    "role": "observed",
                    "source": str(kept_src.osa_id),
                },
            ]
        },
    )
    doc, _ = build_osa_document(events=[ev], created_at=_NOW)
    osa.validate(doc)
    assert doc["events"][0]["time"] == [
        {"value": "2026-03-14~", "role": "occurred", "confidence": "probable"},
        {
            "value": "2026-03-14T09:00:00Z",
            "role": "observed",
            "source": str(kept_src.osa_id),
        },
    ]

    # 2. Editing occurred_date / occurred_time in Vidit wins over stale _osa.time.
    ev.occurred_date = date(2026, 3, 15)
    ev.occurred_time = time(11, 45, 0)
    edited_doc, _ = build_osa_document(events=[ev], created_at=_NOW)
    osa.validate(edited_doc)
    assert edited_doc["events"][0]["time"][0]["value"] == "2026-03-15T11:45:00Z"

    # 3. Clearing occurred_date drops stale full-date occurred entry, but month-only survives.
    ev.occurred_date = None
    ev.occurred_time = None
    cleared_doc, _ = build_osa_document(events=[ev], created_at=_NOW)
    osa.validate(cleared_doc)
    assert [t["role"] for t in cleared_doc["events"][0]["time"]] == ["observed"]

    month_ev = _fake_event(
        owner,
        [(kept_src, "direct")],
        occurred_date=None,
        occurred_time=None,
        passive={"time": [{"value": "2026-02", "role": "occurred"}]},
    )
    month_doc, _ = build_osa_document(events=[month_ev], created_at=_NOW)
    osa.validate(month_doc)
    assert month_doc["events"][0]["time"] == [{"value": "2026-02", "role": "occurred"}]


def test_capture_time_exports_as_observed_statement_and_wins_over_imported_instant():
    owner = _fake_user("alice")
    captured = datetime(2026, 3, 14, 9, 30, tzinfo=UTC)
    src_imported = _fake_source(osa_id=uuid.uuid4(), captured_at=captured)
    src_day = _fake_source(osa_id=uuid.uuid4(), captured_at=captured)
    src_native = _fake_source(osa_id=uuid.uuid4(), captured_at=captured, is_graphic=True)
    src_undated = _fake_source(osa_id=uuid.uuid4())
    imported = {"role": "observed", "source": str(src_imported.osa_id), "confidence": "probable"}
    day = {"value": "2026-03-14", "role": "observed", "source": str(src_day.osa_id)}

    ev = _fake_event(
        owner,
        [(src, "direct") for src in (src_imported, src_day, src_native, src_undated)],
        occurred_date=None,
        occurred_time=None,
        passive={"time": [{"value": "2026-03-14T08:00:00+02:00", **imported}, day]},
    )
    doc, _ = build_osa_document(events=[ev], created_at=_NOW)
    osa.validate(doc)

    assert doc["events"][0]["time"] == [
        {"value": "2026-03-14T09:30:00Z", **imported},
        day,
        {"value": "2026-03-14T09:30:00Z", "role": "observed", "source": str(src_day.osa_id)},
        {"value": "2026-03-14T09:30:00Z", "role": "observed", "source": str(src_native.osa_id)},
    ]
    graphic = {entry["id"]: entry.get("graphic") for entry in doc["sources"]}
    assert graphic[str(src_native.osa_id)] is True
    assert graphic[str(src_undated.osa_id)] is None


def test_imported_authors_export_before_the_accounts_they_do_not_name(monkeypatch):
    monkeypatch.setattr(settings, "frontend_url", "https://vidit.example")
    alice = {"name": "alice", "url": "https://vidit.example/profile/alice"}
    imported = [
        {"name": "Field Collective", "url": "https://collective.example", "example:role": "lead"},
        alice,
        {"name": "bob"},
    ]
    event = _fake_event(
        _fake_user("alice"),
        [(_fake_source(), "direct")],
        passive={"authors": [*imported, {"name": " "}]},
        geolocators=[SimpleNamespace(user=_fake_user(name)) for name in ("bob", "carol")],
    )

    doc, _ = build_osa_document(events=[event], created_at=_NOW)
    osa.validate(doc)
    assert doc["events"][0]["authors"] == [
        *imported,
        {"name": "carol", "url": "https://vidit.example/profile/carol"},
    ]


def test_proof_points_reconciliation_prunes_dangling_and_synthesizes_camera():
    owner = _fake_user("alice")
    src_with_passive = _fake_source(osa_id=uuid.uuid4(), capture_position=(48.511, 35.041))
    src_synth = _fake_source(osa_id=uuid.uuid4(), capture_position=(48.520, 35.050))
    removed_src_id = str(uuid.uuid4())

    ev = _fake_event(
        owner,
        [(src_with_passive, "direct"), (src_synth, "indirect")],
        passive={
            "proof_points": [
                {
                    "lat": 48.510,
                    "lng": 35.040,
                    "role": "camera",
                    "label": "Moved camera",
                    "source": str(src_with_passive.osa_id),
                    "confidence": "probable",
                },
                {
                    "lat": 48.500,
                    "lng": 35.030,
                    "role": "camera",
                    "source": removed_src_id,
                },
                {
                    "lat": 48.513,
                    "lng": 35.047,
                    "role": "landmark",
                    "label": "Water tower",
                    "source": removed_src_id,
                },
            ]
        },
    )

    doc, _ = build_osa_document(events=[ev], created_at=_NOW)
    osa.validate(doc)
    points = doc["events"][0]["proof"]["points"]
    assert points == [
        {
            "lat": 48.511,
            "lng": 35.041,
            "role": "camera",
            "label": "Moved camera",
            "source": str(src_with_passive.osa_id),
            "confidence": "probable",
        },
        {
            "lat": 48.513,
            "lng": 35.047,
            "role": "landmark",
            "label": "Water tower",
        },
        {
            "lat": 48.520,
            "lng": 35.050,
            "role": "camera",
            "source": str(src_synth.osa_id),
        },
    ]


def test_build_osa_document_synthesizes_time_and_omits_author_url_without_base(monkeypatch):
    monkeypatch.setattr(settings, "frontend_url", "")
    owner = _fake_user("alice")
    src = _fake_source()
    event = _fake_event(
        owner,
        [(src, "direct")],
        occurred_date=date(2026, 4, 20),
        occurred_time=time(8, 15, 0),
        passive={},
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
        osa_extensions=build_osa_extensions(
            {"vidit:board": "north"},
            {
                "topics": ["Q110999040"],
                "tags": ["dossier"],
                "license": "CC-BY-4.0",
                "origin": {"tool": "azimut", "url": "https://azimut.example/cases/1"},
            },
        ),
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
    assert not _contains_key(doc, INTERNAL_OSA_KEY)
    assert doc["events"] == []
    assert len(doc["sources"]) == 1
    assert doc["cases"][0]["sources"] == [{"id": str(uncited.id), "azimut:pin": True}]
    assert doc["cases"][0]["description"] == "Notes on **leads**."
    assert doc["cases"][0]["topics"] == ["Q110999040"]
    assert doc["cases"][0]["tags"] == ["dossier"]
    assert doc["cases"][0]["license"] == "CC-BY-4.0"
    assert doc["cases"][0]["origin"] == {
        "tool": "azimut",
        "url": "https://azimut.example/cases/1",
    }
    assert doc["cases"][0]["vidit:board"] == "north"

    # Completely empty case (no events, no sources) is also valid in OSA 0.5.0.
    empty_case = SimpleNamespace(**{**case.__dict__, "case_sources": [], "description": ""})
    empty_doc, _ = build_osa_document(cases=[(empty_case, [])], created_at=_NOW)
    osa.validate(empty_doc)
    assert empty_doc["events"] == []
    assert empty_doc["sources"] == []
    assert "events" not in empty_doc["cases"][0]
    assert "sources" not in empty_doc["cases"][0]


def test_build_osa_document_standalone_source():
    media_bytes = b"standalone-clip-bytes"
    src_media = _fake_media(media_bytes, filename="clip.jpg")
    src = _fake_source(
        osa_id=uuid.uuid4(),
        media=src_media,
        extensions={"azimut:source_tag": "raw"},
    )

    doc, media_index = build_osa_document(sources=[src], created_at=_NOW)
    osa.validate(doc)

    assert doc["$schema"] == "https://open-geolocation.org/osa/schemas/0.5.0/document.schema.json"
    assert doc["events"] == []
    assert "cases" not in doc
    assert len(doc["sources"]) == 1
    assert doc["sources"][0]["id"] == str(src.osa_id)
    assert doc["sources"][0]["azimut:source_tag"] == "raw"
    assert set(media_index.keys()) == {src_media.sha256}

    parsed_json = read_osa_json_bytes(json.dumps(doc).encode("utf-8"))
    assert parsed_json.document["events"] == []
    assert len(parsed_json.document["sources"]) == 1

    # A source with neither links nor media fails validation as an empty document.
    bare_source = _fake_source(url=None, media=None)
    with pytest.raises(osa.ValidationError) as exc_info:
        build_osa_document(sources=[bare_source], created_at=_NOW)
    assert exc_info.value.validator == "osa_empty_document"


# Package handling and safety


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


def test_zip_safety_rejects_forged_file_size_bombs_and_opens_once(monkeypatch):
    from app.services.osa import package as pkg_mod

    owner = _fake_user("alice")
    media_bytes = b"A" * 4096
    src_media = _fake_media(media_bytes)
    doc, _ = build_osa_document(
        events=[_fake_event(owner, [(_fake_source(media=src_media), "direct")])]
    )
    valid_zip = build_osa_zip(doc, {src_media.sha256: (media_bytes, "image/jpeg")})

    # Verify a valid package opens ZipFile strictly once.
    open_count = 0
    real_zipfile = zipfile.ZipFile

    class _CountingZipFile(real_zipfile):
        def __init__(self, *args, **kwargs):
            nonlocal open_count
            open_count += 1
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(pkg_mod.zipfile, "ZipFile", _CountingZipFile)
    parsed = read_osa_zip_bytes(valid_zip)
    assert open_count == 1
    assert parsed.files == {src_media.sha256: media_bytes}

    # Simulate central-directory headers understating file_size at 10 bytes so only streaming checks can catch bombs.
    class _LyingZipFile(real_zipfile):
        def infolist(self):
            forged = []
            for orig in super().infolist():
                clone = copy.copy(orig)
                clone.file_size = 10
                forged.append(clone)
            return forged

        def open(self, name, mode="r", pwd=None, *, force_zip64=False):
            target = self.getinfo(name.filename) if isinstance(name, zipfile.ZipInfo) else name
            return super().open(target, mode=mode, pwd=pwd, force_zip64=force_zip64)

    monkeypatch.setattr(pkg_mod.zipfile, "ZipFile", _LyingZipFile)

    # 1) Forged document.osa.json exceeding MAX_OSA_JSON_BYTES.
    monkeypatch.setattr(pkg_mod, "MAX_OSA_JSON_BYTES", 200)
    with pytest.raises(OsaArchiveTooLargeError):
        read_osa_zip_bytes(valid_zip)
    monkeypatch.undo()

    monkeypatch.setattr(pkg_mod.zipfile, "ZipFile", _LyingZipFile)
    # 2) Forged media entry exceeding MAX_OSA_ZIP_UNCOMPRESSED_BYTES.
    monkeypatch.setattr(pkg_mod, "MAX_OSA_ZIP_UNCOMPRESSED_BYTES", 1024)
    with pytest.raises(OsaArchiveTooLargeError):
        read_osa_zip_bytes(valid_zip)
    monkeypatch.undo()

    # 3) Forged compressed entry exceeding _MAX_ZIP_COMPRESSION_RATIO.
    bomb_buf = io.BytesIO()
    with real_zipfile(bomb_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(osa.PACKAGE_DOCUMENT, json.dumps(doc))
        zf.writestr(f"files/{src_media.sha256}.jpg", b"Z" * 100_000)

    monkeypatch.setattr(pkg_mod.zipfile, "ZipFile", _LyingZipFile)
    monkeypatch.setattr(pkg_mod, "_MIN_RATIO_CHECK_BYTES", 1024)
    monkeypatch.setattr(pkg_mod, "_MAX_ZIP_COMPRESSION_RATIO", 5)
    with pytest.raises(InvalidOsaArchiveError):
        read_osa_zip_bytes(bomb_buf.getvalue())


def _chunked(data: bytes, size: int):
    def _open():
        for i in range(0, len(data), size):
            yield data[i : i + size]

    return _open


def _one_media_doc(blob: bytes, filename: str = "shot.jpg"):
    media = _fake_media(blob, filename=filename)
    doc, _ = build_osa_document(
        events=[_fake_event(_fake_user("alice"), [(_fake_source(media=media), "direct")])],
        created_at=_NOW,
    )
    return doc, media


def test_iter_osa_zip_streams_media_and_skips_streams_that_fail_before_their_first_byte():
    owner = _fake_user("alice")
    src_bytes = b"source-video-payload" * 200
    proof_bytes = b"proof-image-payload" * 150
    src_media = _fake_media(src_bytes, mime="video/mp4", kind="video", filename="clip.mp4")
    proof_media = _fake_media(
        proof_bytes,
        mime="image/png",
        kind="image",
        filename="proof.png",
        url="https://cdn.example.com/proof/proof.png",
    )
    src = _fake_source(media=src_media)
    event = _fake_event(
        owner,
        [(src, "direct")],
        proof_html=f'<p>Check</p><img src="{proof_media.storage_url}">',
        proof_media=[proof_media],
    )
    doc, _ = build_osa_document(events=[event], created_at=_NOW)

    def _missing():
        raise MediaStreamError("no such key")
        yield b""

    raw = b"".join(
        iter_osa_zip(
            doc,
            {
                src_media.sha256: (_chunked(src_bytes, 64), "video/mp4"),
                proof_media.sha256: (_chunked(proof_bytes, 50), "image/png"),
                "0" * 64: (_missing, "image/jpeg"),
                "1" * 64: (lambda: iter([b"", b""]), "image/jpeg"),
            },
        )
    )

    osa.read_package(io.BytesIO(raw))
    parsed = read_osa_zip_bytes(raw)
    assert parsed.files == {src_media.sha256: src_bytes, proof_media.sha256: proof_bytes}
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        assert zf.testzip() is None
        infos = {info.filename: info for info in zf.infolist()}
        assert list(infos) == [
            osa.PACKAGE_DOCUMENT,
            *sorted([f"files/{src_media.sha256}.mp4", f"files/{proof_media.sha256}.png"]),
        ]
        assert infos[osa.PACKAGE_DOCUMENT].compress_type == zipfile.ZIP_DEFLATED
        assert infos[f"files/{src_media.sha256}.mp4"].compress_type == zipfile.ZIP_STORED
        assert infos[f"files/{proof_media.sha256}.png"].compress_type == zipfile.ZIP_STORED


def test_iter_osa_zip_yields_each_part_before_opening_the_next_media_stream():
    blobs = [bytes([i]) * 300 for i in range(3)]
    opened: list[str] = []

    def _tracked(digest: str, data: bytes):
        def _open():
            opened.append(digest)
            yield from _chunked(data, 100)()

        return _open

    streams = {
        hashlib.sha256(blob).hexdigest(): (
            _tracked(hashlib.sha256(blob).hexdigest(), blob),
            "image/jpeg",
        )
        for blob in blobs
    }
    order = sorted(streams)
    doc, _ = _one_media_doc(blobs[0])
    chunks = iter_osa_zip(doc, streams)

    first = next(chunks)
    assert first.startswith(b"PK\x03\x04")
    assert opened == []
    second = next(chunks)
    assert opened == order[:1]
    rest = list(chunks)
    assert opened == order
    with zipfile.ZipFile(io.BytesIO(first + second + b"".join(rest))) as zf:
        assert zf.testzip() is None
        assert len(zf.namelist()) == 4


def test_iter_osa_zip_raises_once_an_entry_has_started():
    blob = b"A" * 1024
    doc, media = _one_media_doc(blob)

    def _fails_mid_entry():
        yield blob[:512]
        raise MediaStreamError("storage read failed")

    with pytest.raises(MediaStreamError, match="storage read failed"):
        list(iter_osa_zip(doc, {media.sha256: (_fails_mid_entry, "image/jpeg")}))

    with pytest.raises(MediaStreamError, match="do not match its digest"):
        list(iter_osa_zip(doc, {media.sha256: (_chunked(b"B" * 1024, 256), "image/jpeg")}))


def test_iter_osa_zip_closes_the_media_stream_on_size_limit_and_on_early_close():
    blob = b"B" * 1024
    doc, media = _one_media_doc(blob, filename="oversized.jpg")

    class _TrackedIterator:
        def __init__(self) -> None:
            self._chunks = iter([blob[:512], blob[512:]])
            self.closed = False

        def __iter__(self):
            return self

        def __next__(self) -> bytes:
            return next(self._chunks)

        def close(self) -> None:
            self.closed = True

    over_limit = _TrackedIterator()
    with pytest.raises(OsaExportTooLargeError):
        list(
            iter_osa_zip(
                doc, {media.sha256: (lambda: over_limit, "image/jpeg")}, max_media_bytes=512
            )
        )
    assert over_limit.closed is True

    # A client disconnect closes the response generator mid-entry.
    abandoned = _TrackedIterator()
    chunks = iter_osa_zip(doc, {media.sha256: (lambda: abandoned, "image/jpeg")})
    next(chunks)
    next(chunks)
    chunks.close()
    assert abandoned.closed is True


def test_build_media_streams_skips_missing_blobs_and_enforces_the_cap_before_streaming(
    monkeypatch,
):
    from app.services.osa import export as export_mod
    from app.services.storage import get_storage
    from tests._fixtures import stored_path

    storage = get_storage()
    present = b"present-bytes"
    present_key = "uploads/present.jpg"
    stored_path(present_key).parent.mkdir(parents=True, exist_ok=True)
    stored_path(present_key).write_bytes(present)
    present_media = _fake_media(present, url=storage.public_url(present_key))
    missing_media = _fake_media(b"missing", url=storage.public_url("uploads/missing.jpg"))
    foreign_media = _fake_media(b"foreign", url="https://elsewhere.example/a.jpg")
    index = {m.sha256: (m, "image/jpeg") for m in (present_media, missing_media, foreign_media)}

    streams = export_mod._build_media_streams(index)
    assert list(streams) == [present_media.sha256]
    open_chunks, _ = streams[present_media.sha256]
    assert b"".join(open_chunks()) == present

    monkeypatch.setattr(export_mod, "MAX_OSA_EXPORT_MEDIA_BYTES", len(present) - 1)
    with pytest.raises(OsaExportTooLargeError):
        export_mod._build_media_streams(index)


class _SizingStorage:
    """Storage whose ``head_size`` answers from ``sizes`` after ``wait`` returns."""

    def __init__(self, sizes, wait=lambda key: None) -> None:
        self.sizes = sizes
        self.wait = wait
        self.calls: list[str] = []

    def key_from_url(self, url: str) -> str:
        return url.rsplit("/", 1)[-1]

    def head_size(self, key: str):
        self.calls.append(key)
        self.wait(key)
        result = self.sizes[key]
        if isinstance(result, BaseException):
            raise result
        return result


def _sized_index(keys):
    index = {}
    for key in keys:
        media = _fake_media(key.encode(), url=f"https://cdn.example.com/{key}")
        index[media.sha256] = (media, "image/jpeg")
    return index


def test_build_media_streams_sizes_blobs_concurrently_with_the_same_result(monkeypatch, caplog):
    import threading

    from app.services.osa import export as export_mod

    keys = ["a", "b", "gone", "broken"]
    # Every check waits for the other three: a sequential loop breaks the barrier.
    barrier = threading.Barrier(len(keys), timeout=5)
    storage = _SizingStorage(
        {"a": 3, "b": 4, "gone": None, "broken": OSError("unreadable")},
        wait=lambda key: barrier.wait(),
    )
    monkeypatch.setattr(export_mod, "get_storage", lambda: storage)
    index = _sized_index(keys)

    with caplog.at_level("WARNING", logger=export_mod.logger.name):
        streams = export_mod._build_media_streams(index)

    assert list(streams) == [sha for sha, (m, _) in index.items() if m.storage_url[-1] in "ab"]
    assert [r.getMessage() for r in caplog.records] == [
        "Skipping missing stored media gone during OSA zip export",
        "Skipping unreadable stored media broken during OSA zip export: unreadable",
    ]

    monkeypatch.setattr(export_mod, "MAX_OSA_EXPORT_MEDIA_BYTES", 6)
    barrier.reset()
    with pytest.raises(OsaExportTooLargeError):
        export_mod._build_media_streams(index)


def test_build_media_streams_stops_the_size_checks_when_one_fails(monkeypatch):
    import threading

    from app.services.osa import export as export_mod

    release = threading.Event()
    keys = [f"k{i}" for i in range(40)]
    sizes: dict[str, object] = dict.fromkeys(keys, 1)
    sizes["k0"] = RuntimeError("storage outage")
    storage = _SizingStorage(sizes, wait=lambda key: key != "k0" and release.wait(5))
    monkeypatch.setattr(export_mod, "get_storage", lambda: storage)
    threading.Timer(0.2, release.set).start()
    baseline = threading.active_count()

    with pytest.raises(RuntimeError, match="storage outage"):
        export_mod._build_media_streams(_sized_index(keys))

    assert len(storage.calls) < len(keys)
    assert threading.active_count() <= baseline


def test_export_response_streams_chunks_and_closes_them_when_the_client_goes_away():
    import anyio
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from starlette.requests import ClientDisconnect

    from app.routers.osa import _export_response
    from app.services.osa.export import ExportPayload

    def _payload(state: dict[str, bool]) -> ExportPayload:
        def _chunks():
            try:
                yield b"PK\x03\x04part-1"
                state["second_pulled"] = True
                yield b"part-2"
            finally:
                state["closed"] = True

        return ExportPayload(
            media_type="application/zip", filename="event-123.osa.zip", chunks=_chunks()
        )

    mini = FastAPI()
    delivered: dict[str, bool] = {}

    @mini.get("/download")
    def _download():
        return _export_response(_payload(delivered), MagicMock())

    with TestClient(mini) as mini_client:
        resp = mini_client.get("/download")
    assert resp.status_code == 200
    assert resp.content == b"PK\x03\x04part-1part-2"
    assert resp.headers["content-type"] == "application/zip"
    assert resp.headers["content-disposition"] == 'attachment; filename="event-123.osa.zip"'
    assert "content-length" not in resp.headers
    assert delivered["closed"] is True

    aborted: dict[str, bool] = {}
    response = _export_response(_payload(aborted), MagicMock())

    async def _run_aborted_send():
        async def _receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def _send(message):
            if message["type"] == "http.response.body":
                raise ConnectionResetError("client disconnected")

        scope = {
            "type": "http",
            "asgi": {"spec_version": "2.4"},
            "method": "GET",
            "path": "/download",
            "headers": [],
        }
        with pytest.raises(ClientDisconnect):
            await response(scope, _receive, _send)

    anyio.run(_run_aborted_send)
    assert aborted["closed"] is True
    assert "second_pulled" not in aborted


def test_selective_gzip_middleware_skips_media_types_and_compresses_json():
    from fastapi import FastAPI, Response
    from fastapi.testclient import TestClient

    from app.middleware.gzip import SelectiveGZipMiddleware

    mini = FastAPI()
    mini.add_middleware(SelectiveGZipMiddleware, minimum_size=1000)

    @mini.get("/image")
    def _image():
        return Response(content=b"I" * 4096, media_type="image/jpeg")

    @mini.get("/video")
    def _video():
        return Response(content=b"V" * 4096, media_type="video/mp4")

    @mini.get("/json")
    def _json():
        return {"text": "compressible json payload " * 100}

    with TestClient(mini) as mini_client:
        img_resp = mini_client.get("/image", headers={"Accept-Encoding": "gzip"})
        assert img_resp.status_code == 200
        assert "content-encoding" not in img_resp.headers
        assert int(img_resp.headers["content-length"]) == 4096

        vid_resp = mini_client.get("/video", headers={"Accept-Encoding": "gzip"})
        assert vid_resp.status_code == 200
        assert "content-encoding" not in vid_resp.headers
        assert int(vid_resp.headers["content-length"]) == 4096

        json_resp = mini_client.get("/json", headers={"Accept-Encoding": "gzip"})
        assert json_resp.status_code == 200
        assert json_resp.headers.get("content-encoding") == "gzip"
        assert json_resp.json()["text"].startswith("compressible json payload")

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

import osa
import pytest
from geoalchemy2.shape import from_shape
from shapely.geometry import Point

from app.config import settings
from app.models.event import Event
from app.schemas.osa import extract_occurred_date_time, time_value_from_occurred
from app.services.osa.errors import (
    InvalidOsaArchiveError,
    InvalidOsaDocumentError,
    OsaArchiveTooLargeError,
)
from app.services.osa.export import OSA_DOCUMENT_SCHEMA, build_osa_document
from app.services.osa.extensions import (
    INTERNAL_OSA_KEY,
    build_osa_extensions,
    extract_extensions,
    split_osa_extensions,
)
from app.services.osa.importing import (
    _build_case_passive,
    _build_event_passive,
    _build_source_passive,
    _passive_media_fields,
)
from app.services.osa.markdown import html_to_osa_markdown, osa_markdown_to_html
from app.services.osa.package import (
    MAX_OSA_JSON_BYTES,
    MediaStreamError,
    build_osa_zip,
    is_zip_payload,
    read_osa_json_bytes,
    read_osa_zip_bytes,
    write_osa_zip_to_temp_file,
)

_NOW = datetime(2026, 5, 1, 12, 0, 0, tzinfo=UTC)

_POLYGON = {
    "type": "Polygon",
    "coordinates": [
        [[35.04, 48.46], [35.05, 48.46], [35.05, 48.47], [35.04, 48.47], [35.04, 48.46]]
    ],
}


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
        title="Eyewitness clip",
        capture_device="smartphone",
        capture_position=(
            from_shape(Point(capture_position[1], capture_position[0]), srid=4326)
            if capture_position is not None
            else None
        ),
        is_graphic=False,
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
            "footprint": _POLYGON,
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
            SimpleNamespace(source=src, role=role, position=idx)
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


# Time grammar and projection helpers


@pytest.mark.parametrize(
    "value",
    [
        "2026",
        "2026-03",
        "2026-03-14",
        "2026~",
        "2026-03?",
        "2026-03-14%",
        "2026-03-14T08:30:00Z",
        "2026-03-14T08:30:00.250Z",
        "2026-03-14T10:30:00+02:00",
        "2026-03-14/2026-03-16",
        "2026-03-14/..",
        "../2026-03-14",
    ],
)
def test_osa_time_grammar_accepts_valid_values(value: str):
    assert osa.is_time_value(value) is True


@pytest.mark.parametrize(
    "value",
    [
        "",
        "not-a-date",
        "2026-13-01",
        "2026-03-14T08:30:00",
        "2026-03-14T08:30:00Z~",
        "../..",
    ],
)
def test_osa_time_grammar_rejects_invalid_values(value: str):
    assert osa.is_time_value(value) is False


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


def test_event_model_keeps_osa_id_indexes_and_drops_passive_constraints():
    event_checks = {c.name for c in Event.__table__.constraints if getattr(c, "name", None)}
    event_indexes = {idx.name for idx in Event.__table__.indexes}

    assert {"uq_events_owner_osa_id", "ix_events_osa_id"} <= event_indexes
    assert "ix_events_location_footprint" not in event_indexes
    for dropped in (
        "ck_events_location_confidence_valid",
        "ck_events_location_radius_positive",
        "ck_events_location_footprint_type",
        "ck_events_origin_tool",
        "ck_events_withdrawn_pair",
    ):
        assert dropped not in event_checks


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
    src = _fake_source(
        osa_id=src_osa_id,
        media=src_media,
        posted_at_precision="day",
        capture_position=(48.465, 35.047),
        extensions={"azimut:note": "verified"},
        passive={
            "publisher": {
                "name": "Local Channel",
                "platform": "telegram",
                "url": "https://t.me/localchannel",
            },
            "license": "CC-BY-4.0",
            "origin": {"tool": "azimut", "url": "https://azimut.example/sources/1"},
            "media": {"credit": "@localchannel", "license": "CC-BY-4.0"},
        },
    )
    event = _fake_event(
        owner,
        [(src, "direct")],
        osa_id=ev_osa_id,
        proof_html=f'<p>Matched <s>old</s> tower.</p><img src="{proof_img.storage_url}">',
        proof_media=[proof_img],
        extensions={"vidit:custom": {"v": 1}},
        passive={
            "location": {
                "confidence": "certain",
                "radius_m": 25.0,
                "footprint": _POLYGON,
                "example:method": "satellite_match",
            },
            "time": [
                {
                    "value": "2026-05-01T10:00:00Z",
                    "role": "observed",
                    "source": str(src_osa_id),
                    "confidence": "probable",
                    "azimut:clock": "shadow",
                }
            ],
            "proof_points": [
                {
                    "lat": 48.465,
                    "lng": 35.047,
                    "role": "camera",
                    "label": "Filming balcony",
                    "source": str(src_osa_id),
                    "confidence": "certain",
                    "azimut:bearing": 140,
                }
            ],
            "proof_media": {
                proof_img.sha256: {"credit": "alice", "license": "CC-BY-4.0"},
            },
            "topics": ["Q110999040"],
            "license": "CC-BY-4.0",
            "origin": {"tool": "vidit", "url": "https://vidit.example/events/1"},
        },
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
    assert ev["proof"]["media"][0]["credit"] == "alice"
    assert ev["proof"]["media"][0]["license"] == "CC-BY-4.0"
    assert ev["proof"]["points"][0]["source"] == str(src_osa_id)
    assert ev["proof"]["points"][0]["azimut:bearing"] == 140

    exported_src = doc["sources"][0]
    assert exported_src["id"] == str(src_osa_id)
    assert exported_src["links"][0]["posted_at"] == "2026-05-01"
    assert exported_src["media"]["credit"] == "@localchannel"
    assert exported_src["media"]["license"] == "CC-BY-4.0"
    assert exported_src["azimut:note"] == "verified"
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


def test_osa_0_5_0_rejects_withdrawn_on_events_and_cases():
    src_id = str(uuid.uuid4())
    ev_id = str(uuid.uuid4())
    withdrawn_event_doc = {
        "$schema": OSA_DOCUMENT_SCHEMA,
        "producer": {"tool": "example", "version": "1.0.0"},
        "created_at": "2026-05-01T12:00:00Z",
        "events": [
            {
                "id": ev_id,
                "title": "Withdrawn event",
                "location": {"lat": 48.5, "lng": 35.1},
                "sources": [{"id": src_id}],
                "authors": [{"name": "analyst"}],
                "updated_at": "2026-05-01T12:00:00Z",
                "withdrawn": {"at": "2026-05-02T00:00:00Z", "reason": "Retracted"},
            }
        ],
        "sources": [{"id": src_id, "links": [{"url": "https://example.com/post/1"}]}],
    }
    with pytest.raises(InvalidOsaDocumentError):
        read_osa_json_bytes(json.dumps(withdrawn_event_doc).encode("utf-8"))

    withdrawn_case_doc = {
        "$schema": OSA_DOCUMENT_SCHEMA,
        "producer": {"tool": "example", "version": "1.0.0"},
        "created_at": "2026-05-01T12:00:00Z",
        "cases": [
            {
                "id": str(uuid.uuid4()),
                "title": "Withdrawn case",
                "updated_at": "2026-05-01T12:00:00Z",
                "withdrawn": {"at": "2026-05-02T00:00:00Z", "reason": "Retracted"},
            }
        ],
        "events": [],
        "sources": [],
    }
    with pytest.raises(InvalidOsaDocumentError):
        read_osa_json_bytes(json.dumps(withdrawn_case_doc).encode("utf-8"))


def test_full_osa_0_5_0_all_fields_passive_round_trip():
    """Simulate importing an all-fields OSA 0.5.0 document into ORM objects and exporting back."""
    src_a_id = str(uuid.uuid4())
    src_b_id = str(uuid.uuid4())
    ev_id = str(uuid.uuid4())
    case_id = str(uuid.uuid4())
    src_media_bytes = b"source-video-bytes"
    proof_media_bytes = b"proof-image-bytes"
    src_sha = hashlib.sha256(src_media_bytes).hexdigest()
    orig_src_sha = hashlib.sha256(b"orig-source-bytes").hexdigest()
    proof_sha = hashlib.sha256(proof_media_bytes).hexdigest()

    incoming = {
        "$schema": OSA_DOCUMENT_SCHEMA,
        "producer": {"tool": "azimut", "version": "2.1.0"},
        "created_at": "2026-11-08T12:00:00Z",
        "cases": [
            {
                "id": case_id,
                "title": "Northern river depot strike",
                "description": "Investigation into depot strikes.",
                "events": [{"id": ev_id, "azimut:folder": "verified"}],
                "sources": [{"id": src_b_id, "azimut:folder": "leads"}],
                "created_at": "2026-03-14T10:00:00Z",
                "updated_at": "2026-11-08T11:55:00Z",
                "topics": ["Q110999040"],
                "tags": ["logistics", "march-2026"],
                "license": "CC-BY-4.0",
                "origin": {"tool": "azimut", "url": "https://platform.example/cases/42"},
                "azimut:folders": ["verified", "leads"],
            }
        ],
        "events": [
            {
                "id": ev_id,
                "title": "Strike on a depot north of the river",
                "location": {
                    "lat": 48.5123,
                    "lng": 35.0456,
                    "confidence": "certain",
                    "radius_m": 50,
                    "footprint": _POLYGON,
                    "example:method": "satellite_match",
                },
                "time": [
                    {"value": "2026-03-14~", "role": "occurred", "confidence": "probable"},
                    {
                        "value": "2026-03-14T08:30:00Z",
                        "role": "observed",
                        "source": src_a_id,
                        "confidence": "possible",
                    },
                    {"value": "2026-03-10/2026-03-12", "role": "valid", "confidence": "certain"},
                ],
                "sources": [{"id": src_a_id, "role": "direct"}],
                "authors": [{"name": "analyst_a"}],
                "updated_at": "2026-11-07T08:58:00Z",
                "proof": {
                    "text": "The water tower and the rail spur match the satellite view.",
                    "media": [
                        {
                            "sha256": proof_sha,
                            "mime": "image/png",
                            "filename": "match.png",
                            "credit": "analyst_a",
                            "license": "CC-BY-4.0",
                        }
                    ],
                    "points": [
                        {
                            "lat": 48.5101,
                            "lng": 35.0402,
                            "role": "camera",
                            "label": "Filming position",
                            "source": src_a_id,
                            "confidence": "probable",
                        },
                        {
                            "lat": 48.513,
                            "lng": 35.047,
                            "role": "landmark",
                            "label": "Water tower",
                            "confidence": "certain",
                        },
                        {
                            "lat": 48.5188,
                            "lng": 35.0391,
                            "role": "candidate",
                            "label": "Second depot ruled out",
                            "confidence": "refuted",
                        },
                    ],
                },
                "topics": ["Q110999040"],
                "tags": ["strike", "depot"],
                "license": "CC0-1.0",
                "origin": {"tool": "example", "url": "https://platform.example/events/1842"},
                "example:review": {"state": "checked"},
            }
        ],
        "sources": [
            {
                "id": src_a_id,
                "links": [
                    {
                        "url": "https://t.me/channel/1234",
                        "posted_at": "2026-03-14T09:12:00Z",
                        "archive": {
                            "url": "https://web.archive.org/web/20260314101500/https://t.me/channel/1234",
                            "provider": "wayback",
                            "archived_at": "2026-03-14T10:15:00Z",
                        },
                    }
                ],
                "media": {
                    "sha256": src_sha,
                    "original_sha256": orig_src_sha,
                    "mime": "video/mp4",
                    "filename": "1234.mp4",
                    "credit": "@channel",
                    "license": "http://rightsstatements.org/vocab/UND/1.0/",
                },
                "graphic": False,
                "capture_device": "smartphone",
                "publisher": {
                    "name": "@channel",
                    "platform": "telegram",
                    "url": "https://t.me/channel",
                },
                "title": "Video of the strike",
                "tags": ["video"],
                "license": "CC-BY-NC-4.0",
                "origin": {"tool": "example", "url": "https://platform.example/sources/3309"},
                "example:views": 18400,
            },
            {
                "id": src_b_id,
                "links": [{"url": "https://t.me/channel/1240", "posted_at": "2026-03-14"}],
                "publisher": {"name": "@channel", "platform": "telegram"},
                "title": "Uncited collected lead",
            },
        ],
    }
    osa.validate(incoming)

    owner = _fake_user("analyst_a")
    src_a_doc, src_b_doc = incoming["sources"]
    ev_doc = incoming["events"][0]
    case_doc = incoming["cases"][0]

    src_a = SimpleNamespace(
        id=uuid.uuid4(),
        osa_id=uuid.UUID(src_a_id),
        title=src_a_doc["title"],
        capture_device=src_a_doc["capture_device"],
        capture_position=from_shape(Point(35.0402, 48.5101), srid=4326),
        is_graphic=False,
        osa_extensions=build_osa_extensions(
            extract_extensions(src_a_doc), _build_source_passive(src_a_doc)
        ),
        links=[
            SimpleNamespace(
                url="https://t.me/channel/1234",
                posted_at=datetime(2026, 3, 14, 9, 12, 0, tzinfo=UTC),
                posted_at_precision="instant",
                snapshot_url="https://web.archive.org/web/20260314101500/https://t.me/channel/1234",
                archive_provider="wayback",
                archived_at=datetime(2026, 3, 14, 10, 15, 0, tzinfo=UTC),
            )
        ],
        tags=[SimpleNamespace(name="video")],
        media=_fake_media(
            src_media_bytes,
            mime="video/mp4",
            kind="video",
            filename="1234.mp4",
            original_sha256=orig_src_sha,
        ),
    )
    src_b = SimpleNamespace(
        id=uuid.uuid4(),
        osa_id=uuid.UUID(src_b_id),
        title=src_b_doc["title"],
        capture_device=None,
        capture_position=None,
        is_graphic=False,
        osa_extensions=build_osa_extensions(
            extract_extensions(src_b_doc), _build_source_passive(src_b_doc)
        ),
        links=[
            SimpleNamespace(
                url="https://t.me/channel/1240",
                posted_at=datetime(2026, 3, 14, 0, 0, 0, tzinfo=UTC),
                posted_at_precision="day",
                snapshot_url=None,
                archive_provider=None,
                archived_at=None,
            )
        ],
        tags=[],
        media=None,
    )

    proof_media_row = _fake_media(
        proof_media_bytes,
        mime="image/png",
        kind="image",
        filename="match.png",
        url="https://cdn.example.com/proof/match.png",
    )
    proof_media_passive = {proof_sha: _passive_media_fields(ev_doc["proof"]["media"][0])}
    occ_date, occ_time = extract_occurred_date_time(ev_doc["time"][0]["value"])
    event = SimpleNamespace(
        id=uuid.uuid4(),
        osa_id=uuid.UUID(ev_id),
        title=ev_doc["title"],
        coords=from_shape(Point(35.0456, 48.5123), srid=4326),
        occurred_date=occ_date,
        occurred_time=occ_time,
        proof=(
            f"{osa_markdown_to_html(ev_doc['proof']['text'], allow_images=False)}"
            f'<img src="{proof_media_row.storage_url}">'
        ),
        media=[proof_media_row],
        tags=[SimpleNamespace(name="strike"), SimpleNamespace(name="depot")],
        osa_extensions=build_osa_extensions(
            extract_extensions(ev_doc),
            _build_event_passive(ev_doc, proof_media_passive=proof_media_passive),
        ),
        owner=owner,
        geolocators=[],
        event_sources=[SimpleNamespace(source=src_a, role="direct", position=0)],
        created_at=_NOW,
        updated_at=datetime(2026, 11, 7, 8, 58, 0, tzinfo=UTC),
    )

    case = SimpleNamespace(
        id=uuid.uuid4(),
        osa_id=uuid.UUID(case_id),
        title=case_doc["title"],
        description=osa_markdown_to_html(case_doc["description"], allow_images=False),
        osa_extensions=build_osa_extensions(
            extract_extensions(case_doc), _build_case_passive(case_doc)
        ),
        owner=owner,
        case_sources=[
            SimpleNamespace(
                source=src_b,
                source_id=src_b.id,
                position=0,
                osa_extensions=extract_extensions(case_doc["sources"][0]),
            )
        ],
        created_at=datetime(2026, 3, 14, 10, 0, 0, tzinfo=UTC),
        updated_at=datetime(2026, 11, 8, 11, 55, 0, tzinfo=UTC),
    )

    exported, _ = build_osa_document(cases=[(case, [event])], created_at=_NOW)
    osa.validate(exported)
    assert not _contains_key(exported, INTERNAL_OSA_KEY)

    out_case = exported["cases"][0]
    assert out_case["id"] == case_id
    assert out_case["events"] == [{"id": ev_id, "azimut:folder": "verified"}]
    assert out_case["sources"] == [{"id": src_b_id, "azimut:folder": "leads"}]
    assert out_case["topics"] == ["Q110999040"]
    assert out_case["tags"] == ["logistics", "march-2026"]
    assert out_case["license"] == "CC-BY-4.0"
    assert out_case["origin"] == case_doc["origin"]
    assert out_case["azimut:folders"] == ["verified", "leads"]

    out_ev = exported["events"][0]
    assert out_ev["location"] == ev_doc["location"]
    assert out_ev["time"] == ev_doc["time"]
    assert out_ev["proof"]["points"] == ev_doc["proof"]["points"]
    assert out_ev["proof"]["media"][0]["credit"] == "analyst_a"
    assert out_ev["proof"]["media"][0]["license"] == "CC-BY-4.0"
    assert out_ev["topics"] == ["Q110999040"]
    assert out_ev["tags"] == ["strike", "depot"]
    assert out_ev["license"] == "CC0-1.0"
    assert out_ev["origin"] == ev_doc["origin"]
    assert out_ev["example:review"] == {"state": "checked"}

    out_sources = {s["id"]: s for s in exported["sources"]}
    assert out_sources[src_a_id]["publisher"] == src_a_doc["publisher"]
    assert out_sources[src_a_id]["license"] == "CC-BY-NC-4.0"
    assert out_sources[src_a_id]["origin"] == src_a_doc["origin"]
    assert out_sources[src_a_id]["media"]["credit"] == "@channel"
    assert out_sources[src_a_id]["media"]["license"] == "http://rightsstatements.org/vocab/UND/1.0/"
    assert out_sources[src_a_id]["media"]["original_sha256"] == orig_src_sha
    assert out_sources[src_a_id]["example:views"] == 18400
    assert out_sources[src_b_id]["publisher"] == {"name": "@channel", "platform": "telegram"}
    assert out_sources[src_b_id]["links"][0]["posted_at"] == "2026-03-14"


# Package handling and safety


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


def test_coded_error_detail_schema_documents_optional_errors():
    from app.errors import EventNotFoundError
    from app.main import _coded_response, app

    detail_schema = app.openapi()["components"]["schemas"]["CodedErrorDetail"]
    assert "errors" in detail_schema["properties"]
    assert detail_schema["required"] == ["code", "message"]

    plain = json.loads(_coded_response(EventNotFoundError("missing")).body)
    assert plain == {"detail": {"code": "event_not_found", "message": "missing"}}
    detailed = json.loads(
        _coded_response(
            InvalidOsaDocumentError("bad", errors=[{"code": "x", "path": [], "message": "bad"}])
        ).body
    )
    assert detailed["detail"]["errors"] == [{"code": "x", "path": [], "message": "bad"}]


def test_write_osa_zip_to_temp_file_streams_multiple_media_and_skips_bad_entries():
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

    def _chunked(data: bytes, size: int):
        def _open():
            for i in range(0, len(data), size):
                yield data[i : i + size]

        return _open

    def _failing_stream():
        def _open():
            yield b"partial"
            raise MediaStreamError("storage read failed")

        return _open

    zip_path = write_osa_zip_to_temp_file(
        doc,
        {
            src_media.sha256: (_chunked(src_bytes, 64), "video/mp4"),
            proof_media.sha256: (_chunked(proof_bytes, 50), "image/png"),
            "0" * 64: (_chunked(b"wrong-digest", 4), "image/jpeg"),
            "1" * 64: (_failing_stream(), "image/jpeg"),
        },
    )
    try:
        assert zip_path.exists()
        assert zip_path.suffix == ".zip"
        raw = zip_path.read_bytes()
        osa.read_package(io.BytesIO(raw))
        parsed = read_osa_zip_bytes(raw)
        assert parsed.files == {
            src_media.sha256: src_bytes,
            proof_media.sha256: proof_bytes,
        }
        with zipfile.ZipFile(zip_path, "r") as zf:
            infos = {info.filename: info for info in zf.infolist()}
            assert infos[osa.PACKAGE_DOCUMENT].compress_type == zipfile.ZIP_DEFLATED
            assert infos[f"files/{src_media.sha256}.mp4"].compress_type == zipfile.ZIP_STORED
            assert infos[f"files/{proof_media.sha256}.png"].compress_type == zipfile.ZIP_STORED
    finally:
        zip_path.unlink(missing_ok=True)


def test_write_osa_zip_to_temp_file_cleans_up_temp_file_on_failure(monkeypatch):
    import tempfile
    from pathlib import Path

    from app.services.osa import package as pkg_mod

    owner = _fake_user("alice")
    blob = b"A" * 1024
    src_media = _fake_media(blob, filename="big.jpg")
    doc, _ = build_osa_document(
        events=[_fake_event(owner, [(_fake_source(media=src_media), "direct")])],
        created_at=_NOW,
    )

    created_paths: list[Path] = []
    real_ntf = tempfile.NamedTemporaryFile

    def _tracking_ntf(*args, **kwargs):
        handle = real_ntf(*args, **kwargs)
        created_paths.append(Path(handle.name))
        return handle

    monkeypatch.setattr(pkg_mod.tempfile, "NamedTemporaryFile", _tracking_ntf)

    # 1) Exceeding max_media_bytes raises OsaArchiveTooLargeError and unlinks the temp ZIP.
    with pytest.raises(OsaArchiveTooLargeError):
        write_osa_zip_to_temp_file(
            doc,
            {src_media.sha256: (lambda: iter([blob[:512], blob[512:]]), "image/jpeg")},
            max_media_bytes=512,
        )
    assert len(created_paths) == 1
    assert not created_paths[0].exists()

    # 2) An unexpected failure mid-build also unlinks the temp ZIP immediately.
    def _boom():
        yield b"part"
        raise RuntimeError("disk fault")

    with pytest.raises(RuntimeError, match="disk fault"):
        write_osa_zip_to_temp_file(doc, {src_media.sha256: (_boom, "image/jpeg")})
    assert len(created_paths) == 2
    assert not created_paths[1].exists()


def test_export_response_streams_temp_zip_and_unlinks_after_completion_and_abort(tmp_path):
    import anyio
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.routers.osa import _export_response
    from app.services.osa.export import ExportPayload

    # Normal HTTP delivery returns exact headers and content, then unlinks the temp file.
    zip_file = tmp_path / "normal.osa.zip"
    zip_file.write_bytes(b"PK\x03\x04payload")
    mini = FastAPI()

    @mini.get("/download")
    def _download():
        return _export_response(
            ExportPayload(
                media_type="application/zip",
                filename="event-123.osa.zip",
                file_path=zip_file,
            )
        )

    with TestClient(mini) as mini_client:
        resp = mini_client.get("/download")
    assert resp.status_code == 200
    assert resp.content == b"PK\x03\x04payload"
    assert resp.headers["content-type"] == "application/zip"
    assert resp.headers["content-disposition"] == 'attachment; filename="event-123.osa.zip"'
    assert not zip_file.exists()

    # Early abort during ASGI streaming also unlinks the temp file.
    aborted_file = tmp_path / "aborted.osa.zip"
    aborted_file.write_bytes(b"PK\x03\x04aborted")
    response = _export_response(
        ExportPayload(
            media_type="application/zip",
            filename="event-456.osa.zip",
            file_path=aborted_file,
        )
    )

    async def _run_aborted_send():
        async def _receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def _send(message):
            if message["type"] == "http.response.body":
                raise ConnectionResetError("client disconnected")

        scope = {"type": "http", "method": "GET", "path": "/download", "headers": []}
        with pytest.raises(ConnectionResetError):
            await response(scope, _receive, _send)

    anyio.run(_run_aborted_send)
    assert not aborted_file.exists()


def test_append_streamed_media_entry_closes_iterator_immediately_on_size_limit():
    """Raising OsaArchiveTooLargeError closes the active generator or iterator immediately."""
    owner = _fake_user("alice")
    blob = b"B" * 1024
    src_media = _fake_media(blob, filename="oversized.jpg")
    doc, _ = build_osa_document(
        events=[_fake_event(owner, [(_fake_source(media=src_media), "direct")])],
        created_at=_NOW,
    )

    # 1) Generator: hold an external reference so GC cannot run finally: on our behalf.
    gen_closed = False
    held_generators: list[object] = []

    def _open_generator():
        def _gen():
            nonlocal gen_closed
            try:
                yield blob[:512]
                yield blob[512:]
            finally:
                gen_closed = True

        instance = _gen()
        held_generators.append(instance)
        return instance

    with pytest.raises(OsaArchiveTooLargeError):
        write_osa_zip_to_temp_file(
            doc,
            {src_media.sha256: (_open_generator, "image/jpeg")},
            max_media_bytes=512,
        )
    assert gen_closed is True
    assert len(held_generators) == 1

    # 2) Custom iterator with a close() method: close() runs immediately while referenced.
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

    held_iterators: list[_TrackedIterator] = []

    def _open_custom():
        iterator = _TrackedIterator()
        held_iterators.append(iterator)
        return iterator

    with pytest.raises(OsaArchiveTooLargeError):
        write_osa_zip_to_temp_file(
            doc,
            {src_media.sha256: (_open_custom, "image/jpeg")},
            max_media_bytes=512,
        )
    assert len(held_iterators) == 1
    assert held_iterators[0].closed is True


def test_selective_gzip_middleware_skips_compressed_types_and_compresses_json(tmp_path):
    """SelectiveGZipMiddleware skips zip, image/*, and video/* while still compressing JSON."""
    from fastapi import FastAPI, Response
    from fastapi.testclient import TestClient

    from app.middleware.gzip import SelectiveGZipMiddleware
    from app.routers.osa import _export_response
    from app.services.osa.export import ExportPayload

    zip_file = tmp_path / "sample.osa.zip"
    zip_payload = b"PK\x03\x04" + (b"Z" * 4096)
    zip_file.write_bytes(zip_payload)

    mini = FastAPI()
    mini.add_middleware(SelectiveGZipMiddleware, minimum_size=1000)

    @mini.get("/zip")
    def _zip():
        return _export_response(
            ExportPayload(
                media_type="application/zip",
                filename="sample.osa.zip",
                file_path=zip_file,
            )
        )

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
        zip_resp = mini_client.get("/zip", headers={"Accept-Encoding": "gzip"})
        assert zip_resp.status_code == 200
        assert "content-encoding" not in zip_resp.headers
        assert int(zip_resp.headers["content-length"]) == len(zip_payload)
        assert zip_resp.content == zip_payload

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

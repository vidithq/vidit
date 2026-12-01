"""Builders for OSA 0.5.0 test documents, their media and their ``.osa.zip`` packages."""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from collections.abc import Mapping, Sequence
from typing import Any

import osa
from PIL import Image

from app.services.osa.export import OSA_DOCUMENT_SCHEMA
from app.services.storage import safe_storage_extension

DEFAULT_TS = "2026-05-01T12:00:00Z"

POLYGON = {
    "type": "Polygon",
    "coordinates": [
        [[35.04, 48.46], [35.05, 48.46], [35.05, 48.47], [35.04, 48.47], [35.04, 48.46]]
    ],
}


def osa_doc(
    *,
    events: Sequence[dict[str, Any]] = (),
    sources: Sequence[dict[str, Any]] = (),
    cases: Sequence[dict[str, Any]] | None = None,
    created_at: str = DEFAULT_TS,
    producer: str = "azimut",
) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "$schema": OSA_DOCUMENT_SCHEMA,
        "producer": {"tool": producer, "version": "1.0.0"},
        "created_at": created_at,
        "events": list(events),
        "sources": list(sources),
    }
    if cases is not None:
        doc["cases"] = list(cases)
    return doc


def event_entry(
    ev_id: str,
    sources: Sequence[str | dict[str, Any]],
    *,
    title: str = "OSA event",
    updated_at: str = DEFAULT_TS,
    lat: float = 48.5,
    lng: float = 35.1,
    **fields: Any,
) -> dict[str, Any]:
    """An event citing ``sources``: a bare id cites it as ``direct``."""
    return {
        "id": ev_id,
        "title": title,
        "location": {"lat": lat, "lng": lng},
        "sources": [{"id": s, "role": "direct"} if isinstance(s, str) else s for s in sources],
        "authors": [{"name": "analyst"}],
        "updated_at": updated_at,
        **fields,
    }


def source_entry(
    src_id: str, url: str, *, posted_at: str | None = None, **fields: Any
) -> dict[str, Any]:
    link = {"url": url} if posted_at is None else {"url": url, "posted_at": posted_at}
    return {"id": src_id, "links": [link], "graphic": False, **fields}


def case_entry(
    case_id: str,
    *,
    title: str = "OSA case",
    description: str = "Case notes",
    updated_at: str = DEFAULT_TS,
    **fields: Any,
) -> dict[str, Any]:
    return {
        "id": case_id,
        "title": title,
        "description": description,
        "updated_at": updated_at,
        **fields,
    }


def media_entry(digest: str, filename: str, mime: str = "image/jpeg") -> dict[str, Any]:
    return {"sha256": digest, "mime": mime, "filename": filename}


def image_bytes(rgb: tuple[int, int, int], fmt: str = "JPEG") -> tuple[bytes, str]:
    """An 8x8 image of one colour and its sha256."""
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), rgb).save(buf, format=fmt)
    raw = buf.getvalue()
    return raw, hashlib.sha256(raw).hexdigest()


def rich_event_passive(
    source_id: str, proof_sha: str, *, topics: list[str] | None = None
) -> dict[str, Any]:
    """An event's passive fields, every one set, each carrying a third-party key."""
    return {
        "location": {
            "confidence": "certain",
            "radius_m": 30.0,
            "footprint": POLYGON,
            "example:method": "satellite_match",
        },
        "time": [
            {
                "value": "2026-05-01T10:00:00Z",
                "role": "occurred",
                "confidence": "probable",
                "azimut:sun": "low",
            },
            {"value": "2026-05-01", "role": "observed", "source": source_id},
        ],
        "proof_points": [
            {
                "lat": 48.465,
                "lng": 35.047,
                "role": "camera",
                "label": "Bridge approach",
                "source": source_id,
                "confidence": "certain",
                "azimut:fov": 65,
            },
            {"lat": 48.466, "lng": 35.048, "role": "landmark", "label": "Water tower"},
        ],
        "proof_media": {proof_sha: {"credit": "analyst_a", "license": "CC-BY-4.0"}},
        "topics": topics if topics is not None else ["Q110999040"],
        "license": "CC-BY-4.0",
        "origin": {"tool": "azimut", "url": "https://azimut.example/events/1"},
    }


def rich_source_passive() -> dict[str, Any]:
    """A source's passive fields, every one set."""
    return {
        "publisher": {
            "name": "Local Reporter",
            "platform": "telegram",
            "url": "https://t.me/localreporter",
        },
        "license": "CC-BY-4.0",
        "origin": {"tool": "azimut", "url": "https://azimut.example/src/1"},
        "media": {"credit": "Reporter", "license": "CC-BY-4.0"},
    }


def build_osa_zip(
    document: Mapping[str, Any],
    media_bytes: Mapping[str, tuple[bytes, str]],
) -> bytes:
    """A ``.osa.zip`` of ``document`` and ``media_bytes`` (sha256 to ``(data, mime)``)."""
    buf = io.BytesIO()
    doc_bytes = (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    with zipfile.ZipFile(buf, mode="w") as archive:
        archive.writestr(osa.PACKAGE_DOCUMENT, doc_bytes, compress_type=zipfile.ZIP_DEFLATED)
        for sha256, (data, mime) in sorted(media_bytes.items()):
            archive.writestr(
                f"files/{sha256}{safe_storage_extension(mime)}",
                data,
                compress_type=zipfile.ZIP_STORED,
            )
    return buf.getvalue()

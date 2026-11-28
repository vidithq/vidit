"""Vocabulary parity tests between Vidit enums and OSA 0.3.0 JSON schemas."""

from __future__ import annotations

import json
from importlib.resources import files

from app.models.source import CAPTURE_DEVICES
from app.schemas.osa import (
    ARCHIVE_PROVIDERS,
    LOCATION_CONFIDENCES,
    OSA_CONFIDENCES,
    PROOF_POINT_ROLES,
    SOURCE_ROLES,
    TIME_ROLES,
)


def _load_schema(name: str) -> dict:
    return json.loads((files("osa") / "schemas" / name).read_text(encoding="utf-8"))


def test_capture_devices_match_osa_schema():
    schema = _load_schema("source.schema.json")
    assert list(CAPTURE_DEVICES) == schema["properties"]["capture_device"]["enum"]


def test_source_roles_match_osa_schema():
    schema = _load_schema("event.schema.json")
    assert list(SOURCE_ROLES) == schema["$defs"]["cited_source"]["properties"]["role"]["enum"]


def test_location_confidences_match_osa_schema():
    schema = _load_schema("common.schema.json")
    expected = schema["$defs"]["confidence"]["enum"]
    assert list(LOCATION_CONFIDENCES) == expected
    assert list(OSA_CONFIDENCES) == expected


def test_time_roles_match_osa_schema():
    schema = _load_schema("event.schema.json")
    assert list(TIME_ROLES) == schema["$defs"]["time"]["properties"]["role"]["enum"]


def test_proof_point_roles_match_osa_schema():
    schema = _load_schema("event.schema.json")
    assert list(PROOF_POINT_ROLES) == schema["$defs"]["point"]["properties"]["role"]["enum"]


def test_archive_providers_match_osa_schema():
    schema = _load_schema("source.schema.json")
    assert list(ARCHIVE_PROVIDERS) == schema["$defs"]["archive"]["properties"]["provider"]["enum"]

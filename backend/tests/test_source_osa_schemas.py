"""Unit tests for OSA 0.4.0 source schemas, model constraints, and archive/precision rules."""

from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError

from app.models.source import CAPTURE_DEVICES, EVIDENCE_ROLES, EventSource, Source, SourceLink
from app.schemas.source import (
    SourceCheck,
    SourceCreate,
    SourceLinkCreate,
    SourceOrigin,
    SourcePublisher,
)
from app.services.source_archive import provider_of, validate_snapshot


def test_capture_devices_match_osa_0_3_0_enum():
    assert CAPTURE_DEVICES == (
        "smartphone",
        "camera",
        "static_camera",
        "drone",
        "aircraft",
        "satellite",
        "dashcam",
        "body_cam",
    )
    assert EVIDENCE_ROLES == ("direct", "indirect")


@pytest.mark.parametrize("device", [*CAPTURE_DEVICES, None])
def test_source_create_accepts_osa_capture_devices_and_none(device):
    created = SourceCreate(capture_device=device, links=[SourceLinkCreate(url="https://x.com/1")])
    assert created.capture_device == device


@pytest.mark.parametrize("legacy", ["article", "official_statement", "other", "unknown", "tripod"])
def test_source_create_rejects_legacy_and_unknown_capture_devices(legacy):
    with pytest.raises(ValidationError):
        SourceCreate(capture_device=legacy, links=[SourceLinkCreate(url="https://x.com/1")])


def test_source_create_accepts_media_only_and_osa_metadata():
    osa_id = uuid.uuid4()
    created = SourceCreate(
        role="context",
        capture_device=None,
        upload_id=uuid.uuid4(),
        links=[],
        osa_id=osa_id,
        publisher=SourcePublisher(
            name="  Witness  ", platform="  telegram  ", url="https://t.me/witness"
        ),
        license="  CC-BY-4.0  ",
        origin=SourceOrigin(tool="azimut", url="https://example.org/case/1"),
    )
    assert created.role == "context"
    assert created.links == []
    assert created.osa_id == osa_id
    assert created.publisher is not None
    assert (created.publisher.name, created.publisher.platform, created.publisher.url) == (
        "Witness",
        "telegram",
        "https://t.me/witness",
    )
    assert created.license == "CC-BY-4.0"
    assert created.origin is not None
    assert (created.origin.tool, created.origin.url) == ("azimut", "https://example.org/case/1")


def test_publisher_and_origin_validation():
    with pytest.raises(ValidationError):
        SourcePublisher(name="   ")
    with pytest.raises(ValidationError):
        SourcePublisher(name="Witness", url="javascript:alert(1)")
    with pytest.raises(ValidationError):
        SourceOrigin(tool="Bad Tool!")
    with pytest.raises(ValidationError):
        SourceOrigin(tool="azimut", url="ftp://example.org/case/1")


def test_source_link_precision_and_archive_provider():
    default_link = SourceLinkCreate(url="https://example.com/1")
    assert default_link.posted_at_precision == "instant"

    day_link = SourceLinkCreate(url="https://example.com/1", posted_at_precision="day")
    assert day_link.posted_at_precision == "day"

    with pytest.raises(ValidationError):
        SourceLinkCreate(url="https://example.com/1", posted_at_precision="month")

    snap = "https://web.archive.org/web/20260501120000/https://example.com/1"
    assert validate_snapshot(snap) == "wayback"
    assert provider_of("https://archive.ph/abc12") == "archive_today"
    assert provider_of("https://ghostarchive.org/archive/abc12") == "ghostarchive"
    assert provider_of("https://perma.cc/ABCD-1234") is None


def test_source_check_uses_capture_device():
    checked = SourceCheck(capture_device="satellite")
    assert checked.capture_device == "satellite"
    with pytest.raises(ValidationError):
        SourceCheck(capture_device="drone")


def test_model_constraints_exist_for_shared_sources_and_osa_columns():
    event_source_checks = {
        c.name for c in EventSource.__table__.constraints if getattr(c, "name", None)
    }
    source_checks = {c.name for c in Source.__table__.constraints if getattr(c, "name", None)}
    link_checks = {c.name for c in SourceLink.__table__.constraints if getattr(c, "name", None)}

    assert "ck_event_sources_role_valid" in event_source_checks
    assert {
        "ck_sources_capture_device_valid",
        "ck_sources_site_capture",
        "ck_sources_publisher_name",
        "ck_sources_origin_tool",
    } <= source_checks
    assert "ck_sources_one_owner" not in source_checks
    assert {
        "ck_source_links_posted_at_precision_valid",
        "ck_source_links_archive_provider_valid",
        "ck_source_links_archive_stamp",
    } <= link_checks

"""Pure-Python unit tests for OSA 0.3.0 case schemas and model constraints."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from app.models.case import Case, CaseSource, case_conflicts, case_tags
from app.schemas.case import CaseCreate, CaseDetail, CaseSourceAdd, CaseUpdate
from app.schemas.osa import OsaOrigin, OsaWithdrawn
from app.schemas.source import SourceCreate, SourceLinkCreate


def test_case_create_accepts_full_osa_metadata():
    osa_id = uuid.uuid4()
    tag_id = uuid.uuid4()
    conflict_id = uuid.uuid4()
    source_id = uuid.uuid4()
    created = CaseCreate(
        title="  Northern corridor  ",
        description="<p>Summary of strikes.</p>",
        topics=["Q110999040", "Q212"],
        tag_ids=[tag_id, tag_id],
        conflict_ids=[conflict_id],
        source_ids=[source_id, source_id],
        license="  CC-BY-4.0  ",
        origin=OsaOrigin(tool="azimut", url="https://example.org/cases/1"),
        withdrawn=OsaWithdrawn(
            at=datetime(2026, 6, 1, 12, 0, 0),
            reason="  Superseded by consolidated dossier  ",
        ),
        osa_id=osa_id,
    )
    assert created.title == "Northern corridor"
    assert created.topics == ["Q110999040", "Q212"]
    assert created.tag_ids == [tag_id]
    assert created.conflict_ids == [conflict_id]
    assert created.source_ids == [source_id]
    assert created.license == "CC-BY-4.0"
    assert created.origin == OsaOrigin(tool="azimut", url="https://example.org/cases/1")
    assert created.withdrawn is not None
    assert created.withdrawn.at == datetime(2026, 6, 1, 12, 0, 0, tzinfo=UTC)
    assert created.withdrawn.reason == "Superseded by consolidated dossier"
    assert created.osa_id == osa_id


@pytest.mark.parametrize("bad_topic", ["", "Q", "Q0", "Q01", "q123", "123", "P31", "Q12a"])
def test_case_topics_reject_non_qid_values(bad_topic):
    with pytest.raises(ValidationError):
        CaseCreate(title="Case", description="<p>Desc</p>", topics=[bad_topic])


def test_case_topics_reject_duplicates():
    with pytest.raises(ValidationError):
        CaseCreate(title="Case", description="<p>Desc</p>", topics=["Q212", " Q212 "])


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, None),
        ("", None),
        ("   ", None),
        ("CC-BY-4.0", "CC-BY-4.0"),
        ("Apache-2.0", "Apache-2.0"),
        ("CC0-1.0", "CC0-1.0"),
        (
            "https://creativecommons.org/licenses/by/4.0/",
            "https://creativecommons.org/licenses/by/4.0/",
        ),
        ("http://example.org/license", "http://example.org/license"),
    ],
)
def test_case_license_accepts_spdx_and_http_urls(raw, expected):
    created = CaseCreate(title="Case", description="<p>Desc</p>", license=raw)
    assert created.license == expected


@pytest.mark.parametrize(
    "bad_license",
    [
        "Creative Commons 4.0",
        "ftp://example.org/license",
        "javascript:alert(1)",
        "A" * 513,
    ],
)
def test_case_license_rejects_invalid_values(bad_license):
    with pytest.raises(ValidationError):
        CaseCreate(title="Case", description="<p>Desc</p>", license=bad_license)


def test_osa_origin_and_withdrawn_validation():
    assert OsaOrigin(tool="vidit").url is None
    assert OsaOrigin(tool="vidit", url="   ").url is None

    with pytest.raises(ValidationError):
        OsaOrigin(tool="Bad-Tool")
    with pytest.raises(ValidationError):
        OsaOrigin(tool="vidit", url="ftp://example.org/case/1")
    with pytest.raises(ValidationError):
        OsaOrigin(tool="vidit", extra="nope")  # type: ignore[call-arg]

    with pytest.raises(ValidationError):
        OsaWithdrawn(at=datetime(2026, 6, 1, tzinfo=UTC), reason="   ")
    with pytest.raises(ValidationError):
        OsaWithdrawn(at=datetime(2026, 6, 1, tzinfo=UTC), reason="reason", extra="x")  # type: ignore[call-arg]


def test_case_update_tracks_explicitly_sent_fields():
    minimal = CaseUpdate(title="Updated", description="<p>Updated.</p>")
    assert minimal.model_fields_set == {"title", "description"}

    clearing = CaseUpdate(
        title="Updated",
        description="<p>Updated.</p>",
        license=None,
        origin=None,
        withdrawn=None,
    )
    assert {"license", "origin", "withdrawn"} <= clearing.model_fields_set


def test_case_source_add_requires_exactly_one_mode():
    sid = uuid.uuid4()
    by_id = CaseSourceAdd(source_id=sid, position=2)
    assert by_id.source_id == sid
    assert by_id.position == 2

    by_spec = CaseSourceAdd(
        source=SourceCreate(title="Clip", links=[SourceLinkCreate(url="https://example.com/1")])
    )
    assert by_spec.source is not None

    with pytest.raises(ValidationError):
        CaseSourceAdd()
    with pytest.raises(ValidationError):
        CaseSourceAdd(
            source_id=sid,
            source=SourceCreate(links=[SourceLinkCreate(url="https://example.com/1")]),
        )
    with pytest.raises(ValidationError):
        CaseSourceAdd(
            source=SourceCreate(id=sid, links=[SourceLinkCreate(url="https://example.com/1")])
        )
    with pytest.raises(ValidationError):
        CaseSourceAdd(source_id=sid, position=-1)


def test_case_detail_extends_case_read_with_sources():
    assert "sources" in CaseDetail.model_fields
    for field in (
        "osa_id",
        "topics",
        "tags",
        "conflicts",
        "license",
        "origin",
        "withdrawn",
        "source_count",
    ):
        assert field in CaseDetail.model_fields


def test_case_model_constraints_and_indexes_match_migration():
    case_checks = {c.name for c in Case.__table__.constraints if getattr(c, "name", None)}
    case_indexes = {idx.name for idx in Case.__table__.indexes}
    case_source_indexes = {idx.name for idx in CaseSource.__table__.indexes}
    case_tag_indexes = {idx.name for idx in case_tags.indexes}
    case_conflict_indexes = {idx.name for idx in case_conflicts.indexes}

    assert {"ck_cases_origin_tool", "ck_cases_withdrawn_pair"} <= case_checks
    assert {
        "ix_cases_owner_created_at",
        "ix_cases_osa_id",
        "uq_cases_owner_osa_id",
        "ix_cases_search_fts",
    } <= case_indexes
    assert "ix_case_sources_source_id" in case_source_indexes
    assert "ix_case_tags_tag_id" in case_tag_indexes
    assert "ix_case_conflicts_conflict_id" in case_conflict_indexes

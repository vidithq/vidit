"""Pure-Python unit tests for case schemas and model indexes."""

from __future__ import annotations

import uuid

from app.models.case import Case, CaseSource
from app.schemas.case import CaseCreate, CaseDetail, CaseUpdate


def test_case_create_deduplicates_source_and_event_ids():
    source_id = uuid.uuid4()
    event_id = uuid.uuid4()
    created = CaseCreate(
        title="  Northern corridor  ",
        description="<p>Summary of strikes.</p>",
        source_ids=[source_id, source_id],
        event_ids=[event_id, event_id],
    )
    assert created.title == "Northern corridor"
    assert created.source_ids == [source_id]
    assert created.event_ids == [event_id]


def test_case_update_tracks_explicitly_sent_fields():
    minimal = CaseUpdate(title="Updated", description="<p>Updated.</p>")
    assert minimal.model_fields_set == {"title", "description"}

    with_sources = CaseUpdate(title="Updated", description="<p>Updated.</p>", source_ids=[])
    assert "source_ids" in with_sources.model_fields_set


def test_case_detail_extends_case_read_with_sources():
    assert {"sources", "source_count", "tags"} <= set(CaseDetail.model_fields)


def test_case_model_indexes_match_migration():
    case_indexes = {idx.name for idx in Case.__table__.indexes}
    case_source_indexes = {idx.name for idx in CaseSource.__table__.indexes}

    assert {
        "ix_cases_owner_created_at",
        "uq_cases_owner_osa_id",
        "ix_cases_search_fts",
    } <= case_indexes
    assert "ix_cases_osa_id" not in case_indexes
    assert "ix_case_sources_source_id" in case_source_indexes

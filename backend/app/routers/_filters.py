"""The standard event filter set (``services/event_filters.EventFilters``) as query parameters,
one dependency for every read that lists events.

Mirrored by the surfaces of ``frontend/src/components/filters/model.ts::DIMENSIONS``; change both.
"""

from dataclasses import replace
from typing import Annotated

from fastapi import Depends, Query

from app.schemas import USERNAME_PATTERN
from app.services.event_filters import (
    EventFilters,
    validate_media_types,
    validate_source_filters,
    validate_status_filter,
)


def event_filters(
    # List params take multiple values (?tag=a&tag=b), any-match within a list.
    conflict: list[str] | None = Query(None),
    capture_device: list[str] | None = Query(None),
    role: list[str] | None = Query(None),
    tag: list[str] | None = Query(None),
    occurred_date_from: str | None = None,
    occurred_date_to: str | None = None,
    submitted_from: str | None = None,
    submitted_to: str | None = None,
    author: str | None = Query(
        None,
        pattern=USERNAME_PATTERN,
        description="Keep the events credited to this username (exact, case-insensitive); on"
        " search, also the sites and cases it owns",
    ),
    media: list[str] | None = Query(None),
    approved: bool = Query(False, description="Keep events approved on their live version"),
    approved_by: str | None = Query(
        None,
        pattern=USERNAME_PATTERN,
        description="Keep events this analyst approved on their live version (username)",
    ),
    approved_by_org: str | None = Query(
        None,
        pattern=USERNAME_PATTERN,
        description="Keep events this organization approved on their live version (slug)",
    ),
    has_coords: bool | None = Query(None, description="true: with a location; false: without"),
) -> EventFilters:
    """The filter set, ``status`` left unset; 422 on a value outside its domain. Dates are
    parsed when the filters apply (``EventFilters.apply``)."""
    validate_media_types(media)
    validate_source_filters(capture_device, role)
    return EventFilters(
        conflict=conflict,
        capture_device=capture_device,
        role=role,
        tag=tag,
        occurred_date_from=occurred_date_from,
        occurred_date_to=occurred_date_to,
        submitted_from=submitted_from,
        submitted_to=submitted_to,
        author=author,
        media=media,
        approved=approved,
        approved_by=approved_by,
        approved_by_org=approved_by_org,
        has_coords=has_coords,
    )


Filters = Annotated[EventFilters, Depends(event_filters)]


def event_filters_with_status(
    filters: Filters,
    # Multi-value, any-match; a single value parses to a one-item list.
    status: list[str] | None = Query(None),
) -> EventFilters:
    """``event_filters`` plus ``status`` validation."""
    validate_status_filter(status)
    return replace(filters, status=status)


FiltersWithStatus = Annotated[EventFilters, Depends(event_filters_with_status)]

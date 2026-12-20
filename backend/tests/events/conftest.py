"""Shared fixtures for the events test package."""

from __future__ import annotations

import pytest

from app.cache import invalidate_points, point_snapshots


@pytest.fixture(autouse=True)
def _clear_points_caches(monkeypatch):
    """The points caches are process-global. A snapshot outlives a write for ``min_age``: at
    zero, each invalidation rebuilds it."""
    monkeypatch.setattr(point_snapshots, "_min_age", 0)
    invalidate_points()
    yield
    invalidate_points()

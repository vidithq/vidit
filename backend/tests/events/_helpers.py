"""The published-event, approval and notification helpers, the proof staging helpers,
and the source helpers (``stage_file``, ``source_spec``, ``sources_field``) the
event write payloads take."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.models.event import (
    Event,
    EventGeolocator,
)
from app.models.user import User
from tests._fixtures import TINY_JPEG, client, make_event
from tests.conftest import login_as

# ``/events/points`` requires a ``bbox``; tests not about it pass the whole globe.
WORLD_BBOX = "-90,-180,90,180"


def proof_html(url: str) -> str:
    return f'<p>Proof write-up.</p><img src="{url}">'


def stage_proof(
    user: User,
    content: bytes = TINY_JPEG,
    filename: str = "proof-1.jpg",
    content_type: str = "image/jpeg",
) -> str:
    """``POST /uploads`` with ``purpose=proof`` as ``user``: the ``storage_url`` to cite in
    ``proof`` HTML."""
    response = client.post(
        "/api/v1/uploads",
        headers=login_as(client, user),
        data={"purpose": "proof"},
        files={"file": (filename, content, content_type)},
    )
    assert response.status_code == 201, response.text
    [staged] = response.json()
    return staged["storage_url"]


def staged_proof(user: User, **kw: Any) -> str:
    """Stage one proof image as ``user`` and return proof HTML citing it."""
    return proof_html(stage_proof(user, **kw))


def stage_file(
    user: User,
    content: bytes = TINY_JPEG,
    filename: str = "footage.jpg",
    content_type: str = "image/jpeg",
) -> str:
    """``POST /uploads`` as ``user``: the id of the staged source file a source names."""
    response = client.post(
        "/api/v1/uploads",
        headers=login_as(client, user),
        files={"file": (filename, content, content_type)},
    )
    assert response.status_code == 201, response.text
    [staged] = response.json()
    return staged["id"]


def source_spec(
    url: str | None = "https://example.com/source",
    *,
    role: str | None = "direct",
    capture_device: str | None = "smartphone",
    upload_id: str | None = None,
    media_id: str | None = None,
    posted_at: str | None = "2026-05-01T12:00",
    snapshot_url: str | None = None,
    links: list[dict[str, Any]] | None = None,
    **extra: Any,
) -> dict[str, Any]:
    """One ``SourceCreate`` as an event write posts it; ``links`` replaces the one built from
    ``url``. ``capture_device=None`` sends null."""
    spec: dict[str, Any] = {
        "role": role,
        "capture_device": capture_device,
        "links": (
            links
            if links is not None
            else [{"url": url, "posted_at": posted_at, "snapshot_url": snapshot_url}]
            if url is not None
            else []
        ),
        **extra,
    }
    if upload_id is not None:
        spec["upload_id"] = upload_id
    if media_id is not None:
        spec["media_id"] = media_id
    return spec


def sources_field(*specs: dict[str, Any]) -> list[dict[str, Any]]:
    """The ``sources`` JSON field: a list of :func:`source_spec` entries."""
    return list(specs)


def filed_source(
    user: User, url: str = "https://example.com/source", **kw: Any
) -> list[dict[str, Any]]:
    """A ``sources`` list holding one direct source with a freshly staged file."""
    return sources_field(source_spec(url, upload_id=stage_file(user), **kw))


def published_geo(db, owner: User, **kw) -> Event:
    """A geolocated event ``owner`` holds the owner credit row of, as a published event does."""
    geo = make_event(db, author=owner, **kw)
    db.add(
        EventGeolocator(
            event_id=geo.id, user_id=owner.id, state="active", joined_at=datetime.now(UTC)
        )
    )
    db.commit()
    return geo


def approve(geo: Event, user: User, version_no: int = 1, **body):
    """``POST /events/{id}/approvals`` as ``user``; ``body`` adds ``note`` or ``organization``."""
    return client.post(
        f"/api/v1/events/{geo.id}/approvals",
        json={"version_no": version_no, **body},
        headers=login_as(client, user),
    )


def notifications_of(user: User) -> list[dict]:
    login_as(client, user)
    response = client.get("/api/v1/notifications")
    assert response.status_code == 200, response.text
    return response.json()

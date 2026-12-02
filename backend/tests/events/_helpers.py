"""The published-event, approval and notification helpers, the proof staging helpers,
and the source helpers (``stage_file``, ``source_spec``, ``sources_field``) the
event write payloads take."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from app.models.approval_request import ApprovalRequest
from app.models.conflict import Conflict
from app.models.event import (
    STATUS_CLOSED,
    STATUS_GEOLOCATED,
    STATUS_REQUESTED,
    Event,
    EventGeolocator,
)
from app.models.media import Media
from app.models.notification import Notification
from app.models.tag import Tag
from app.models.user import User
from tests._fixtures import TINY_JPEG, client, fake_sha256, make_event
from tests.conftest import login_as

# ``/events/points`` requires a ``bbox``; tests not about it pass the whole globe.
WORLD_BBOX = "-90,-180,90,180"

# Stored proof image URL on the dev media host the sanitiser admits.
STORED_PROOF_URL = "http://localhost:8000/local-storage/proof/u/stored.jpg"
SOURCE_URL = "https://example.com/source"
WAYBACK = f"https://web.archive.org/web/20260811120000/{SOURCE_URL}"
REQUEST_POST_URL = "https://example.com/post"

_UNSET: Any = object()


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


def published_with_floor(
    db,
    author: User,
    conflict: Conflict,
    *,
    proof_url: str = STORED_PROOF_URL,
    status: str = STATUS_GEOLOCATED,
    **kwargs: Any,
) -> Event:
    """An event (``geolocated`` unless ``status`` says otherwise) carrying the published floor."""
    geo = make_event(
        db,
        author=author,
        status=status,
        with_media=True,
        proof=proof_html(proof_url),
        conflicts=[conflict],
        **kwargs,
    )
    db.add(Media(sha256=fake_sha256(), event_id=geo.id, storage_url=proof_url, kind="image"))
    db.commit()
    db.refresh(geo)
    return geo


def keep_source(
    source_id: Any, media_id: Any, url: str | None = SOURCE_URL, **kw: Any
) -> dict[str, Any]:
    """A stored source re-posted by ``id`` with its own file, as the edit form sends it."""
    return source_spec(
        url,
        id=str(source_id),
        media_id=str(media_id) if media_id is not None else None,
        **kw,
    )


def kept_sources(
    event: Event,
    *,
    capture_device: str | None = "smartphone",
    url: str | None = _UNSET,
    **kw: Any,
) -> list[dict[str, Any]]:
    """The ``sources`` list re-posting every stored source of ``event`` by ``id`` with its file."""
    return sources_field(
        *(
            keep_source(
                source.id,
                source.media.id if source.media is not None else None,
                url=source.links[0].url if url is _UNSET else url,
                capture_device=capture_device,
                **kw,
            )
            for source in event.sources
        )
    )


def version_form(
    conflict: Conflict, sources: list[dict[str, Any]], **overrides: Any
) -> dict[str, Any]:
    """Full JSON edit payload keeping the stored proof image; override per test."""
    payload: dict[str, Any] = {
        "title": "Corrected title",
        "lat": 50.0,
        "lng": 30.0,
        "occurred_date": "2026-05-02",
        "proof": proof_html(STORED_PROOF_URL),
        "conflict_ids": [str(conflict.id)],
        "sources": sources,
    }
    payload.update(overrides)
    return payload


def publish_version(geo_id: Any, user: User, *, data: dict[str, Any] | None = None, **kwargs: Any):
    if data is not None:
        kwargs["json"] = data
    return client.post(
        f"/api/v1/events/{geo_id}/versions",
        headers=login_as(client, user),
        **kwargs,
    )


def make_request(
    db,
    *,
    author: User,
    title: str | None = None,
    source_url: str = REQUEST_POST_URL,
    status: str = STATUS_REQUESTED,
    deleted: bool = False,
    tags: list[Tag] | None = None,
    with_media: bool = True,
) -> Event:
    """A ``requested`` (or withdrawn ``closed``) event owned and requested by ``author``."""
    now = datetime.now(UTC)
    request = make_event(
        db,
        author=author,
        lat=None,
        lng=None,
        title=title or f"Request {uuid.uuid4().hex[:8]}",
        occurred_date=None,
        status=status,
        at=now,
        before_closed_status=STATUS_REQUESTED,
        source_url=source_url,
        with_media=with_media,
        capture_device=None,
        deleted=deleted,
        tags=tags,
    )
    request.requested_by_id = author.id
    if status == STATUS_CLOSED:
        request.requested_at = now
        request.close_reason = "Withdrawn"
    db.commit()
    db.refresh(request)
    return request


def geolocate_fulfilment(
    request_id: Any,
    fulfiller: User,
    conflict: Conflict,
    sources: list[dict[str, Any]],
    **overrides: Any,
):
    """POST the JSON payload that fulfils a requested event; only the proof image is new."""
    payload: dict[str, Any] = {
        "title": "Fulfilled from a request",
        "lat": 48.5,
        "lng": 34.5,
        "occurred_date": "2026-05-01",
        "conflict_ids": [str(conflict.id)],
        "proof": staged_proof(fulfiller),
        "sources": sources,
    }
    payload.update(overrides)
    return client.post(
        f"/api/v1/events/{request_id}/versions",
        headers=login_as(client, fulfiller),
        json=payload,
    )


def age_declines(db, geo: Event) -> None:
    """Move every decline on ``geo`` past the cooldown so the same request can go again."""
    db.query(ApprovalRequest).filter(
        ApprovalRequest.event_id == geo.id, ApprovalRequest.status == "declined"
    ).update({"resolved_at": datetime.now(UTC) - timedelta(days=8)})
    db.commit()


def notification_rows(db, user: User) -> list[tuple[str, uuid.UUID | None, uuid.UUID | None]]:
    """Every notification ``user`` holds as ``(kind, actor_id, event_id)``, read fresh."""
    db.expire_all()
    rows = db.query(Notification).filter(Notification.user_id == user.id).all()
    return [(r.kind, r.actor_id, r.event_id) for r in rows]


def decline_request(geo: Event, request_id: str, user: User):
    """``POST`` the decline of one approval request on ``geo`` as ``user``."""
    headers = login_as(client, user)
    return client.post(
        f"/api/v1/events/{geo.id}/approval-requests/{request_id}/decline", headers=headers
    )

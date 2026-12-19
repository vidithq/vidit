"""Shared test helpers: the shared ``client``, the user reaper, the ``make_event``,
``make_detection`` and ``source`` row factories, the audit row read, upload bytes, the X-export
file every archive test writes, direct reads / writes of the local storage root, small HTTP
and ingest stubs, and the bot's settings, X mocks and ledger cleanup.

The JPEG is real image bytes (the EXIF strip pre-decodes via Pillow, which
rejects a stub). It is embedded as hex so collection needs no Pillow.
"""

from __future__ import annotations

import io
import json
import secrets
import threading
import uuid
import zipfile
from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime, time, timedelta
from io import BytesIO
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import UploadFile
from fastapi.testclient import TestClient
from geoalchemy2.shape import from_shape
from shapely.geometry import Point
from sqlalchemy import or_

from app.config import settings
from app.database import SessionLocal
from app.main import app
from app.models.approval import EventApproval
from app.models.audit_log import AuditLog
from app.models.bot_mention import BotCatchUpCursor, BotMention
from app.models.case import Case
from app.models.conflict import Conflict
from app.models.content_report import ContentReport
from app.models.event import (
    ORIGIN_MANUAL,
    ORIGIN_X_BOT,
    STATUS_CLOSED,
    STATUS_DRAFT,
    STATUS_GEOLOCATED,
    Event,
    EventDetection,
    EventGeolocator,
    EventOrigin,
)
from app.models.invite_code import InviteCode
from app.models.media import Media
from app.models.notification import NotificationDelivery
from app.models.pending_registration import PendingRegistration
from app.models.source import EventSource, Source, SourceLink
from app.models.tag import Tag
from app.models.user import User
from app.services.sanitize import html_from_text, html_text
from app.services.storage import get_storage
from app.services.tweet_ingest import Detection, resolve_threads, x_post
from app.services.tweet_ingest.records import TweetRecord
from app.services.tweet_ingest.x_post import XPost

# Shared by every module; the root conftest clears its cookie jar around each test.
client = TestClient(app)

BOT_USER_ID = "999000"
DETECTION_URL = "https://x.com/a/status/1"
TELEGRAM_POST_URL = "https://t.me/somechannel/12345"
SYNTHETIC_ARCHIVE = Path(__file__).parent / "data" / "synthetic_archive"


def run_in_threads(
    *workers: Callable[[threading.Barrier], None], timeout: float = 5
) -> list[BaseException]:
    """Run each worker in its own thread, passing them one shared ``Barrier(len(workers))``.

    Returns what the workers raised (empty when all finished cleanly). Each worker decides
    where it waits on the barrier and what it collects.
    """
    barrier = threading.Barrier(len(workers))
    errors: list[BaseException] = []

    def run(worker: Callable[[threading.Barrier], None]) -> None:
        try:
            worker(barrier)
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=run, args=(w,)) for w in workers]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=timeout)
    return errors


def reap_users(db, user_ids: Iterable[uuid.UUID]) -> None:
    """Delete fixture users and every row that would block or outlive them. Commits.

    Only ``events.owner_id`` blocks a user delete; the rest are rows a test leaves behind:
    approvals ``ck_event_approvals_reviewer`` would refuse to keep without a reviewer,
    orphaned reports and deliveries that would count in the next test's queue or cap.
    """
    ids = list(user_ids)
    db.rollback()
    if ids:
        db.query(EventGeolocator).filter(EventGeolocator.user_id.in_(ids)).delete(
            synchronize_session=False
        )
        db.query(Event).filter(Event.owner_id.in_(ids)).delete(synchronize_session=False)
        db.query(Source).filter(Source.site_id.is_(None), ~Source.event_sources.any()).delete(
            synchronize_session=False
        )
        db.query(EventApproval).filter(EventApproval.reviewer_id.in_(ids)).delete(
            synchronize_session=False
        )
        db.query(AuditLog).filter(AuditLog.actor_id.in_(ids)).delete(synchronize_session=False)
        codes = db.query(InviteCode.id).filter(InviteCode.created_by_id.in_(ids))
        db.query(PendingRegistration).filter(PendingRegistration.invite_code_id.in_(codes)).delete(
            synchronize_session=False
        )
        db.query(InviteCode).filter(
            (InviteCode.created_by_id.in_(ids)) | (InviteCode.used_by_id.in_(ids))
        ).delete(synchronize_session=False)
        db.query(User).filter(User.id.in_(ids)).delete(synchronize_session=False)
    db.query(ContentReport).filter(
        ContentReport.event_id.is_(None),
        ContentReport.case_id.is_(None),
        ContentReport.site_id.is_(None),
        ContentReport.source_id.is_(None),
    ).delete(synchronize_session=False)
    db.query(NotificationDelivery).filter(NotificationDelivery.notification_id.is_(None)).delete(
        synchronize_session=False
    )
    db.commit()


def make_event(
    db,
    *,
    author: User,
    # ``None`` models a detection without a subject point (``ck_events_coords_status``).
    lat: float | None = 48.5,
    lng: float | None = 34.5,
    title: str | None = None,
    # ``None`` takes the model's empty-body default, which fails the proof-image floor.
    proof: str | None = None,
    occurred_date: date | None = date(2026, 5, 1),
    occurred_time: time | None = None,
    source_posted_at: datetime | None = None,
    deleted: bool = False,
    tags: list[Tag] | None = None,
    conflicts: list[Conflict] | None = None,
    status: str = STATUS_GEOLOCATED,
    # The lifecycle stamp of ``status``; now by default.
    at: datetime | None = None,
    version_no: int | None = None,
    detected_from_url: str | None = None,
    origin: EventOrigin | None = None,
    # The URL of the one ``direct`` source; ``None`` (and no media) models a source-less row.
    source_url: str | None = "https://example.com/source",
    # Each its own ``direct`` source, as the migration and the imports write them.
    secondary_source_urls: list[str] | None = None,
    # Replaces the sources the URL arguments build (or a factory returning fresh instances).
    sources: list[EventSource | Source] | Callable[[], list[EventSource | Source]] | None = None,
    # Sets every source's role.
    role: str | None = "direct",
    with_media: bool = False,
    proof_images: int = 0,
    is_graphic: bool = False,
    hidden: bool = False,
    capture_device: str | None = "smartphone",
) -> Event:
    """One event row owned by ``author``, a published geolocation by default, stamped as the
    lifecycle CHECKs require."""
    now = datetime.now(UTC)
    if callable(sources):
        sources = sources()
    with db.no_autoflush:
        geo = Event(
            owner_id=author.id,
            title=title or f"Geo {uuid.uuid4().hex[:8]}",
            coords=(
                from_shape(Point(lng, lat), srid=4326)
                if lat is not None and lng is not None
                else None
            ),
            occurred_date=occurred_date,
            occurred_time=occurred_time,
            status=status,
            version_no=(
                version_no
                if version_no is not None
                else (0 if status in (STATUS_DRAFT, STATUS_CLOSED) else 1)
            ),
            origin=origin
            if origin is not None
            else (ORIGIN_X_BOT if detected_from_url is not None else ORIGIN_MANUAL),
        )
        if sources is None:
            event_sources: list[EventSource] = []
            source_version_no = 0 if geo.version_no == 0 else 1
            if source_url is not None or with_media:
                event_sources.append(
                    EventSource(
                        role=role,
                        position=0,
                        source=Source(
                            owner_id=author.id,
                            version_no=source_version_no,
                            capture_device=capture_device,
                            is_graphic=is_graphic,
                            created_at=now,
                            links=(
                                [
                                    SourceLink(
                                        url=source_url,
                                        posted_at=source_posted_at
                                        or datetime(2026, 5, 1, 12, 0, tzinfo=UTC),
                                    )
                                ]
                                if source_url is not None
                                else []
                            ),
                            media=_media() if with_media else None,
                        ),
                    )
                )
            for offset, url in enumerate(secondary_source_urls or [], start=1):
                event_sources.append(
                    EventSource(
                        role=role,
                        position=len(event_sources),
                        source=Source(
                            owner_id=author.id,
                            version_no=source_version_no,
                            capture_device=None,
                            created_at=now + timedelta(microseconds=offset),
                            links=[SourceLink(url=url)],
                        ),
                    )
                )
        else:
            event_sources = []
            for position, item in enumerate(sources):
                if isinstance(item, EventSource):
                    if item.position is None:
                        item.position = position
                    if item.source.owner_id is None and item.source.site_id is None:
                        item.source.owner_id = author.id
                    event_sources.append(item)
                else:
                    if item.owner_id is None and item.site_id is None:
                        item.owner_id = author.id
                    event_sources.append(EventSource(role=role, position=position, source=item))
        geo.event_sources = event_sources
        if proof is not None:
            geo.proof = proof
        stamp = at or now
        if status == STATUS_GEOLOCATED:
            geo.geolocated_at = stamp
        elif status == STATUS_DRAFT:
            geo.drafted_at = stamp
        elif status == STATUS_CLOSED:
            geo.closed_at = stamp
        if detected_from_url is not None:
            geo.detection = EventDetection(from_url=detected_from_url)
        if deleted:
            geo.deleted_at = now
        if hidden:
            geo.hidden_at = now
        if tags:
            geo.tags = tags
        if conflicts:
            geo.conflicts = conflicts
        if proof_images:
            geo.media = [_media() for _ in range(proof_images)]
        db.add(geo)
    db.commit()
    db.refresh(geo)
    return geo


def make_detection(db, author: User, **kw: Any) -> Event:
    """A machine detection as the import leaves it: one source on the post it came
    from with no capture device, no conflict. ``kw`` are :func:`make_event` overrides."""
    kw.setdefault("source_url", DETECTION_URL)
    kw.setdefault("capture_device", None)
    kw.setdefault("detected_from_url", DETECTION_URL)
    return make_event(db, author=author, status=STATUS_DRAFT, **kw)


def source(
    url: str | None = None,
    *,
    role: str | None = "direct",
    capture_device: str | None = None,
    **kw: Any,
) -> EventSource:
    """One event source link with ``url`` as its only link (none when ``None``); ``kw`` are
    ``Source`` columns."""
    return EventSource(
        role=role,
        source=Source(
            capture_device=capture_device,
            links=[SourceLink(url=url)] if url is not None else [],
            **kw,
        ),
    )


def days(*pairs: tuple[str, int]) -> list[dict]:
    """The ``{date, count}`` rows of a day histogram, from ``(date, count)`` pairs."""
    return [{"date": day, "count": count} for day, count in pairs]


def extract_token(text: str) -> str:
    """The ``?token=`` value of the link in an email body."""
    return text.split("?token=", 1)[1].split()[0]


def mint_api_token(user: User, name: str = "workstation") -> dict[str, Any]:
    """``POST /auth/tokens`` as ``user``: the created token's body, secret included. Clears
    the client's cookies afterwards so only the bearer authenticates."""
    from tests.conftest import login_as

    response = client.post(
        "/api/v1/auth/tokens", json={"name": name}, headers=login_as(client, user)
    )
    assert response.status_code == 201, response.text
    client.cookies.clear()
    return response.json()


def bearer(token: str) -> dict[str, str]:
    """The ``Authorization`` header carrying ``token``."""
    return {"Authorization": f"Bearer {token}"}


def make_case(
    db,
    *,
    owner: User,
    title: str = "Dossier",
    description: str = "What this shelf holds.",
) -> Case:
    """One live case owned by ``owner``, committed and refreshed."""
    case = Case(owner_id=owner.id, title=title, **case_description(description))
    db.add(case)
    db.commit()
    db.refresh(case)
    return case


def audit_row(db, actor: User, action: str) -> AuditLog | None:
    """The ``action`` row ``actor`` wrote, ``None`` when there is none; raises on a second."""
    return (
        db.query(AuditLog)
        .filter(AuditLog.actor_id == actor.id, AuditLog.action == action)
        .one_or_none()
    )


def _media() -> Media:
    return Media(sha256=fake_sha256(), storage_url="s3://x/m.jpg", kind="image")


def error_code(response) -> str:
    return response.json()["detail"]["code"]


def storage_key(url: str) -> str:
    key = get_storage().key_from_url(url)
    assert key is not None
    return key


def zip_bytes(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def upload_file(name: str, content: bytes, content_type: str) -> UploadFile:
    return UploadFile(
        filename=name, file=io.BytesIO(content), headers={"content-type": content_type}
    )


def single_detection(thread: list[TweetRecord]) -> Detection:
    """The single detection a one-coordinate thread resolves to."""
    [detection] = resolve_threads([thread]).detections
    return detection


def mock_http_client(
    handler: Callable[[httpx.Request], httpx.Response], **kwargs: Any
) -> httpx.Client:
    """An ``httpx.Client`` wired to ``MockTransport(handler)``, safe when ``httpx.Client`` is patched."""
    return _HTTPX_CLIENT(transport=httpx.MockTransport(handler), **kwargs)


def mock_http_client_factory(
    handler: Callable[[httpx.Request], httpx.Response],
) -> Callable[..., httpx.Client]:
    """A factory suitable for ``monkeypatch.setattr(httpx, 'Client', ...)``."""
    return lambda **kwargs: mock_http_client(handler, **kwargs)


_HTTPX_CLIENT = httpx.Client


def _author_id(body: dict[str, Any]) -> str:
    user = body.get("user")
    name = user.get("screen_name") if isinstance(user, dict) else None
    return f"uid-{name.lower()}" if isinstance(name, str) and name else "uid-unknown"


def _api_media(body: dict[str, Any]) -> list[dict[str, Any]]:
    """The post's ``mediaDetails`` (else its ``photos``) as X API media objects."""
    post_id = body.get("id_str", "0")
    details = body.get("mediaDetails")
    if not (isinstance(details, list) and details):
        photos = body.get("photos")
        details = [
            {"type": "photo", "media_url_https": photo.get("url")}
            for photo in (photos if isinstance(photos, list) else [])
            if isinstance(photo, dict)
        ]
    media: list[dict[str, Any]] = []
    for index, detail in enumerate(details):
        if not isinstance(detail, dict):
            continue
        entry: dict[str, Any] = {"media_key": f"{post_id}_{index}", "type": detail.get("type")}
        if "media_url_https" in detail and detail.get("type") == "photo":
            entry["url"] = detail["media_url_https"]
        info = detail.get("video_info")
        if isinstance(info, dict) and isinstance(info.get("variants"), list):
            entry["variants"] = [
                {
                    **{k: v for k, v in variant.items() if k != "bitrate"},
                    **({"bit_rate": int(variant["bitrate"])} if "bitrate" in variant else {}),
                }
                for variant in info["variants"]
                if isinstance(variant, dict)
            ]
        media.append(entry)
    return media


NOT_FOUND_PROBLEM = "https://api.x.com/2/problems/resource-not-found"
NOT_AUTHORIZED_PROBLEM = "https://api.x.com/2/problems/not-authorized-for-resource"


def x_api_problem(post_id: str, problem: str = NOT_FOUND_PROBLEM) -> dict[str, Any]:
    """The 200 body the X API answers for a post it serves to nobody."""
    return {
        "errors": [
            {"resource_id": post_id, "resource_type": "tweet", "type": problem, "title": "Error"}
        ]
    }


def x_api_response(body: dict[str, Any], bodies: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """The X API lookup response for one post description.

    A description names a post in compact keys: ``id_str``, ``text``, ``created_at``,
    ``user.screen_name``, ``mediaDetails`` (or ``photos``), ``entities.urls``,
    ``in_reply_to_status_id_str`` and an inline ``quoted_tweet``. The reply targets the
    parent's author when ``bodies`` holds the parent, else the post's own. The quote
    appears as X serves it: an id plus its permalink among the links.
    """
    post_id = body["id_str"]
    author_id = _author_id(body)
    post: dict[str, Any] = {"id": post_id, "text": body.get("text"), "author_id": author_id}
    if "created_at" in body:
        post["created_at"] = body["created_at"]
    if "note_tweet" in body:
        post["note_tweet"] = body["note_tweet"]
    referenced: list[dict[str, str]] = []
    urls = list((body.get("entities") or {}).get("urls") or [])
    parent_id = body.get("in_reply_to_status_id_str")
    if isinstance(parent_id, str):
        referenced.append({"type": "replied_to", "id": parent_id})
        parent = bodies.get(parent_id)
        post["in_reply_to_user_id"] = _author_id(parent) if parent is not None else author_id
    quoted = body.get("quoted_tweet")
    if isinstance(quoted, dict) and isinstance(quoted.get("id_str"), str):
        referenced.append({"type": "quoted", "id": quoted["id_str"]})
        handle = (quoted.get("user") or {}).get("screen_name") or "i"
        urls.append(
            {
                "url": f"https://t.co/quote{quoted['id_str']}",
                "expanded_url": f"https://x.com/{handle}/status/{quoted['id_str']}",
            }
        )
    if referenced:
        post["referenced_tweets"] = referenced
    if urls:
        post["entities"] = {"urls": urls}
    includes: dict[str, Any] = {}
    media = _api_media(body)
    if media:
        post["attachments"] = {"media_keys": [entry["media_key"] for entry in media]}
        includes["media"] = media
    user = body.get("user")
    if isinstance(user, dict) and user.get("screen_name"):
        includes["users"] = [
            {"id": author_id, "name": user["screen_name"], "username": user["screen_name"]}
        ]
    return {"data": [post], "includes": includes, "meta": {"result_count": 1}}


def x_post_from(body: dict[str, Any]) -> XPost:
    """The post a read of the description ``body`` returns."""
    response = x_api_response(body, {})
    return x_post._map_post(body["id_str"], response["data"][0], response["includes"])


def with_quoted_posts(bodies: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """``bodies`` plus every inline ``quoted_tweet``, which X serves as a post of its own."""
    out = dict(bodies)
    for body in bodies.values():
        quoted = body.get("quoted_tweet")
        if isinstance(quoted, dict) and isinstance(quoted.get("id_str"), str):
            out.setdefault(quoted["id_str"], quoted)
    return out


def ingest_client(
    bodies: dict[str, dict[str, Any]],
    route: Callable[[httpx.Request], httpx.Response | None] | None = None,
) -> httpx.Client:
    """An X API transport serving the post descriptions ``bodies`` by id (see
    :func:`x_api_response`), X's not-found answer elsewhere; ``route`` answers first when it
    returns a response."""
    served = with_quoted_posts(bodies)

    def handler(req: httpx.Request) -> httpx.Response:
        if route is not None and (answer := route(req)) is not None:
            return answer
        post_id = req.url.params.get("ids", "")
        body = served.get(post_id)
        if body is None:
            return httpx.Response(200, json=x_api_problem(post_id))
        return httpx.Response(200, json=x_api_response(body, served))

    return mock_http_client(handler)


def write_client(posted: list[dict[str, object]], reply_id: str = "777") -> httpx.Client:
    """The bot's X write client: ``posted`` captures replies (answered ``reply_id``); any other
    write fails the test."""

    def handler(req: httpx.Request) -> httpx.Response:
        if (req.method, req.url.path) != ("POST", "/2/tweets"):
            # ``pytest.fail`` raises a ``BaseException``, which the bot's ``except Exception`` lets through.
            pytest.fail(f"the bot made an unexpected X write: {req.method} {req.url.path}")
        posted.append(json.loads(req.content))
        return httpx.Response(201, json={"data": {"id": reply_id}})

    return mock_http_client(handler)


def bot_settings(monkeypatch, *, consumer_secret: str = "cs") -> None:
    """Configure every X credential the bot reads, with ``consumer_secret`` signing webhooks."""
    monkeypatch.setattr(settings, "x_bot_bearer_token", "tok")
    monkeypatch.setattr(settings, "x_bot_user_id", BOT_USER_ID)
    monkeypatch.setattr(settings, "x_api_consumer_key", "ck")
    monkeypatch.setattr(settings, "x_api_consumer_secret", consumer_secret)
    monkeypatch.setattr(settings, "x_bot_access_token", "at")
    monkeypatch.setattr(settings, "x_bot_access_token_secret", "ats")


def mentions_response(data: list[dict[str, object]], users: dict[str, str]) -> httpx.Response:
    """The X mentions read answering ``data``, with ``users`` (id to username) as its includes."""
    return httpx.Response(
        200,
        json={
            "data": data,
            "includes": {"users": [{"id": uid, "username": name} for uid, name in users.items()]},
            "meta": {},
        },
    )


def clear_bot_state(mention_post_ids: Iterable[str], *, unfinished: bool = False) -> None:
    """Delete the catch-up cursor and the ledger rows of ``mention_post_ids``, plus every row
    not ``done`` when ``unfinished``. Commits on its own session."""
    session = SessionLocal()
    try:
        session.query(BotCatchUpCursor).delete(synchronize_session=False)
        ours = BotMention.mention_post_id.in_(list(mention_post_ids))
        session.query(BotMention).filter(
            or_(ours, BotMention.status != "done") if unfinished else ours
        ).delete(synchronize_session=False)
        session.commit()
    finally:
        session.close()


def fake_sha256() -> str:
    """A random hex digest for a ``Media`` row whose bytes the test never stores."""
    return secrets.token_hex(32)


def stored_path(key: str) -> Path:
    """Where ``LocalStorage`` puts ``key``, read at call time so a repointed ``local_storage_dir`` is followed."""
    return Path(settings.local_storage_dir) / key


def stored_bytes(key: str) -> bytes:
    """What storage holds at ``key``; raises ``FileNotFoundError`` on a miss.

    The production protocol has no whole-object read (archives stream via ``get_to_path``).
    """
    return stored_path(key).read_bytes()


def store_bytes(data: bytes, key: str) -> None:
    """Stage ``data`` at ``key`` on the local root, skipping the upload path."""
    path = stored_path(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def stored_keys() -> set[str]:
    """Every key the local storage root holds (emptied before each test, see ``conftest``)."""
    root = Path(settings.local_storage_dir)
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}


def write_archive_js(dest: Path, entries: list[dict[str, Any]]) -> None:
    """Write ``tweets.js`` under ``dest`` from raw X-export tweet dicts."""
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "tweets.js").write_text(
        "window.YTD.tweets.part0 = " + json.dumps([{"tweet": e} for e in entries]),
        encoding="utf-8",
    )


# 1×1 red JPEG, no EXIF, no ICC.
_TINY_JPEG_HEX = (
    "ffd8ffe000104a46494600010100000100010000ffdb0043000201010101010201010102020202020403020202020504040304060506060605060606070908060709070606080b08090a0a0a0a0a06080b0c0b0a0c090a0a0a"
    "ffdb004301020202020202050303050a0706070a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a"
    "ffc00011080001000103012200021101031101"
    "ffc4001f0000010501010101010100000000000000000102030405060708090a0b"
    "ffc400b5100002010303020403050504040000017d01020300041105122131410613516107227114328191a1082342b1c11552d1f02433627282090a161718191a25262728292a3435363738393a434445464748494a535455565758595a636465666768696a737475767778797a838485868788898a92939495969798999aa2a3a4a5a6a7a8a9aab2b3b4b5b6b7b8b9bac2c3c4c5c6c7c8c9cad2d3d4d5d6d7d8d9dae1e2e3e4e5e6e7e8e9eaf1f2f3f4f5f6f7f8f9fa"
    "ffc4001f0100030101010101010101010000000000000102030405060708090a0b"
    "ffc400b51100020102040403040705040400010277000102031104052131061241510761711322328108144291a1b1c109233352f0156272d10a162434e125f11718191a262728292a35363738393a434445464748494a535455565758595a636465666768696a737475767778797a82838485868788898a92939495969798999aa2a3a4a5a6a7a8a9aab2b3b4b5b6b7b8b9bac2c3c4c5c6c7c8c9cad2d3d4d5d6d7d8d9dae2e3e4e5e6e7e8e9eaf2f3f4f5f6f7f8f9fa"
    "ffda000c03010002110311003f00f8be8a28afe533fdfc3f"
    "ffd9"
)

TINY_JPEG: bytes = bytes.fromhex(_TINY_JPEG_HEX)

# Stand-in mp4 bytes: ingest stores videos without decoding them.
TINY_MP4: bytes = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isomFAKE"


def tweet_record(**kw: Any) -> TweetRecord:
    """A ``TweetRecord`` with defaults for the fields a test does not care about."""
    base: dict[str, Any] = {
        "tweet_id": "1",
        "handle": "analyst",
        "text": "",
        "created_at": "2025-11-12T14:33:00Z",
    }
    base.update(kw)
    return TweetRecord(**base)


def case_description(text: str = "What this shelf holds.") -> dict[str, Any]:
    """The HTML description and its plain-text projection a ``cases`` row stores.

    Spread it into the constructor: ``Case(..., **case_description("…"))``.
    """
    html = html_from_text(text)
    return {"description": html, "description_text": html_text(html)}


def gif_bytes(frames: int, size: tuple[int, int] = (8, 8)) -> bytes:
    """An animated GIF whose frame ``i`` is solid red ``40 * i``, so each frame reads apart."""
    from PIL import Image

    images = [Image.new("RGB", size, (40 * i, 0, 0)) for i in range(frames)]
    out = BytesIO()
    images[0].save(out, format="GIF", save_all=True, append_images=images[1:], duration=100)
    return out.getvalue()

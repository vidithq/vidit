"""Integration tests for Bluesky account linking, paste-a-post, and the Bluesky mention bot."""

from __future__ import annotations

import json
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import settings
from app.models.bot_mention import BlueskyBotCursor, BlueskyBotMention
from app.models.event import (
    ORIGIN_BLUESKY_BOT,
    STATUS_CLOSED,
    STATUS_GEOLOCATED,
    Event,
    EventDetection,
)
from app.models.user import User
from app.services import bluesky_api, bluesky_bot, detection
from tests._fixtures import make_event
from tests.conftest import login_as


@pytest.fixture(autouse=True)
def _reset_bluesky_state() -> None:
    bluesky_api._cache_clear()
    bluesky_bot._cached_session = None


def _make_user(
    db: Session,
    *,
    username: str,
    email: str,
    bluesky_handle: str | None = None,
    bluesky_did: str | None = None,
) -> User:
    user = User(
        id=uuid.uuid4(),
        username=username,
        email=email,
        password_hash="hashed",
        bluesky_handle=bluesky_handle,
        bluesky_did=bluesky_did,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _bsky_thread_payload(
    *,
    did: str,
    handle: str,
    rkey: str,
    text: str,
    parent_post: dict | None = None,
) -> dict:
    post = {
        "uri": f"at://{did}/app.bsky.feed.post/{rkey}",
        "cid": f"bafy{rkey}",
        "author": {"did": did, "handle": handle},
        "record": {
            "$type": "app.bsky.feed.post",
            "text": text,
            "createdAt": "2026-12-10T10:00:00.000Z",
        },
        "indexedAt": "2026-12-10T10:00:00.000Z",
    }
    thread: dict = {
        "$type": "app.bsky.feed.defs#threadViewPost",
        "post": post,
    }
    if parent_post is not None:
        post["record"]["reply"] = {
            "root": {"uri": parent_post["uri"], "cid": parent_post["cid"]},
            "parent": {"uri": parent_post["uri"], "cid": parent_post["cid"]},
        }
        thread["parent"] = {
            "$type": "app.bsky.feed.defs#threadViewPost",
            "post": parent_post,
        }
    return {"thread": thread}


def test_admin_link_bluesky_handle_and_did_and_conflict(
    client: TestClient,
    admin_user: User,
    make_user,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    u1 = make_user("bsky_u1")
    u2 = make_user("bsky_u2")
    headers = login_as(client, admin_user)

    monkeypatch.setattr(
        "app.services.admin.resolve_handle_best_effort",
        lambda handle: "did:plc:resolvedu1" if handle == "u1.bsky.social" else None,
    )

    resp = client.patch(
        f"/api/v1/admin/users/{u1.id}",
        headers=headers,
        json={"bluesky_handle": "@U1.Bsky.Social"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["bluesky_handle"] == "u1.bsky.social"
    assert body["bluesky_did"] == "did:plc:resolvedu1"

    # Linking the same handle to another user fails 409.
    conflict = client.patch(
        f"/api/v1/admin/users/{u2.id}",
        headers=headers,
        json={"bluesky_handle": "u1.bsky.social"},
    )
    assert conflict.status_code == 409
    assert conflict.json()["detail"]["code"] == "bluesky_handle_conflict"

    # Clearing removes both handle and DID.
    cleared = client.patch(
        f"/api/v1/admin/users/{u1.id}",
        headers=headers,
        json={"bluesky_handle": None},
    )
    assert cleared.status_code == 200
    assert cleared.json()["bluesky_handle"] is None
    assert cleared.json()["bluesky_did"] is None


def test_paste_bluesky_post_and_did_reimport(db: Session) -> None:
    owner = _make_user(
        db,
        username="bsky_analyst",
        email="bsky_analyst@example.com",
        bluesky_handle="oldhandle.bsky.social",
        bluesky_did="did:plc:analystdid",
    )
    unlinked = _make_user(db, username="unlinked_bsky", email="unlinked_bsky@example.com")

    with pytest.raises(detection.NotYourPost):
        detection.import_pasted_post(
            db,
            owner=unlinked,
            url="https://bsky.app/profile/newhandle.example/post/3kpaste1",
        )

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/xrpc/com.atproto.identity.resolveHandle":
            if request.url.params.get("handle") == "newhandle.example":
                return httpx.Response(200, json={"did": "did:plc:analystdid"})
            if request.url.params.get("handle") == "stranger.bsky.social":
                return httpx.Response(200, json={"did": "did:plc:stranger"})
        if request.url.path == "/xrpc/app.bsky.feed.getPostThread":
            uri = request.url.params.get("uri") or ""
            if "did:plc:stranger" in uri:
                return httpx.Response(
                    200,
                    json=_bsky_thread_payload(
                        did="did:plc:stranger",
                        handle="stranger.bsky.social",
                        rkey="3kstranger",
                        text="48.1234, 37.5678",
                    ),
                )
            return httpx.Response(
                200,
                json=_bsky_thread_payload(
                    did="did:plc:analystdid",
                    handle="newhandle.example",
                    rkey="3kpaste1",
                    text="Depot strike 48.123456, 37.654321",
                ),
            )
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(_handler)) as mock_client:
        # Stranger's post is rejected.
        with pytest.raises(detection.NotYourPost):
            detection.import_pasted_post(
                db,
                owner=owner,
                url="https://bsky.app/profile/stranger.bsky.social/post/3kstranger",
                client=mock_client,
            )

        # Own post matches via immutable DID even after handle rename on Bluesky.
        outcome = detection.import_pasted_post(
            db,
            owner=owner,
            url="https://bsky.app/profile/newhandle.example/post/3kpaste1",
            client=mock_client,
        )
        assert len(outcome.created) == 1
        event = db.get(Event, outcome.created[0])
        assert event is not None
        assert event.origin == ORIGIN_BLUESKY_BOT
        assert event.detection is not None
        assert (
            event.detection.from_url == "https://bsky.app/profile/newhandle.example/post/3kpaste1"
        )
        assert event.detection.thread_post_uris == [
            "at://did:plc:analystdid/app.bsky.feed.post/3kpaste1"
        ]

        # Re-pasting the identical post deduplicates via thread_post_uris.
        second = detection.import_pasted_post(
            db,
            owner=owner,
            url="https://bsky.app/profile/newhandle.example/post/3kpaste1",
            client=mock_client,
        )
        assert second.created == []
        assert second.skipped == [event.id]


def test_bluesky_bot_poll_drain_and_reply(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "bluesky_bot_handle", "bot.vidit.example")
    monkeypatch.setattr(settings, "bluesky_bot_app_password", "app-pass-1234")
    monkeypatch.setattr(settings, "bluesky_pds_url", "https://bsky.social")
    monkeypatch.setattr(settings, "frontend_url", "https://vidit.example")

    owner = _make_user(
        db,
        username="bsky_bot_owner",
        email="bsky_bot_owner@example.com",
        bluesky_handle="mapper.bsky.social",
        bluesky_did="did:plc:mapper1",
    )

    posted_replies: list[dict] = []

    def _pds_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/xrpc/com.atproto.server.createSession":
            return httpx.Response(
                200,
                json={
                    "did": "did:plc:viditbot",
                    "handle": "bot.vidit.example",
                    "accessJwt": "jwt-1",
                    "refreshJwt": "ref-1",
                },
            )
        if request.url.path == "/xrpc/app.bsky.notification.listNotifications":
            return httpx.Response(
                200,
                json={
                    "notifications": [
                        {
                            "uri": "at://did:plc:mapper1/app.bsky.feed.post/3km1",
                            "cid": "bafym1",
                            "reason": "mention",
                            "indexedAt": "2026-12-10T15:00:00.000Z",
                            "author": {"did": "did:plc:mapper1", "handle": "mapper.bsky.social"},
                            "record": {
                                "text": "@bot.vidit.example Vehicle hit 47.901234, 37.801234",
                            },
                        },
                        {
                            "uri": "at://did:plc:unlinked/app.bsky.feed.post/3km2",
                            "cid": "bafym2",
                            "reason": "mention",
                            "indexedAt": "2026-12-10T15:01:00.000Z",
                            "author": {"did": "did:plc:unlinked", "handle": "stranger.bsky.social"},
                            "record": {"text": "@bot.vidit.example 47.1111, 37.2222"},
                        },
                    ]
                },
            )
        if request.url.path == "/xrpc/com.atproto.repo.createRecord":
            posted_replies.append(json.loads(request.content))
            return httpx.Response(
                200,
                json={
                    "uri": f"at://did:plc:viditbot/app.bsky.feed.post/3krep{len(posted_replies)}",
                    "cid": "bafyrep",
                },
            )
        return httpx.Response(404)

    def _public_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/xrpc/app.bsky.feed.getPostThread":
            uri = request.url.params.get("uri") or ""
            if "3km1" in uri:
                return httpx.Response(
                    200,
                    json=_bsky_thread_payload(
                        did="did:plc:mapper1",
                        handle="mapper.bsky.social",
                        rkey="3km1",
                        text="@bot.vidit.example Vehicle hit 47.901234, 37.801234",
                    ),
                )
            return httpx.Response(
                200,
                json=_bsky_thread_payload(
                    did="did:plc:unlinked",
                    handle="stranger.bsky.social",
                    rkey="3km2",
                    text="@bot.vidit.example 47.1111, 37.2222",
                ),
            )
        return httpx.Response(404)

    with (
        httpx.Client(transport=httpx.MockTransport(_pds_handler)) as pds_client,
        httpx.Client(transport=httpx.MockTransport(_public_handler)) as public_client,
    ):
        poll = bluesky_bot.poll_mentions(db, pds_client=pds_client)
        assert poll.mentions_seen == 2
        assert poll.queued == 2
        cursor = db.get(BlueskyBotCursor, 1)
        assert cursor is not None and cursor.newest_indexed_at is not None

        drain = bluesky_bot.drain_mentions(db, public_client=public_client, pds_client=pds_client)
        assert drain.mentions_processed == 2
        assert drain.created_event_count == 1
        assert drain.replies_posted == 1
        assert drain.outcomes["created"] == 1
        assert drain.outcomes["no_account"] == 1

    assert len(posted_replies) == 1
    reply_record = posted_replies[0]["record"]
    assert reply_record["text"].startswith("✅ 1 draft saved")
    assert "https://vidit.example/events/" in reply_record["text"]
    assert len(reply_record["facets"]) == 1

    rows = db.query(BlueskyBotMention).order_by(BlueskyBotMention.created_at).all()
    assert len(rows) == 2
    by_uri = {row.mention_uri: row for row in rows}
    assert by_uri["at://did:plc:mapper1/app.bsky.feed.post/3km1"].outcome == "created"
    assert by_uri["at://did:plc:mapper1/app.bsky.feed.post/3km1"].reply_uri is not None
    assert by_uri["at://did:plc:unlinked/app.bsky.feed.post/3km2"].outcome == "no_account"
    assert by_uri["at://did:plc:unlinked/app.bsky.feed.post/3km2"].reply_uri is None

    events = db.query(Event).filter(Event.owner_id == owner.id).all()
    assert len(events) == 1
    assert events[0].origin == ORIGIN_BLUESKY_BOT
    assert events[0].title == "Vehicle hit 47.901234, 37.801234"


def test_admin_invite_code_binds_bluesky_handle_and_did(
    client: TestClient,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    headers = login_as(client, admin_user)
    monkeypatch.setattr(
        "app.services.invite_codes.resolve_handle_best_effort",
        lambda handle: "did:plc:invitee1" if handle == "newanalyst.bsky.social" else None,
    )
    resp = client.post(
        "/api/v1/admin/invite-codes",
        headers=headers,
        json={"bluesky_handle": "@NewAnalyst.Bsky.Social"},
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["bluesky_handle"] == "newanalyst.bsky.social"
    assert body["bluesky_did"] == "did:plc:invitee1"


def test_bluesky_compose_already_published_reply_formats_and_fits_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "frontend_url", "https://vidit.example")
    event_id = str(uuid.uuid4())
    single = bluesky_bot.compose_already_published_reply(event_id, count=1)
    assert single == f"✅ Already published on Vidit\nhttps://vidit.example/events/{event_id}"
    assert len(single) <= bluesky_bot.BLUESKY_REPLY_MAX_LEN

    plural = bluesky_bot.compose_already_published_reply(event_id, count=3)
    assert plural == (
        f"✅ 3 events already published on Vidit\nhttps://vidit.example/events/{event_id}"
    )
    assert len(plural) <= bluesky_bot.BLUESKY_REPLY_MAX_LEN


@pytest.mark.parametrize("kind", ["published", "closed", "deleted"])
def test_bluesky_bot_skipped_detection_replies_only_when_published(
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
) -> None:
    monkeypatch.setattr(settings, "bluesky_bot_handle", "bot.vidit.example")
    monkeypatch.setattr(settings, "bluesky_bot_app_password", "app-pass-1234")
    monkeypatch.setattr(settings, "bluesky_pds_url", "https://bsky.social")
    monkeypatch.setattr(settings, "frontend_url", "https://vidit.example")

    owner = _make_user(
        db,
        username=f"bsky_pub_{kind}",
        email=f"bsky_pub_{kind}@example.com",
        bluesky_handle=f"mapper-{kind}.bsky.social",
        bluesky_did=f"did:plc:mapper-{kind}",
    )
    post_url = f"https://bsky.app/profile/mapper-{kind}.bsky.social/post/3kpub1"
    post_uri = f"at://did:plc:mapper-{kind}/app.bsky.feed.post/3kpub1"
    event = make_event(
        db,
        author=owner,
        lat=47.901234,
        lng=37.801234,
        status=STATUS_CLOSED if kind == "closed" else STATUS_GEOLOCATED,
        version_no=1,
        deleted=kind == "deleted",
        source_url=None,
    )
    db.add(
        EventDetection(
            event_id=event.id,
            from_url=post_url,
            thread_post_uris=[post_uri],
        )
    )
    db.commit()

    posted_replies: list[dict] = []

    def _pds_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/xrpc/com.atproto.server.createSession":
            return httpx.Response(
                200,
                json={
                    "did": "did:plc:viditbot",
                    "handle": "bot.vidit.example",
                    "accessJwt": "jwt-1",
                    "refreshJwt": "ref-1",
                },
            )
        if request.url.path == "/xrpc/app.bsky.notification.listNotifications":
            return httpx.Response(
                200,
                json={
                    "notifications": [
                        {
                            "uri": f"at://did:plc:mapper-{kind}/app.bsky.feed.post/3kpub1",
                            "cid": "bafypub1",
                            "reason": "mention",
                            "indexedAt": "2026-12-10T16:00:00.000Z",
                            "author": {
                                "did": f"did:plc:mapper-{kind}",
                                "handle": f"mapper-{kind}.bsky.social",
                            },
                            "record": {
                                "text": "@bot.vidit.example Vehicle hit 47.901234, 37.801234",
                            },
                        }
                    ]
                },
            )
        if request.url.path == "/xrpc/com.atproto.repo.createRecord":
            posted_replies.append(json.loads(request.content))
            return httpx.Response(
                200,
                json={
                    "uri": "at://did:plc:viditbot/app.bsky.feed.post/3kreppub",
                    "cid": "bafyreppub",
                },
            )
        return httpx.Response(404)

    def _public_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/xrpc/app.bsky.feed.getPostThread":
            return httpx.Response(
                200,
                json=_bsky_thread_payload(
                    did=f"did:plc:mapper-{kind}",
                    handle=f"mapper-{kind}.bsky.social",
                    rkey="3kpub1",
                    text="@bot.vidit.example Vehicle hit 47.901234, 37.801234",
                ),
            )
        return httpx.Response(404)

    try:
        with (
            httpx.Client(transport=httpx.MockTransport(_pds_handler)) as pds_client,
            httpx.Client(transport=httpx.MockTransport(_public_handler)) as public_client,
        ):
            db.query(BlueskyBotCursor).delete()
            db.commit()
            bluesky_bot.poll_mentions(db, pds_client=pds_client)
            drain = bluesky_bot.drain_mentions(
                db, public_client=public_client, pds_client=pds_client
            )

        assert drain.created_event_count == 0
        assert drain.outcomes["skipped"] == 1
        row = (
            db.query(BlueskyBotMention)
            .filter_by(mention_uri=f"at://did:plc:mapper-{kind}/app.bsky.feed.post/3kpub1")
            .one()
        )
        assert row.outcome == "skipped"
        if kind == "published":
            assert drain.replies_posted == 1
            assert row.reply_uri == "at://did:plc:viditbot/app.bsky.feed.post/3kreppub"
            assert len(posted_replies) == 1
            assert posted_replies[0]["record"]["text"] == (
                f"✅ Already published on Vidit\nhttps://vidit.example/events/{event.id}"
            )
        else:
            assert drain.replies_posted == 0
            assert row.reply_uri is None
            assert posted_replies == []
    finally:
        db.query(BlueskyBotMention).filter(BlueskyBotMention.mention_uri == post_uri).delete(
            synchronize_session=False
        )
        db.query(BlueskyBotCursor).delete()
        db.commit()

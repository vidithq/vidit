"""Unit tests for AT Protocol URLs, public thread reads, facet expansion, chasing, and PDS calls."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import httpx
import pytest

from app.config import settings
from app.services import bluesky_api
from app.services.tweet_ingest import (
    acquire_bluesky_thread,
    chase_post,
    is_bluesky_post_url,
    is_importable_link,
    is_trusted_media_url,
    resolve_threads,
)
from app.services.tweet_ingest.bluesky import post_view_to_record
from app.services.tweet_ingest.errors import TweetNotAccessible
from app.services.tweet_ingest.extract import is_mentions_only, strip_bot_tag
from app.services.tweet_ingest.urls import parse_bluesky_post_url


@pytest.fixture(autouse=True)
def _clear_bluesky_caches() -> None:
    bluesky_api._cache_clear()


def _post_view(
    *,
    did: str = "did:plc:analyst123",
    handle: str = "analyst.bsky.social",
    rkey: str = "3kpost1",
    text: str = "Strike geolocated at 48.012345, 37.802411",
    created_at: str = "2026-12-01T12:00:00.000Z",
    facets: list[dict] | None = None,
    embed: dict | None = None,
    record_embed: dict | None = None,
    reply_parent_uri: str | None = None,
) -> dict:
    record: dict = {
        "$type": "app.bsky.feed.post",
        "text": text,
        "createdAt": created_at,
    }
    if facets is not None:
        record["facets"] = facets
    if record_embed is not None:
        record["embed"] = record_embed
    if reply_parent_uri is not None:
        record["reply"] = {
            "root": {"uri": reply_parent_uri, "cid": "bafyroot"},
            "parent": {"uri": reply_parent_uri, "cid": "bafyparent"},
        }
    view: dict = {
        "uri": f"at://{did}/app.bsky.feed.post/{rkey}",
        "cid": f"bafy{rkey}",
        "author": {"did": did, "handle": handle},
        "record": record,
        "indexedAt": created_at,
    }
    if embed is not None:
        view["embed"] = embed
    return view


def test_bluesky_url_parsing_and_media_trust() -> None:
    assert parse_bluesky_post_url("https://bsky.app/profile/Alice.Bsky.Social/post/3kabc123") == (
        "alice.bsky.social",
        "3kabc123",
    )
    assert parse_bluesky_post_url("https://bsky.app/profile/did:plc:abc123/post/3kabc123/") == (
        "did:plc:abc123",
        "3kabc123",
    )
    assert parse_bluesky_post_url("https://bsky.app/profile/alice.bsky.social") is None
    assert parse_bluesky_post_url("https://evilbsky.app/profile/a.b/post/123") is None
    assert is_bluesky_post_url("https://bsky.app/profile/vidit.example/post/3kxyz")
    assert is_importable_link("https://bsky.app/profile/vidit.example/post/3kxyz")

    assert is_trusted_media_url("https://cdn.bsky.app/img/feed_fullsize/plain/did:plc:x/bafk@jpeg")
    assert is_trusted_media_url(
        "https://puffball.us-east.host.bsky.network/xrpc/com.atproto.sync.getBlob?did=did:plc:x&cid=bafk"
    )
    assert is_trusted_media_url(
        "https://bsky.social/xrpc/com.atproto.sync.getBlob?did=did:plc:x&cid=bafk"
    )
    assert not is_trusted_media_url("https://bsky.social/other/path")
    assert not is_trusted_media_url(
        "https://evil.example.com/xrpc/com.atproto.sync.getBlob?did=did:plc:x&cid=bafk"
    )
    assert not is_trusted_media_url("http://cdn.bsky.app/img/feed_fullsize/plain/did:plc:x/bafk")


def test_domain_handle_mentions_and_bot_tag_strip() -> None:
    assert is_mentions_only("@bot.vidit.example")
    assert is_mentions_only("@alice.bsky.social @bot.vidit.example")
    assert not is_mentions_only(".@bot.vidit.example")
    assert not is_mentions_only("@bot.vidit.example 48.0123, 37.8024")
    assert (
        strip_bot_tag("@bot.vidit.example 48.0123, 37.8024", "bot.vidit.example")
        == "48.0123, 37.8024"
    )


def test_facet_expansion_images_video_and_quote() -> None:
    text = "Geolocated here maps.google.com/maps/@48.01... via source"
    truncated = "maps.google.com/maps/@48.01..."
    full_maps = "https://www.google.com/maps/@48.012345,37.802411,15z"
    byte_start = len(text[: text.index(truncated)].encode("utf-8"))
    byte_end = byte_start + len(truncated.encode("utf-8"))

    quoted_view = {
        "$type": "app.bsky.embed.record#viewRecord",
        "uri": "at://did:plc:source999/app.bsky.feed.post/3ksrc1",
        "cid": "bafysrc1",
        "author": {"did": "did:plc:source999", "handle": "footage.bsky.social"},
        "value": {
            "$type": "app.bsky.feed.post",
            "text": "Raw footage",
            "createdAt": "2026-12-01T10:00:00.000Z",
        },
        "embeds": [
            {
                "$type": "app.bsky.embed.video#view",
                "cid": "bafkvid1",
                "playlist": "https://video.bsky.app/watch/did:plc:source999/bafkvid1/playlist.m3u8",
            }
        ],
    }

    post = _post_view(
        text=text,
        facets=[
            {
                "index": {"byteStart": byte_start, "byteEnd": byte_end},
                "features": [{"$type": "app.bsky.richtext.facet#link", "uri": full_maps}],
            }
        ],
        embed={
            "$type": "app.bsky.embed.recordWithMedia#view",
            "media": {
                "$type": "app.bsky.embed.images#view",
                "images": [
                    {
                        "fullsize": "https://cdn.bsky.app/img/feed_fullsize/plain/did:plc:analyst123/bafkimg1@jpeg",
                        "alt": "satellite match",
                    }
                ],
            },
            "record": {"record": quoted_view},
        },
    )

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "plc.directory" and request.url.path == "/did:plc:source999":
            return httpx.Response(
                200,
                json={
                    "id": "did:plc:source999",
                    "service": [
                        {
                            "id": "#atproto_pds",
                            "type": "AtprotoPersonalDataServer",
                            "serviceEndpoint": "https://morel.us-east.host.bsky.network",
                        }
                    ],
                },
            )
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(_handler)) as client:
        record = post_view_to_record(post, client=client)

    assert record.permalink == "https://bsky.app/profile/analyst.bsky.social/post/3kpost1"
    assert record.post_uri == "at://did:plc:analyst123/app.bsky.feed.post/3kpost1"
    assert record.author_did == "did:plc:analyst123"
    assert len(record.media) == 1 and record.media[0].kind == "image"
    assert record.quoted is not None
    assert record.quoted.url == "https://bsky.app/profile/footage.bsky.social/post/3ksrc1"
    assert len(record.quoted.media) == 1
    assert record.quoted.media[0].kind == "video"
    assert record.quoted.media[0].remote_url == (
        "https://morel.us-east.host.bsky.network/xrpc/com.atproto.sync.getBlob"
        "?did=did%3Aplc%3Asource999&cid=bafkvid1"
    )

    resolution = resolve_threads([[record]])
    assert len(resolution.detections) == 1
    det = resolution.detections[0]
    assert det.coordinate.lat == pytest.approx(48.012345)
    assert det.coordinate.lng == pytest.approx(37.802411)
    assert det.source_url == "https://bsky.app/profile/footage.bsky.social/post/3ksrc1"
    assert det.detected_from_url == "https://bsky.app/profile/analyst.bsky.social/post/3kpost1"
    assert det.thread_post_uris == ("at://did:plc:analyst123/app.bsky.feed.post/3kpost1",)
    assert len(det.source_media) == 1 and det.source_media[0].kind == "video"
    assert len(det.proof_media) == 1 and det.proof_media[0].kind == "image"


def test_bare_tag_climb_and_bot_handle_strip(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "bluesky_bot_handle", "bot.vidit.example")
    parent_post = _post_view(
        rkey="3kparent",
        text="Bridge hit at 48.501234, 35.123456",
    )
    mention_post = _post_view(
        rkey="3kmention",
        text="@bot.vidit.example",
        reply_parent_uri=parent_post["uri"],
    )

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/xrpc/com.atproto.identity.resolveHandle":
            return httpx.Response(200, json={"did": "did:plc:analyst123"})
        if request.url.path == "/xrpc/app.bsky.feed.getPostThread":
            return httpx.Response(
                200,
                json={
                    "thread": {
                        "$type": "app.bsky.feed.defs#threadViewPost",
                        "post": mention_post,
                        "parent": {
                            "$type": "app.bsky.feed.defs#threadViewPost",
                            "post": parent_post,
                        },
                    }
                },
            )
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(_handler)) as client:
        acquired = acquire_bluesky_thread("analyst.bsky.social", "3kmention", client=client)

    resolution = acquired.resolve()
    assert len(resolution.detections) == 1
    det = resolution.detections[0]
    assert det.title == "Bridge hit at 48.501234, 35.123456"
    assert "@bot.vidit.example" not in det.proof_text
    assert det.thread_post_uris == (parent_post["uri"], mention_post["uri"])


def test_chase_bluesky_post_and_not_found() -> None:
    target = "https://bsky.app/profile/reporter.bsky.social/post/3krep1"
    rep_post = _post_view(
        did="did:plc:reporter",
        handle="reporter.bsky.social",
        rkey="3krep1",
        text="Smoke rising",
        embed={
            "$type": "app.bsky.embed.images#view",
            "images": [
                {
                    "fullsize": "https://cdn.bsky.app/img/feed_fullsize/plain/did:plc:reporter/bafk1@jpeg"
                }
            ],
        },
    )

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/xrpc/com.atproto.identity.resolveHandle":
            if request.url.params.get("handle") == "reporter.bsky.social":
                return httpx.Response(200, json={"did": "did:plc:reporter"})
            return httpx.Response(400, json={"error": "InvalidRequest"})
        if request.url.path == "/xrpc/app.bsky.feed.getPostThread":
            if "3krep1" in (request.url.params.get("uri") or ""):
                return httpx.Response(200, json={"thread": {"post": rep_post}})
            return httpx.Response(
                200, json={"thread": {"$type": "app.bsky.feed.defs#notFoundPost"}}
            )
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(_handler)) as client:
        ok = chase_post(target, client=client)
        assert ok.outcome == "chased"
        assert ok.post is not None
        assert ok.post.posted_at == "2026-12-01T12:00:00.000Z"
        assert len(ok.post.media) == 1

        gone = chase_post(
            "https://bsky.app/profile/reporter.bsky.social/post/3kgone", client=client
        )
        assert gone.outcome == "not_accessible"

        with pytest.raises(TweetNotAccessible):
            acquire_bluesky_thread("unknown.bsky.social", "3k1", client=client)


def test_pds_session_mentions_and_reply_facets() -> None:
    reply_text = "✅ 1 detection saved\n⚠ No footage link in the post. Add one at review\nhttps://vidit.example/events/abc"
    facets = bluesky_api.build_link_facets(reply_text)
    assert len(facets) == 1
    byte_slice = reply_text.encode("utf-8")[
        facets[0]["index"]["byteStart"] : facets[0]["index"]["byteEnd"]
    ]
    assert byte_slice.decode("utf-8") == "https://vidit.example/events/abc"
    assert facets[0]["features"][0]["uri"] == "https://vidit.example/events/abc"

    captured_reply: dict = {}

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/xrpc/com.atproto.server.createSession":
            return httpx.Response(
                200,
                json={
                    "did": "did:plc:botdid",
                    "handle": "bot.vidit.example",
                    "accessJwt": "acc-1",
                    "refreshJwt": "ref-1",
                },
            )
        if request.url.path == "/xrpc/app.bsky.notification.listNotifications":
            return httpx.Response(
                200,
                json={
                    "notifications": [
                        {
                            "uri": "at://did:plc:u1/app.bsky.feed.post/3knew",
                            "cid": "bafynew",
                            "reason": "mention",
                            "indexedAt": "2026-12-10T12:05:00.000Z",
                            "author": {"did": "did:plc:u1", "handle": "u1.bsky.social"},
                            "record": {
                                "text": "@bot.vidit.example 48.123, 37.456",
                                "reply": {
                                    "root": {
                                        "uri": "at://did:plc:u1/app.bsky.feed.post/3kroot",
                                        "cid": "bafyroot",
                                    },
                                    "parent": {
                                        "uri": "at://did:plc:u1/app.bsky.feed.post/3kroot",
                                        "cid": "bafyroot",
                                    },
                                },
                            },
                        },
                        {
                            "uri": "at://did:plc:u1/app.bsky.feed.post/3kold",
                            "cid": "bafyold",
                            "reason": "mention",
                            "indexedAt": "2026-12-10T11:55:00.000Z",
                            "author": {"did": "did:plc:u1", "handle": "u1.bsky.social"},
                            "record": {"text": "@bot.vidit.example 48.000, 37.000"},
                        },
                    ]
                },
            )
        if request.url.path == "/xrpc/com.atproto.repo.createRecord":
            captured_reply.update(json.loads(request.content))
            return httpx.Response(
                200, json={"uri": "at://did:plc:botdid/app.bsky.feed.post/3kreply1", "cid": "bafyr"}
            )
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(_handler)) as client:
        session = bluesky_api.create_session(
            identifier="bot.vidit.example", app_password="abcd-efgh-ijkl-mnop", client=client
        )
        assert session.did == "did:plc:botdid"

        mentions = bluesky_api.fetch_mentions(
            session,
            since_indexed_at=datetime(2026, 12, 10, 12, 0, tzinfo=UTC),
            client=client,
        )
        assert len(mentions) == 1
        assert mentions[0].uri == "at://did:plc:u1/app.bsky.feed.post/3knew"
        assert mentions[0].root_uri == "at://did:plc:u1/app.bsky.feed.post/3kroot"
        assert mentions[0].in_reply_to_did == "did:plc:u1"

        reply_uri = bluesky_api.post_reply(
            session,
            text=reply_text,
            parent_uri=mentions[0].uri,
            parent_cid=mentions[0].cid,
            root_uri=mentions[0].root_uri,
            root_cid=mentions[0].root_cid,
            client=client,
        )
        assert reply_uri == "at://did:plc:botdid/app.bsky.feed.post/3kreply1"
        assert captured_reply["record"]["facets"][0]["features"][0]["uri"] == (
            "https://vidit.example/events/abc"
        )

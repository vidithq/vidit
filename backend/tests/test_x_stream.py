"""Tests for the X API v2 filtered stream: rule packing, viral guard, sync, and reconnect."""

from __future__ import annotations

import json
import logging
import threading
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.config import settings
from app.models.bot_mention import BotCatchUpCursor, BotMention
from app.services import bot, x_stream
from app.services.tweet_ingest import x_post
from app.services.x_api import RECENT_SEARCH_QUERY_MAX_LEN, StreamRule
from tests._fixtures import BOT_USER_ID, bot_settings, clear_bot_state


@pytest.fixture(autouse=True)
def _stream_settings(monkeypatch):
    bot_settings(monkeypatch)
    x_post._cache_clear()
    yield
    x_post._cache_clear()


# ── Pure rule builders ────────────────────────────────────────────────────


def test_build_linked_rules_normalizes_excludes_bot_and_packs_within_cap():
    handles = [f"user{i:03d}" for i in range(15)] + ["ViditBot", "@USER000", "bad handle!"]
    rules = x_stream.build_linked_rules("viditbot", handles, max_len=120)

    assert len(rules) > 1
    for rule in rules:
        assert len(rule) <= 120
        assert rule.startswith("@viditbot -is:retweet (")
        assert rule.endswith(")")
        assert "from:viditbot" not in rule
        assert "bad handle" not in rule
    joined = " ".join(rules)
    for i in range(15):
        assert f"from:user{i:03d}" in joined


def test_build_public_rule_adds_mutes_and_fails_safe_on_overflow():
    base = x_stream.build_public_rule("viditbot")
    assert base == "@viditbot -is:retweet -from:viditbot -to:viditbot"

    with_mutes = x_stream.build_public_rule("viditbot", ["111", "222", "111", "not-numeric"])
    assert with_mutes == (
        "@viditbot -is:retweet -from:viditbot -to:viditbot "
        "-conversation_id:111 -conversation_id:222"
    )

    assert x_stream.build_public_rule("viditbot", ["111"], paused=True) is None
    # Active mutes that exceed max_len pause public delivery instead of dropping mutes.
    assert x_stream.build_public_rule("viditbot", ["1" * 19, "2" * 19], max_len=90) is None


# ── ViralGuard ────────────────────────────────────────────────────────────


def test_viral_guard_mutes_conversation_and_expires():
    guard = x_stream.ViralGuard(
        conv_threshold=3,
        conv_window=timedelta(minutes=10),
        conv_ttl=timedelta(hours=24),
        global_threshold=50,
    )
    t0 = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)

    assert not guard.record_public_mention("9001", t0)
    assert not guard.record_public_mention("9001", t0 + timedelta(minutes=1))
    assert guard.record_public_mention("9001", t0 + timedelta(minutes=2))
    assert guard.active_muted_conversations(t0 + timedelta(minutes=3)) == ["9001"]

    # Already muted: further hits in the same conversation do not re-trigger sync.
    assert not guard.record_public_mention("9001", t0 + timedelta(minutes=4))

    # After TTL: mute expires and signals rule sync.
    assert guard.prune_expired(t0 + timedelta(hours=24, minutes=3))
    assert guard.active_muted_conversations(t0 + timedelta(hours=24, minutes=3)) == []


def test_viral_guard_pauses_public_rule_on_global_spike():
    guard = x_stream.ViralGuard(
        conv_threshold=10,
        global_threshold=4,
        global_window=timedelta(minutes=15),
        pause_ttl=timedelta(hours=1),
    )
    t0 = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)

    for i in range(3):
        assert not guard.record_public_mention(str(1000 + i), t0 + timedelta(seconds=i))
    assert guard.record_public_mention("1003", t0 + timedelta(seconds=3))
    assert guard.is_public_paused(t0 + timedelta(minutes=5))
    assert guard.prune_expired(t0 + timedelta(hours=1, seconds=4))
    assert not guard.is_public_paused(t0 + timedelta(hours=1, seconds=4))


def test_viral_guard_hydrates_existing_mutes_from_x_rules():
    guard = x_stream.ViralGuard()
    now = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
    existing = [
        StreamRule(
            id="r1",
            value="@viditbot -is:retweet -from:viditbot -to:viditbot -conversation_id:55555",
            tag=x_stream.PUBLIC_RULE_TAG,
        ),
        StreamRule(
            id="r2",
            value="@viditbot -is:retweet (from:alice)",
            tag=x_stream.LINKED_RULE_TAG,
        ),
    ]
    guard.hydrate_from_rules(existing, now)
    assert guard.active_muted_conversations(now) == ["55555"]


# ── Rule reconciliation ───────────────────────────────────────────────────


def test_sync_rules_reconciles_diff_and_preserves_hydrated_mutes(db, make_user):
    handle = f"str{uuid.uuid4().hex[:8]}"
    make_user("stream_analyst", x_handle=handle)

    existing_rules = [
        {
            "id": "old-public",
            "value": "@viditbot -is:retweet -from:viditbot -to:viditbot -conversation_id:77777",
            "tag": x_stream.PUBLIC_RULE_TAG,
        },
        {
            "id": "stale-linked",
            "value": "@viditbot -is:retweet (from:ghost)",
            "tag": x_stream.LINKED_RULE_TAG,
        },
    ]
    requests_made: list[tuple[str, dict | None]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content) if req.content else None
        requests_made.append((req.method, body))
        if req.method == "GET":
            return httpx.Response(200, json={"data": existing_rules})
        if body and "delete" in body:
            return httpx.Response(200, json={"meta": {"summary": {"deleted": 1}}})
        added = [
            {"id": f"new-{i}", "value": item["value"], "tag": item["tag"]}
            for i, item in enumerate(body["add"])
        ]
        return httpx.Response(201, json={"data": added})

    guard = x_stream.ViralGuard()
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        synced = x_stream.sync_rules(db, guard=guard, hydrate=True, client=client)

    # Hydrated mute stayed on old-public, so only stale-linked was deleted and new linked added.
    assert [m for m, _ in requests_made] == ["GET", "POST", "POST"]
    assert requests_made[1][1] == {"delete": {"ids": ["stale-linked"]}}
    added_values = [item["value"] for item in requests_made[2][1]["add"]]
    assert any(f"from:{handle}" in value for value in added_values)
    assert any(rule.id == "old-public" for rule in synced)


# ── Stream event handling and cache priming ───────────────────────────────


def test_handle_stream_line_enqueues_primes_cache_and_tracks_public_guard(db, make_user):
    linked_handle = f"lnk{uuid.uuid4().hex[:8]}"
    make_user("linked_stream", x_handle=linked_handle)
    tweet_id = "9200000000000000001"
    public_id = "9200000000000000002"
    guard = x_stream.ViralGuard(conv_threshold=1)

    linked_event = {
        "data": {
            "id": tweet_id,
            "author_id": "u1",
            "text": "@viditbot 48.100000, 37.200000",
            "created_at": "2026-12-24T00:00:00.000Z",
            "conversation_id": "9200000000000000001",
        },
        "includes": {"users": [{"id": "u1", "username": linked_handle}]},
        "matching_rules": [{"id": "r1", "tag": x_stream.LINKED_RULE_TAG}],
    }
    public_event = {
        "data": {
            "id": public_id,
            "author_id": "u2",
            "text": "@viditbot viral reply",
            "created_at": "2026-12-24T00:01:00.000Z",
            "conversation_id": "8888888888888888888",
        },
        "includes": {"users": [{"id": "u2", "username": "random_stranger"}]},
        "matching_rules": [{"id": "r2", "tag": x_stream.PUBLIC_RULE_TAG}],
    }

    try:
        queued, should_sync = x_stream.handle_stream_line(
            json.dumps(linked_event), db=db, guard=guard
        )
        assert (queued, should_sync) == (True, False)
        # Cache was primed: fetch_post answers with zero network calls.
        cached = x_post.fetch_post(
            tweet_id,
            client=httpx.Client(
                transport=httpx.MockTransport(lambda _req: (_ for _ in ()).throw(AssertionError()))
            ),
        )
        assert cached.post_id == tweet_id
        assert cached.author == linked_handle

        # Public mention trips the 1-mention threshold and asks for a rule sync.
        queued2, should_sync2 = x_stream.handle_stream_line(
            json.dumps(public_event), db=db, guard=guard
        )
        assert (queued2, should_sync2) == (True, True)
        assert "8888888888888888888" in guard.active_muted_conversations(datetime.now(UTC))
    finally:
        clear_bot_state({tweet_id: {}, public_id: {}}, unfinished=True)


def test_catch_up_uses_recent_search_for_linked_handles_when_stream_enabled(
    db, make_user, monkeypatch, caplog
):
    handle = f"cat{uuid.uuid4().hex[:8]}"
    make_user("catchup_analyst", x_handle=handle)
    monkeypatch.setattr(settings, "x_stream_enabled", True)
    mention_id = "9200000000000000010"
    seen_urls: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen_urls.append(str(req.url))
        assert "/2/tweets/search/recent" in str(req.url)
        assert "/mentions" not in str(req.url)
        assert f"from:{handle}" in req.url.params["query"]
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "id": mention_id,
                        "author_id": "u1",
                        "text": "@viditbot 48.0, 37.0",
                        "conversation_id": mention_id,
                    }
                ],
                "includes": {"users": [{"id": "u1", "username": handle}]},
                "meta": {},
            },
        )

    try:
        with httpx.Client(transport=httpx.MockTransport(handler)) as read:
            outcome = bot.catch_up(db, x_read_client=read)
        assert (outcome.mentions_seen, outcome.queued) == (1, 1)
        assert len(seen_urls) >= 1
        assert (
            db.query(BotMention).filter(BotMention.mention_post_id == int(mention_id)).count() == 1
        )
    finally:
        clear_bot_state({mention_id: {}}, unfinished=True)


def test_run_stream_loop_syncs_on_viral_trip_and_catches_up_on_reconnect(db, make_user):
    handle = f"lop{uuid.uuid4().hex[:8]}"
    make_user("loop_analyst", x_handle=handle)
    stop = threading.Event()
    guard = x_stream.ViralGuard(conv_threshold=1)

    viral_id = "9200000000000000020"
    stream_calls = {"count": 0}
    sync_calls: list[str] = []
    search_calls: list[str] = []

    viral_line = json.dumps(
        {
            "data": {
                "id": viral_id,
                "author_id": "u9",
                "text": "@viditbot buzz",
                "conversation_id": "7777777777777777777",
            },
            "includes": {"users": [{"id": "u9", "username": "stranger"}]},
            "matching_rules": [{"id": "pub", "tag": x_stream.PUBLIC_RULE_TAG}],
        }
    )

    def stream_handler(_req: httpx.Request) -> httpx.Response:
        stream_calls["count"] += 1
        if stream_calls["count"] == 1:
            return httpx.Response(200, content=f"{viral_line}\n".encode())
        stop.set()
        return httpx.Response(200, content=b"\n")

    def control_handler(req: httpx.Request) -> httpx.Response:
        if "/stream/rules" in str(req.url):
            sync_calls.append(req.method)
            if req.method == "GET":
                return httpx.Response(200, json={"data": []})
            body = json.loads(req.content)
            if "add" in body:
                return httpx.Response(
                    201,
                    json={
                        "data": [
                            {"id": f"r{i}", "value": r["value"], "tag": r["tag"]}
                            for i, r in enumerate(body["add"])
                        ]
                    },
                )
            return httpx.Response(200, json={"meta": {}})
        search_calls.append(str(req.url))
        return httpx.Response(200, json={"meta": {}})

    # Use a non-closing session wrapper so the test transaction stays readable.
    class _NoCloseSession:
        def __getattr__(self, name: str):
            return getattr(db, name)

        def close(self) -> None:
            pass

    monkey_backoff = x_stream._INITIAL_BACKOFF_S
    x_stream._INITIAL_BACKOFF_S = 0.01
    try:
        settings_prev = settings.x_stream_enabled
        settings.x_stream_enabled = True
        try:
            x_stream.run_stream_loop(
                stop,
                session_factory=_NoCloseSession,
                stream_client_factory=lambda: httpx.Client(
                    transport=httpx.MockTransport(stream_handler)
                ),
                control_client_factory=lambda: httpx.Client(
                    transport=httpx.MockTransport(control_handler)
                ),
                guard=guard,
            )
        finally:
            settings.x_stream_enabled = settings_prev

        assert stream_calls["count"] == 2
        # Initial sync + immediate viral trip sync + reconnect sync.
        assert sync_calls.count("GET") >= 3
        # Reconnect triggered linked search/recent catch-up.
        assert any("/tweets/search/recent" in url for url in search_calls)
        assert "7777777777777777777" in guard.active_muted_conversations(datetime.now(UTC))
        assert BOT_USER_ID  # sanity
    finally:
        x_stream._INITIAL_BACKOFF_S = monkey_backoff
        clear_bot_state({viral_id: {}}, unfinished=True)


def test_catch_up_splits_linked_handles_within_recent_search_cap(db, make_user, monkeypatch):
    handles = [f"cap{i:02d}{uuid.uuid4().hex[:6]}" for i in range(40)]
    for i, handle in enumerate(handles):
        make_user(f"cap_analyst_{i}_{uuid.uuid4().hex[:6]}", x_handle=handle)

    # Confirm the combined set exceeds the recent search limit while fitting in one stream rule.
    full_rules = x_stream.build_linked_rules(settings.x_bot_handle, handles)
    assert len(full_rules) == 1
    assert len(full_rules[0]) > RECENT_SEARCH_QUERY_MAX_LEN

    monkeypatch.setattr(settings, "x_stream_enabled", True)
    mention_id_1 = "9200000000000000031"
    mention_id_2 = "9200000000000000032"
    seen_queries: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        query = req.url.params["query"]
        assert len(query) <= RECENT_SEARCH_QUERY_MAX_LEN
        idx = len(seen_queries)
        seen_queries.append(query)
        if idx == 0:
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": mention_id_1,
                            "author_id": "u1",
                            "text": "@viditbot geolocate",
                            "conversation_id": mention_id_1,
                        }
                    ],
                    "includes": {"users": [{"id": "u1", "username": handles[0]}]},
                    "meta": {},
                },
            )
        if idx == 1:
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": mention_id_2,
                            "author_id": "u2",
                            "text": "@viditbot geolocate",
                            "conversation_id": mention_id_2,
                        },
                        {
                            "id": mention_id_1,
                            "author_id": "u1",
                            "text": "@viditbot geolocate",
                            "conversation_id": mention_id_1,
                        },
                    ],
                    "includes": {
                        "users": [
                            {"id": "u1", "username": handles[0]},
                            {"id": "u2", "username": handles[-1]},
                        ]
                    },
                    "meta": {},
                },
            )
        return httpx.Response(200, json={"meta": {}})

    try:
        with httpx.Client(transport=httpx.MockTransport(handler)) as read:
            outcome = bot.catch_up(db, x_read_client=read)

        assert len(seen_queries) >= 2
        joined_queries = " ".join(seen_queries)
        for handle in handles:
            assert f"from:{handle}" in joined_queries
        assert (outcome.mentions_seen, outcome.queued) == (2, 2)
        assert (
            db.query(BotMention)
            .filter(BotMention.mention_post_id.in_([int(mention_id_1), int(mention_id_2)]))
            .count()
            == 2
        )
        cursor = db.get(BotCatchUpCursor, 1)
        assert cursor is not None
        assert cursor.newest_post_id == int(mention_id_2)
    finally:
        clear_bot_state({mention_id_1: {}, mention_id_2: {}}, unfinished=True)


def test_run_stream_loop_reconnects_when_catch_up_fails_and_ingests_live_mention(
    db, make_user, caplog
):
    handle = f"rec{uuid.uuid4().hex[:8]}"
    make_user("reconnect_analyst", x_handle=handle)
    stop = threading.Event()
    guard = x_stream.ViralGuard()

    live_id = "9200000000000000040"
    stream_calls = {"count": 0}
    search_calls: list[str] = []

    live_line = json.dumps(
        {
            "data": {
                "id": live_id,
                "author_id": "u4",
                "text": "@viditbot geolocate",
                "created_at": "2026-12-24T00:02:00.000Z",
                "conversation_id": live_id,
            },
            "includes": {"users": [{"id": "u4", "username": handle}]},
            "matching_rules": [{"id": "r1", "tag": x_stream.LINKED_RULE_TAG}],
        }
    )

    class _EmitThenStopStream(httpx.SyncByteStream):
        def __iter__(self):
            yield f"{live_line}\n".encode()
            stop.set()
            yield b"\n"

    def stream_handler(_req: httpx.Request) -> httpx.Response:
        stream_calls["count"] += 1
        if stream_calls["count"] == 1:
            return httpx.Response(200, content=b"\n")
        return httpx.Response(200, stream=_EmitThenStopStream())

    def control_handler(req: httpx.Request) -> httpx.Response:
        if "/stream/rules" in str(req.url):
            if req.method == "GET":
                return httpx.Response(200, json={"data": []})
            body = json.loads(req.content)
            if "add" in body:
                return httpx.Response(
                    201,
                    json={
                        "data": [
                            {"id": f"r{i}", "value": r["value"], "tag": r["tag"]}
                            for i, r in enumerate(body["add"])
                        ]
                    },
                )
            return httpx.Response(200, json={"meta": {}})
        search_calls.append(str(req.url))
        return httpx.Response(400, json={"detail": "bad query"})

    class _NoCloseSession:
        def __getattr__(self, name: str):
            return getattr(db, name)

        def close(self) -> None:
            pass

    monkey_backoff = x_stream._INITIAL_BACKOFF_S
    settings_prev = settings.x_stream_enabled
    x_stream._INITIAL_BACKOFF_S = 0.01
    settings.x_stream_enabled = True
    try:
        with caplog.at_level(logging.ERROR, logger="app.services.x_stream"):
            x_stream.run_stream_loop(
                stop,
                session_factory=_NoCloseSession,
                stream_client_factory=lambda: httpx.Client(
                    transport=httpx.MockTransport(stream_handler)
                ),
                control_client_factory=lambda: httpx.Client(
                    transport=httpx.MockTransport(control_handler)
                ),
                guard=guard,
            )

        assert stream_calls["count"] == 2
        assert len(search_calls) == 1
        errors = [
            r
            for r in caplog.records
            if r.levelno == logging.ERROR and "X stream reconnect catch-up failed" in r.getMessage()
        ]
        assert len(errors) == 1
        assert errors[0].exc_info is not None
        assert db.query(BotMention).filter(BotMention.mention_post_id == int(live_id)).count() == 1
        cached = x_post.fetch_post(
            live_id,
            client=httpx.Client(
                transport=httpx.MockTransport(lambda _req: (_ for _ in ()).throw(AssertionError()))
            ),
        )
        assert cached.post_id == live_id
        assert cached.author == handle
    finally:
        x_stream._INITIAL_BACKOFF_S = monkey_backoff
        settings.x_stream_enabled = settings_prev
        clear_bot_state({live_id: {}}, unfinished=True)


def test_handle_stream_line_drops_unmentioned_quotes_but_keeps_viral_guard_and_tagged_quotes(
    db, make_user
):
    handle = f"qt{uuid.uuid4().hex[:8]}"
    make_user("quote_analyst", x_handle=handle)

    linked_quote_id = "9200000000000000051"
    public_quote_id = "9200000000000000052"
    tagged_quote_id = "9200000000000000053"

    linked_line = json.dumps(
        {
            "data": {
                "id": linked_quote_id,
                "author_id": "u1",
                "text": "Following up on this geolocation https://t.co/quoted",
                "referenced_tweets": [{"type": "quoted", "id": "8888888888888888881"}],
            },
            "includes": {"users": [{"id": "u1", "username": handle}]},
            "matching_rules": [{"id": "lnk", "tag": x_stream.LINKED_RULE_TAG}],
        }
    )
    public_line = json.dumps(
        {
            "data": {
                "id": public_quote_id,
                "author_id": "u2",
                "text": "Random commentary https://t.co/quoted",
                "conversation_id": "8888888888888888882",
                "referenced_tweets": [{"type": "quoted", "id": "8888888888888888881"}],
            },
            "includes": {"users": [{"id": "u2", "username": "stranger"}]},
            "matching_rules": [{"id": "pub", "tag": x_stream.PUBLIC_RULE_TAG}],
        }
    )
    tagged_note_quote_line = json.dumps(
        {
            "data": {
                "id": tagged_quote_id,
                "author_id": "u1",
                "text": "Long post truncated...",
                "note_tweet": {"text": "Long post with coordinates 48.0, 37.0 @ViditBot"},
                "referenced_tweets": [{"type": "quoted", "id": "8888888888888888883"}],
            },
            "includes": {"users": [{"id": "u1", "username": handle}]},
            "matching_rules": [{"id": "lnk", "tag": x_stream.LINKED_RULE_TAG}],
        }
    )

    guard = x_stream.ViralGuard(global_threshold=1)
    try:
        assert x_stream.handle_stream_line(linked_line, db=db, guard=guard) == (False, False)
        assert x_stream.handle_stream_line(public_line, db=db, guard=guard) == (False, True)
        assert x_stream.handle_stream_line(tagged_note_quote_line, db=db, guard=guard) == (
            True,
            False,
        )
        assert (
            db.query(BotMention)
            .filter(BotMention.mention_post_id.in_([int(linked_quote_id), int(public_quote_id)]))
            .count()
            == 0
        )
        assert (
            db.query(BotMention).filter(BotMention.mention_post_id == int(tagged_quote_id)).count()
            == 1
        )
    finally:
        clear_bot_state([linked_quote_id, public_quote_id, tagged_quote_id], unfinished=True)

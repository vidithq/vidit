"""Unit tests for the paid X API client — mentions read + reply write.

Runs through ``httpx.MockTransport``. The OAuth 1.0a signature is pinned to the
worked example in X's "Creating a signature" doc.
"""

from __future__ import annotations

import json
from urllib.parse import unquote

import httpx
import pytest

from app.services.x_api import (
    RECENT_SEARCH_QUERY_MAX_LEN,
    Mention,
    OAuth1Credentials,
    StreamRule,
    XApiError,
    fetch_mentions,
    list_stream_rules,
    oauth1_signature,
    parse_stream_event,
    post_reply,
    search_recent_mentions,
    update_stream_rules,
    webhook_bearer_request,
    webhook_user_request,
)
from tests._fixtures import mock_http_client as _client

# ── fetch_mentions ─────────────────────────────────────────────────────────


def test_fetch_mentions_maps_authors_and_sorts_oldest_first():
    payload = {
        "data": [
            {"id": "300", "author_id": "u2", "text": "@bot late"},
            {"id": "100", "author_id": "u1", "text": "@bot early"},
        ],
        "includes": {
            "users": [{"id": "u1", "username": "Alpha"}, {"id": "u2", "username": "bravo"}]
        },
        "meta": {},
    }
    with _client(lambda _req: httpx.Response(200, json=payload)) as client:
        mentions = fetch_mentions(user_id="42", bearer_token="tok", client=client)
    assert mentions == [
        Mention(tweet_id="100", author_id="u1", author_handle="alpha", text="@bot early"),
        Mention(tweet_id="300", author_id="u2", author_handle="bravo", text="@bot late"),
    ]


def test_fetch_mentions_passes_since_id_and_paginates():
    seen_params: list[dict[str, str]] = []
    pages = [
        {
            "data": [{"id": "200", "author_id": "u1", "text": "second"}],
            "includes": {"users": [{"id": "u1", "username": "alpha"}]},
            "meta": {"next_token": "page2"},
        },
        {
            "data": [{"id": "150", "author_id": "u1", "text": "first"}],
            "includes": {"users": [{"id": "u1", "username": "alpha"}]},
            "meta": {},
        },
    ]

    def handler(req: httpx.Request) -> httpx.Response:
        seen_params.append(dict(req.url.params))
        return httpx.Response(200, json=pages[len(seen_params) - 1])

    with _client(handler) as client:
        mentions = fetch_mentions(user_id="42", bearer_token="tok", since_id="99", client=client)
    assert [m.tweet_id for m in mentions] == ["150", "200"]
    assert seen_params[0]["since_id"] == "99"
    assert "pagination_token" not in seen_params[0]
    assert seen_params[1]["pagination_token"] == "page2"


def test_fetch_mentions_sends_bearer_and_surfaces_errors():
    def handler(req: httpx.Request) -> httpx.Response:
        assert req.headers["Authorization"] == "Bearer tok"
        return httpx.Response(429, text="rate limited")

    with _client(handler) as client, pytest.raises(XApiError):
        fetch_mentions(user_id="42", bearer_token="tok", client=client)


def test_fetch_mentions_empty_timeline():
    with _client(lambda _req: httpx.Response(200, json={"meta": {}})) as client:
        assert fetch_mentions(user_id="42", bearer_token="tok", client=client) == []


# ── OAuth 1.0a signing ─────────────────────────────────────────────────────


def test_oauth1_signature_matches_x_docs_worked_example():
    # X's documented signature for these params and secrets: hCtSmYh+iHYCEqBWrE7C7hYmtUk=
    params = {
        "status": "Hello Ladies + Gentlemen, a signed OAuth request!",
        "include_entities": "true",
        "oauth_consumer_key": "xvz1evFS4wEEPTGEFPHBog",
        "oauth_nonce": "kYjzVBB8Y0ZFabxSWbWovY3uYSQ2pTgmZeNu2VS4cg",
        "oauth_signature_method": "HMAC-SHA1",
        "oauth_timestamp": "1318622958",
        "oauth_token": "370773112-GmHxMAgYyLbNEtIKZeRNFsMKPR9EyMZeS9weJAEb",
        "oauth_version": "1.0",
    }
    signature = oauth1_signature(
        "POST",
        "https://api.twitter.com/1.1/statuses/update.json",
        params,
        consumer_secret="kAcSOqF21Fu85e7zjz7ZN2U4ZRhfV3WpwPAoE3Z7kBw",
        token_secret="LswwdoUaIvS8ltyTt5jkRh4J50vUPVVHtR2YPi5kE",
    )
    assert signature == "hCtSmYh+iHYCEqBWrE7C7hYmtUk="


def test_credentials_repr_shows_no_secret():
    values = ("consumer-key-1", "consumer-secret-2", "access-token-3", "token-secret-4")
    credentials = OAuth1Credentials(*values)
    for rendered in (repr(credentials), str(credentials)):
        assert not any(value in rendered for value in values)


# ── post_reply ─────────────────────────────────────────────────────────────


def _credentials() -> OAuth1Credentials:
    return OAuth1Credentials(
        consumer_key="ck", consumer_secret="cs", access_token="at", access_token_secret="ats"
    )


def test_post_reply_sends_oauth_header_and_returns_id():
    captured: dict[str, object] = {}

    def handler(req: httpx.Request) -> httpx.Response:
        captured["auth"] = req.headers["Authorization"]
        captured["url"] = str(req.url)
        captured["payload"] = json.loads(req.content)
        return httpx.Response(201, json={"data": {"id": "888"}})

    with _client(handler) as client:
        reply_id = post_reply(
            text="Vidit: saved",
            in_reply_to_tweet_id="123",
            credentials=_credentials(),
            client=client,
        )
    assert reply_id == "888"
    auth = captured["auth"]
    assert isinstance(auth, str) and auth.startswith("OAuth ")
    params = {
        key: unquote(value.strip('"'))
        for key, value in (part.split("=", 1) for part in auth.removeprefix("OAuth ").split(", "))
    }
    assert params["oauth_consumer_key"] == "ck"
    assert params["oauth_token"] == "at"
    signature = params.pop("oauth_signature")
    # Signed with both the consumer secret and the token secret.
    assert signature == oauth1_signature(
        "POST", str(captured["url"]), params, consumer_secret="cs", token_secret="ats"
    )
    assert captured["payload"] == {
        "text": "Vidit: saved",
        "reply": {"in_reply_to_tweet_id": "123"},
    }


def test_post_reply_surfaces_api_error():
    with (
        _client(lambda _req: httpx.Response(403, text="nope")) as client,
        pytest.raises(XApiError),
    ):
        post_reply(text="x", in_reply_to_tweet_id="1", credentials=_credentials(), client=client)


def test_webhook_bearer_and_user_requests():
    seen: list[tuple[str, str, str, bytes]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(
            (
                request.method,
                str(request.url),
                request.headers["Authorization"],
                request.read(),
            )
        )
        return httpx.Response(200, text='{"ok":true}')

    with _client(handler) as client:
        status, body = webhook_bearer_request(
            "POST",
            "/webhooks",
            bearer_token="app-tok",
            json_body={"url": "https://example.com/webhooks/x"},
            client=client,
        )
        assert (status, body) == (200, '{"ok":true}')
        assert seen[0][0] == "POST"
        assert seen[0][1].endswith("/webhooks")
        assert seen[0][2] == "Bearer app-tok"
        assert json.loads(seen[0][3]) == {"url": "https://example.com/webhooks/x"}

        status2, _ = webhook_user_request(
            "POST",
            "/account_activity/webhooks/1/subscriptions/all",
            credentials=_credentials(),
            client=client,
        )
        assert status2 == 200
        assert seen[1][2].startswith("OAuth ")


def test_stream_rules_list_and_update_delete_before_add():
    seen: list[tuple[str, str, dict | None]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content) if req.content else None
        seen.append((req.method, str(req.url), body))
        if req.method == "GET":
            return httpx.Response(
                200,
                json={"data": [{"id": "1", "value": "@bot -is:retweet", "tag": "vidit:public"}]},
            )
        if body and "delete" in body:
            return httpx.Response(200, json={"meta": {"summary": {"deleted": 1}}})
        return httpx.Response(
            201,
            json={"data": [{"id": "2", "value": "@bot (from:a)", "tag": "vidit:linked"}]},
        )

    with _client(handler) as client:
        rules = list_stream_rules(bearer_token="tok", client=client)
        assert rules == [StreamRule(id="1", value="@bot -is:retweet", tag="vidit:public")]

        created = update_stream_rules(
            bearer_token="tok",
            delete_ids=["1"],
            add=[("@bot (from:a)", "vidit:linked")],
            dry_run=True,
            client=client,
        )
        assert created == [StreamRule(id="2", value="@bot (from:a)", tag="vidit:linked")]

    assert seen[1][2] == {"delete": {"ids": ["1"]}}
    assert "dry_run=true" in seen[1][1]
    assert seen[2][2] == {"add": [{"value": "@bot (from:a)", "tag": "vidit:linked"}]}


def test_update_stream_rules_raises_on_inline_errors():
    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"errors": [{"title": "UnprocessableEntity"}]})

    with _client(handler) as client, pytest.raises(XApiError):
        update_stream_rules(bearer_token="tok", add=[("bad", "t")], client=client)


def test_search_recent_mentions_drops_stale_snowflake_since_id():
    seen_params: list[dict[str, str]] = []
    # Snowflake from 2024 (well past X's 7-day recent search window).
    stale_snowflake = str((1_700_000_000_000 - 1_288_834_974_657) << 22)

    def handler(req: httpx.Request) -> httpx.Response:
        seen_params.append(dict(req.url.params))
        return httpx.Response(200, json={"meta": {}})

    with _client(handler) as client:
        assert (
            search_recent_mentions(
                query="@bot (from:a)",
                bearer_token="tok",
                since_id=stale_snowflake,
                client=client,
            )
            == []
        )
    assert "since_id" not in seen_params[0]


def test_search_recent_mentions_enforces_query_max_len():
    calls = 0

    def handler(_req: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"meta": {}})

    exact = "a" * RECENT_SEARCH_QUERY_MAX_LEN
    too_long = "a" * (RECENT_SEARCH_QUERY_MAX_LEN + 1)
    with _client(handler) as client:
        assert search_recent_mentions(query=exact, bearer_token="tok", client=client) == []
        assert calls == 1
        with pytest.raises(ValueError, match=str(RECENT_SEARCH_QUERY_MAX_LEN)):
            search_recent_mentions(query=too_long, bearer_token="tok", client=client)
        assert calls == 1


def test_search_recent_mentions_paginates_with_pagination_token():
    seen_params: list[dict[str, str]] = []
    pages = [
        {
            "data": [{"id": "200", "author_id": "u1", "text": "@bot newer"}],
            "includes": {"users": [{"id": "u1", "username": "alpha"}]},
            "meta": {"next_token": "page2-tok"},
        },
        {
            "data": [{"id": "100", "author_id": "u1", "text": "@bot older"}],
            "includes": {"users": [{"id": "u1", "username": "alpha"}]},
            "meta": {},
        },
    ]

    def handler(req: httpx.Request) -> httpx.Response:
        seen_params.append(dict(req.url.params))
        return httpx.Response(200, json=pages[len(seen_params) - 1])

    with _client(handler) as client:
        mentions = search_recent_mentions(
            query="@bot (from:alpha)", bearer_token="tok", client=client
        )

    assert [m.tweet_id for m in mentions] == ["100", "200"]
    assert "pagination_token" not in seen_params[0]
    assert seen_params[1]["pagination_token"] == "page2-tok"


def test_parse_stream_event_prefers_note_tweet_and_extracts_tags():
    payload = {
        "data": {
            "id": "500",
            "author_id": "u1",
            "text": "truncated...",
            "note_tweet": {"text": "@bot full long post"},
            "conversation_id": "499",
            "in_reply_to_user_id": "u2",
            "referenced_tweets": [{"type": "replied_to", "id": "499"}],
        },
        "includes": {"users": [{"id": "u1", "username": "Alice"}]},
        "matching_rules": [{"id": "r1", "tag": "vidit:linked"}],
    }
    mention, tags = parse_stream_event(payload)
    assert mention == Mention(
        tweet_id="500",
        author_id="u1",
        author_handle="alice",
        text="@bot full long post",
        in_reply_to_user_id="u2",
        in_reply_to_status_id="499",
        conversation_id="499",
    )
    assert tags == ("vidit:linked",)

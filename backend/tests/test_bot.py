"""Integration tests for the bot pipeline: a mention becomes a detection.

Every X surface is mocked through ``MockTransport`` (the post read by post id,
the paid mentions read, the reply write); the DB and the assemble step are
real. The grammar itself is pinned by ``tests/ingest_contract``.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from geoalchemy2.shape import to_shape

from app.config import settings
from app.models.bot_mention import BotCatchUpCursor, BotMention
from app.models.event import STATUS_CLOSED, STATUS_DRAFT, STATUS_GEOLOCATED, Event
from app.models.user import User
from app.services.bot import (
    REPLY_MAX_WEIGHTED_LEN,
    BotNotConfigured,
    BotRunOutcome,
    _success_reply,
    _within_reply_cap,
    catch_up,
    catch_up_due,
    compose_already_published_reply,
    compose_failure_reply,
    compose_no_account_reply,
    compose_reply,
    drain_mentions,
    enqueue_mentions,
    next_catch_up_slot,
    reply_weighted_len,
)
from app.services.detection import Outcome
from app.services.email_layout import app_url
from app.services.tweet_ingest import (
    DUPLICATE_MEDIA,
    REFUSAL_MESSAGES,
    SEVERAL_COORDINATES,
    SOURCE_AMBIGUOUS,
    SOURCE_DATE_UNKNOWN,
    SOURCE_FETCH_FAILED,
    SOURCE_FOOTAGE_MISSING,
    THREAD_TRUNCATED,
    WARNING_MESSAGES,
    TweetFetchFailed,
    tags_bot,
)
from app.services.tweet_ingest.urls import TELEGRAM_HOST_RE
from tests._fixtures import (
    BOT_USER_ID,
    NOT_AUTHORIZED_PROBLEM,
    TINY_MP4,
    bot_settings,
    clear_bot_state,
    ingest_client,
    make_event,
    mentions_response,
    write_client,
    x_api_problem,
    x_post_response,
    x_posts,
)
from tests.ingest_contract.loader import author, load_body, load_chased, load_embed, load_expected

HANDLE = f"hawk{uuid.uuid4().hex[:8]}"
OTHER_HANDLE = f"kite{uuid.uuid4().hex[:8]}"

# Mention ids sit above any snowflake X will mint this century: the fallback
# ``since_id`` is the ledger max over the whole table, so a real mention left
# in a shared dev database would starve the cursor tests.
FOREIGN_ID = "9100000000000000001"
TAGGED_ID = "9100000000000000003"
NO_COORD_ID = "9100000000000000004"
TWO_POST_PARENT_ID = "9100000000000000011"
TWO_POST_TAGGED_ID = "9100000000000000012"
TWO_POST_TAGGED_TWICE_ID = "9100000000000000013"
FOREIGN_PARENT_TAG_ID = "9100000000000000014"
# The tagged post X refuses to serve unauthenticated: the mock answers the tombstone.
TOMBSTONE_ID = "9100000000000000017"
# A colleague's post tagging the bot, the analyst's reply under it (X opens it
# with the parent's mentions), and the same with the tag typed after the analyst's words.
INHERITED_PARENT_ID = "9100000000000000021"
INHERITED_REPLY_ID = "9100000000000000022"
TYPED_UNDER_FOREIGN_ID = "9100000000000000023"
# The bare tag under the analyst's own coordinate post (parent tags nobody): typed.
BARE_TAG_ID = "9100000000000000024"
# The analyst's follow-up under their own tagging post: the tag came with the prefix.
OWN_FOLLOW_UP_ID = "9100000000000000025"
# A reply whose parent X serves to nobody.
ORPHAN_REPLY_ID = "9100000000000000026"
# Absent from ``POSTS``, so the mock answers X's not-found.
UNREADABLE_PARENT_ID = "9100000000000000027"
# A bare tag under the analyst's source reply, whose coordinate post X will not
# serve (the mock answers 503): the climb is cut, not finished.
CUT_BARE_TAG_ID = "9100000000000000028"
CUT_SOURCE_REPLY_ID = "9100000000000000029"
DOWN_PARENT_ID = "9100000000000000030"
# A reply under the bot's own post, whose only tag is X's prefix, and the bot's post.
BOT_THREAD_REPLY_ID = "9100000000000000031"
BOT_POST_ID = "9100000000000000032"
# An explicit bare re-tag under the analyst's own already-tagged post: X puts the
# bot in the reply prefix and the analyst types it again.
RETAG_UNDER_TAGGED_ID = "9100000000000000033"
SOURCE_ID = "9100000000000000042"
# Coordinate-less mirror posts with footage (Telegram, X status, other host)
# refuse with coords_missing; MIRROR_TG_GEO_ID carries a coordinate and footage.
MIRROR_TG_ID = "9110000000000000001"
MIRROR_X_ID = "9110000000000000003"
MIRROR_X_SOURCE_ID = "9110000000000000004"
MIRROR_TG_GEO_ID = "9110000000000000006"
MIRROR_YT_ID = "9110000000000000007"

# Mirror posts and the Telegram embed come from the contract catalogue; only
# id, date, handle and bot tag are overridden.
_MIRROR_TYPOLOGY = "mirror_telegram_no_coord"
_MIRROR_BODY = load_body(_MIRROR_TYPOLOGY)
_MIRROR_X_TYPOLOGY = "mirror_x_status_no_coord"
_MIRROR_X_BODY = load_body(_MIRROR_X_TYPOLOGY)
_MIRROR_X_SOURCE_BODY = load_chased(
    _MIRROR_X_TYPOLOGY, load_expected(_MIRROR_X_TYPOLOGY)["chased_status_id"]
)
_MIRROR_OTHER_TYPOLOGY = "mirror_other_host_no_coord"
_MIRROR_OTHER_BODY = load_body(_MIRROR_OTHER_TYPOLOGY)


def _telegram_embed() -> str:
    """The catalogue's Telegram embed. Raises so a typology without one fails loudly here."""
    embed = load_embed(_MIRROR_TYPOLOGY)
    if embed is None:
        raise RuntimeError(f"{_MIRROR_TYPOLOGY} ships no embed.html")
    return embed


def _mirror(source: dict, tweet_id: str, **overrides: Any) -> dict:
    """A catalogue post re-anchored on one mention: the analyst's, tagged, same links and media."""
    post = source["data"][0]
    fields = {
        "text": f"@viditbot\n{post['text']}",
        "created_at": post["created_at"],
        "links": post.get("entities", {}).get("urls", []),
        "media": source["includes"].get("media", []),
        **overrides,
    }
    return x_post_response(tweet_id, HANDLE, **fields)


_SOURCE_URL = f"https://x.com/warfootage/status/{SOURCE_ID}"
_STRUCT_TEXT = (
    "@viditbot\n"
    "Strike on the vehicle depot\n"
    "48.123456, 37.654321\n"
    "https://t.co/src\n"
    "Smoke plume matches the skyline"
)
_SOURCE_LINKS = [{"url": "https://t.co/src", "expanded_url": _SOURCE_URL}]
_TIKTOK_LINKS = [{"url": "https://t.co/tk", "expanded_url": "https://www.tiktok.com/@war/video/7"}]
_MIRROR_X_SOURCE = _MIRROR_X_SOURCE_BODY["data"][0]

POSTS = x_posts(
    # The foreign post is never read: acquisition stops at the same author.
    x_post_response(
        FOREIGN_ID,
        "other_analyst",
        "look at 11.111111, 22.222222 maybe?",
        created_at="2026-03-11T10:00:00.000Z",
    ),
    x_post_response(TAGGED_ID, HANDLE, _STRUCT_TEXT, links=_SOURCE_LINKS),
    x_post_response(NO_COORD_ID, HANDLE, "@viditbot nothing to see here"),
    # Two-post format. Media-less: the assemble step's CDN fetch opens a real
    # socket (the media split is unit-tested in test_detect.py).
    x_post_response(
        TWO_POST_PARENT_ID,
        HANDLE,
        "Depot strike geolocated\n48.123456, 37.654321\nMatched the tower skyline",
        created_at="2026-03-11T19:00:00.000Z",
    ),
    x_post_response(
        TWO_POST_TAGGED_ID,
        HANDLE,
        "@viditbot footage saved below https://t.co/tk",
        created_at="2026-03-11T19:05:00.000Z",
        links=_TIKTOK_LINKS,
        reply_to=TWO_POST_PARENT_ID,
    ),
    x_post_response(
        TWO_POST_TAGGED_TWICE_ID,
        HANDLE,
        "@viditbot tagging again https://t.co/tk",
        created_at="2026-03-11T19:10:00.000Z",
        links=_TIKTOK_LINKS,
        reply_to=TWO_POST_PARENT_ID,
    ),
    # Tagged under someone else's post: acquisition must not join that parent.
    x_post_response(
        FOREIGN_PARENT_TAG_ID,
        HANDLE,
        "@viditbot relay this",
        created_at="2026-03-11T19:15:00.000Z",
        reply_to=FOREIGN_ID,
        reply_to_author="other_analyst",
    ),
    # A post X will not serve: the transport answers for it before this response.
    x_post_response(TOMBSTONE_ID, HANDLE, _STRUCT_TEXT, links=_SOURCE_LINKS),
    # A colleague's tagging post and the analyst's reply: X wrote the first four
    # mentions (bot third), the analyst only the sentence after, with no coordinate.
    x_post_response(
        INHERITED_PARENT_ID,
        "other_analyst",
        "@viditbot 48.123456, 37.654321 depot strike",
        created_at="2026-03-13T08:00:00.000Z",
    ),
    x_post_response(
        INHERITED_REPLY_ID,
        HANDLE,
        "@other_analyst @other_osint @viditbot @ministry_wire "
        "The guy who opens the window is on the third floor",
        created_at="2026-03-13T08:05:00.000Z",
        reply_to=INHERITED_PARENT_ID,
        reply_to_author="other_analyst",
    ),
    # Same position, with the tag typed after the analyst's geolocation.
    x_post_response(
        TYPED_UNDER_FOREIGN_ID,
        HANDLE,
        "@other_analyst Strike on the vehicle depot\n"
        "48.123456, 37.654321\n"
        "https://t.co/src\n"
        "@ViditBot",
        created_at="2026-03-13T08:10:00.000Z",
        links=_SOURCE_LINKS,
        reply_to=INHERITED_PARENT_ID,
        reply_to_author="other_analyst",
    ),
    # Bare tag under the analyst's own coordinate post: it climbs.
    x_post_response(
        BARE_TAG_ID,
        HANDLE,
        "@ViditBot",
        created_at="2026-03-13T08:15:00.000Z",
        reply_to=TWO_POST_PARENT_ID,
    ),
    x_post_response(
        OWN_FOLLOW_UP_ID,
        HANDLE,
        "@viditbot one more angle on it",
        created_at="2026-03-13T08:20:00.000Z",
        reply_to=TAGGED_ID,
    ),
    x_post_response(
        RETAG_UNDER_TAGGED_ID,
        HANDLE,
        "@other_analyst @viditbot @viditbot",
        created_at="2026-03-13T08:22:00.000Z",
        reply_to=TAGGED_ID,
    ),
    x_post_response(
        BOT_THREAD_REPLY_ID,
        HANDLE,
        "@viditbot thanks, that is the one",
        created_at="2026-03-13T08:40:00.000Z",
        reply_to=BOT_POST_ID,
    ),
    x_post_response(
        ORPHAN_REPLY_ID,
        HANDLE,
        "@other_analyst @viditbot agreed, that is the tower",
        created_at="2026-03-13T08:25:00.000Z",
        reply_to=UNREADABLE_PARENT_ID,
    ),
    x_post_response(
        CUT_BARE_TAG_ID,
        HANDLE,
        "@ViditBot",
        created_at="2026-03-13T08:35:00.000Z",
        reply_to=CUT_SOURCE_REPLY_ID,
    ),
    x_post_response(
        CUT_SOURCE_REPLY_ID,
        HANDLE,
        "Source: https://t.co/src",
        created_at="2026-03-13T08:30:00.000Z",
        links=_SOURCE_LINKS,
        reply_to=DOWN_PARENT_ID,
    ),
    x_post_response(
        SOURCE_ID, "warfootage", "original footage", created_at="2026-03-10T09:00:00.000Z"
    ),
    _mirror(_MIRROR_BODY, MIRROR_TG_ID, created_at="2026-03-12T08:30:00.000Z"),
    _mirror(
        _MIRROR_BODY,
        MIRROR_TG_GEO_ID,
        created_at="2026-03-14T11:00:00.000Z",
        text=f"@viditbot\n{_MIRROR_BODY['data'][0]['text']}\n48.123456, 37.654321",
    ),
    _mirror(_MIRROR_OTHER_BODY, MIRROR_YT_ID, created_at="2026-03-12T10:00:00.000Z"),
    _mirror(
        _MIRROR_X_BODY,
        MIRROR_X_ID,
        links=[
            {
                "url": _MIRROR_X_BODY["data"][0]["entities"]["urls"][0]["url"],
                "expanded_url": f"https://x.com/front_owl/status/{MIRROR_X_SOURCE_ID}",
            }
        ],
    ),
    x_post_response(
        MIRROR_X_SOURCE_ID,
        author(_MIRROR_X_SOURCE_BODY),
        _MIRROR_X_SOURCE["text"],
        created_at=_MIRROR_X_SOURCE["created_at"],
        media=_MIRROR_X_SOURCE_BODY["includes"]["media"],
    ),
)


def _text(post_id: str) -> str:
    return POSTS[post_id]["data"][0]["text"]


def _ingest_client(fetched: list[str] | None = None) -> httpx.Client:
    """``fetched`` records every post id the X API was asked for, in order."""

    def route(req: httpx.Request) -> httpx.Response | None:
        if TELEGRAM_HOST_RE.match(req.url.host.lower()) is not None:
            # One client carries both upstreams, as in production.
            return httpx.Response(200, text=_telegram_embed())
        tweet_id = req.url.params.get("ids", "")
        if fetched is not None:
            fetched.append(tweet_id)
        if tweet_id == TOMBSTONE_ID:
            # X's 200-with-no-post for a post it restricts (protected, withheld).
            return httpx.Response(200, json=x_api_problem(tweet_id, NOT_AUTHORIZED_PROBLEM))
        if tweet_id == DOWN_PARENT_ID:
            return httpx.Response(503)
        return None

    return ingest_client(POSTS, route)


def _mentions_client(
    mention_ids: list[str],
    seen_params: list[dict[str, str]],
    reply_to: dict[str, str] | None = None,
    handle: str = HANDLE,
    parent_of: dict[str, str] | None = None,
) -> httpx.Client:
    """The paid mentions read, every mention authored by ``handle``.

    ``parent_of`` maps a mention id to its ``referenced_tweets`` parent; absent means not a reply.
    """

    def handler(req: httpx.Request) -> httpx.Response:
        seen_params.append(dict(req.url.params))
        data: list[dict[str, object]] = []
        for mid in mention_ids:
            entry: dict[str, object] = {
                "id": mid,
                "author_id": "u1",
                "text": _text(mid),
            }
            if reply_to and mid in reply_to:
                entry["in_reply_to_user_id"] = reply_to[mid]
            if parent_of and mid in parent_of:
                entry["referenced_tweets"] = [{"type": "replied_to", "id": parent_of[mid]}]
            data.append(entry)
        return mentions_response(data, {"u1": handle})

    return httpx.Client(transport=httpx.MockTransport(handler))


# The bot guide link that ends every refusal reply.
_GUIDE = app_url("/bot")


@pytest.fixture(autouse=True)
def _bot_settings(monkeypatch):
    bot_settings(monkeypatch)


@pytest.fixture
def linked_owner(make_user):
    """A live account linked to ``HANDLE`` (the bot never mints users)."""
    return make_user("analyst", x_handle=HANDLE)


@pytest.fixture
def other_linked_owner(make_user):
    """A second linked analyst: request dedup is owner-scoped."""
    return make_user("analyst", x_handle=OTHER_HANDLE)


@pytest.fixture(autouse=True)
def _cleanup():
    yield
    clear_bot_state(POSTS)


def _ledger(db, mention_id: str) -> BotMention:
    return db.query(BotMention).filter(BotMention.mention_post_id == mention_id).one()


def _pass(
    db,
    *,
    ingest_client: httpx.Client | None = None,
    x_read_client: httpx.Client | None = None,
    x_write_client: httpx.Client | None = None,
) -> BotRunOutcome:
    """One catch-up then one drain, as a worker pass runs them, with the counts of both."""
    seen = catch_up(db, x_read_client=x_read_client)
    outcome = drain_mentions(db, ingest_client=ingest_client, x_write_client=x_write_client)
    outcome.mentions_seen, outcome.queued = seen.mentions_seen, seen.queued
    return outcome


def _run(
    db,
    mention_ids,
    seen_params=None,
    posted=None,
    reply_to=None,
    handle=HANDLE,
    parent_of=None,
    fetched=None,
):
    seen_params = seen_params if seen_params is not None else []
    posted = posted if posted is not None else []
    with (
        _ingest_client(fetched) as syn,
        _mentions_client(mention_ids, seen_params, reply_to, handle, parent_of) as read,
        write_client(posted) as write,
    ):
        outcome = _pass(db, ingest_client=syn, x_read_client=read, x_write_client=write)
    return outcome, seen_params, posted


def test_a_tagged_post_creates_a_detection(db, linked_owner):
    outcome, _, posted = _run(db, [TAGGED_ID])

    assert outcome.created_event_count == 1
    assert outcome.replies_posted == 1

    event = db.query(Event).filter(Event.owner_id == linked_owner.id).one()
    assert event.status == STATUS_DRAFT
    assert event.detection.from_url == f"https://x.com/{HANDLE}/status/{TAGGED_ID}"
    # The title is the first line with text beyond coordinates and links.
    assert event.title == "Strike on the vehicle depot"
    point = to_shape(event.coords)
    assert point.y == pytest.approx(48.123456)
    assert point.x == pytest.approx(37.654321)
    # The declared source: one direct source with no capture device, its URL and post time, no file.
    (event_source,) = event.event_sources
    source = event_source.source
    assert (event_source.role, source.capture_device, source.media) == ("direct", None, None)
    (link,) = source.links
    assert link.url == _SOURCE_URL
    assert link.posted_at is not None
    assert link.posted_at.date().isoformat() == "2026-03-10"

    # The proof is the post as written, minus the bot tag and media wrappers.
    proof = event.proof
    assert "Smoke plume matches the skyline" in proof
    assert "48.123456" in proof
    assert "viditbot" not in proof
    assert "t.co" not in proof
    assert "55.751200" not in proof and "11.111111" not in proof

    ledger = _ledger(db, TAGGED_ID)
    assert ledger.outcome == "created"
    assert ledger.created_event_count == 1
    assert ledger.reply_post_id == 777

    (payload,) = posted
    assert payload["reply"] == {"in_reply_to_tweet_id": TAGGED_ID}
    text = payload["text"]
    assert isinstance(text, str)
    expected_url = f"{settings.frontend_url.rstrip('/')}/events/{event.id}"
    assert text.startswith("✅ 1 draft saved\n")
    assert text.endswith(f"\n{expected_url}")
    # No media, so the footage warning fires; the date resolved, so that one does not.
    assert "The source served no footage" in text
    assert "post date" not in text and "already on Vidit" not in text


def test_the_two_post_field_format_lands_one_detection(db, linked_owner):
    # The TikTok link is outside the chase vocabulary: stored link-only, with
    # provenance anchored on the parent.
    outcome, _, posted = _run(db, [TWO_POST_TAGGED_ID])

    assert outcome.created_event_count == 1
    event = db.query(Event).filter(Event.owner_id == linked_owner.id).one()
    assert event.status == STATUS_DRAFT
    assert event.detection.from_url == f"https://x.com/{HANDLE}/status/{TWO_POST_PARENT_ID}"
    assert event.title == "Depot strike geolocated"
    (source,) = event.sources
    assert [(link.url, link.posted_at) for link in source.links] == [
        ("https://www.tiktok.com/@war/video/7", None)
    ]
    assert source.media is None

    proof = event.proof
    assert "Matched the tower skyline" in proof  # the parent's line
    assert "footage saved below" in proof  # the reply's line joins it
    assert "viditbot" not in proof

    ledger = _ledger(db, TWO_POST_TAGGED_ID)
    assert ledger.outcome == "created"
    (payload,) = posted  # the success reply answers the tagged reply
    assert payload["reply"] == {"in_reply_to_tweet_id": TWO_POST_TAGGED_ID}
    assert "post date" in payload["text"]


def test_tagging_either_post_shares_the_parent_idempotency_key(db, linked_owner):
    # detected_from_url anchors on the parent, so a second tag and a tag on the
    # parent both collapse onto the first detection and overwrite it (``updated``, not ``skipped``).
    tagged_parent_text = f"@viditbot\n{_text(TWO_POST_PARENT_ID)}"
    extra_posts = {
        **POSTS,
        TWO_POST_PARENT_ID: x_post_response(
            TWO_POST_PARENT_ID,
            HANDLE,
            tagged_parent_text,
            created_at="2026-03-11T19:00:00.000Z",
        ),
    }
    posted: list[dict[str, object]] = []
    with (
        ingest_client(extra_posts) as syn,
        httpx.Client(
            transport=httpx.MockTransport(
                lambda _req: mentions_response(
                    [
                        {
                            "id": TWO_POST_TAGGED_ID,
                            "author_id": "u1",
                            "text": _text(TWO_POST_TAGGED_ID),
                        },
                        {
                            "id": TWO_POST_TAGGED_TWICE_ID,
                            "author_id": "u1",
                            "text": _text(TWO_POST_TAGGED_TWICE_ID),
                        },
                        {
                            "id": TWO_POST_PARENT_ID,
                            "author_id": "u1",
                            "text": tagged_parent_text,
                        },
                    ],
                    {"u1": HANDLE},
                )
            )
        ) as read,
        write_client(posted) as write,
    ):
        outcome = _pass(db, ingest_client=syn, x_read_client=read, x_write_client=write)

    assert outcome.created_event_count == 1
    assert outcome.outcomes["updated"] == 2
    assert outcome.outcomes["skipped"] == 0
    assert db.query(Event).filter(Event.owner_id == linked_owner.id).count() == 1
    assert [p["text"].splitlines()[0] for p in posted] == [
        "✅ 1 draft saved",
        "✅ 1 draft updated",
        "✅ 1 draft updated",
    ]


def test_a_tag_under_a_foreign_parent_reads_only_the_tag(db, linked_owner):
    # Same-author guard: the foreign post is never read.
    outcome, _, posted = _run(db, [FOREIGN_PARENT_TAG_ID])

    assert outcome.outcomes["no_detection"] == 1
    assert outcome.created_event_count == 0
    (payload,) = posted  # the linked author still gets the diagnosis
    assert payload["text"].startswith("❌ Nothing saved\n⚠ No coordinate in the post\n")


def test_tombstoned_tagged_post_earns_a_reply_not_an_error(db, linked_owner, caplog):
    """A tombstoned tagged post ledgers ``no_detection``; the author gets a reply
    naming the restriction and no error is logged."""
    with caplog.at_level(logging.ERROR, logger="app.services.bot"):
        outcome, _, posted = _run(db, [TOMBSTONE_ID])

    assert outcome.outcomes["no_detection"] == 1
    assert outcome.outcomes["failed"] == 0
    assert outcome.created_event_count == 0
    assert [r for r in caplog.records if r.levelno >= logging.ERROR] == []
    (payload,) = posted
    assert payload["text"] == (
        "❌ Nothing saved\n"
        "⚠ Post not readable (age-restricted, withheld or gone)\n"
        f"{_GUIDE} (m00017)"
    )
    ledger = _ledger(db, TOMBSTONE_ID)
    assert ledger.outcome == "no_detection"
    assert ledger.reply_post_id == 777


def _cursor(db) -> BotCatchUpCursor | None:
    db.expire_all()
    return db.get(BotCatchUpCursor, 1)


def test_rerun_is_idempotent_and_resumes_from_the_cursor(db, linked_owner):
    _run(db, [TAGGED_ID])
    outcome, seen_params, posted = _run(db, [TAGGED_ID])

    assert outcome.queued == 0
    assert outcome.created_event_count == 0
    assert posted == []
    # Resumed from the newest mention the first pull returned, with no overlap.
    assert seen_params[0]["since_id"] == TAGGED_ID


def test_the_cursor_advances_to_the_newest_mention_read(db, linked_owner):
    _, seen_params, _ = _run(db, [TAGGED_ID, NO_COORD_ID])

    assert "since_id" not in seen_params[0]  # an empty table and no cursor: no lower bound
    cursor = _cursor(db)
    assert cursor is not None
    assert cursor.newest_post_id == int(NO_COORD_ID)
    assert datetime.now(UTC) - cursor.pulled_at < timedelta(minutes=1)


def test_an_empty_cursor_falls_back_to_one_day_behind_the_table_max(db):
    db.add(
        BotMention(
            mention_post_id=NO_COORD_ID,
            author_x_handle=HANDLE,
            status="done",
            outcome="no_detection",
        )
    )
    db.commit()
    # One day back in snowflake id space: milliseconds above bit 22.
    fallback = str(int(NO_COORD_ID) - (24 * 60 * 60 * 1000 << 22))

    _, seen_params, _ = _run(db, [])
    _, seen_again, _ = _run(db, [])

    assert seen_params[0]["since_id"] == fallback
    # An empty read still stores the bound, so the fallback runs once.
    assert seen_again[0]["since_id"] == fallback
    cursor = _cursor(db)
    assert cursor is not None and cursor.newest_post_id == int(fallback)


def test_the_cursor_holds_when_the_enqueue_fails(db, monkeypatch):
    import app.services.bot as bot_service

    db.add(BotCatchUpCursor(id=1, newest_post_id=int(FOREIGN_ID), pulled_at=datetime.now(UTC)))
    db.commit()

    def broken(_db, _mentions):
        raise RuntimeError("database went away")

    monkeypatch.setattr(bot_service, "enqueue_mentions", broken)
    with _mentions_client([TAGGED_ID], []) as read, pytest.raises(RuntimeError):
        catch_up(db, x_read_client=read)

    cursor = _cursor(db)
    assert cursor is not None and cursor.newest_post_id == int(FOREIGN_ID)


def _at(day: int, hour: int, minute: int) -> datetime:
    return datetime(2026, 11, day, hour, minute, tzinfo=UTC)


def test_a_pull_is_due_with_no_cursor_row(db):
    assert catch_up_due(db, now=_at(10, 11, 59)) is True
    assert catch_up_due(db) is True
    with _mentions_client([], []) as read:
        catch_up(db, x_read_client=read)
    assert catch_up_due(db) is False  # a restart right after the pull bills nothing


@pytest.mark.parametrize(
    ("pulled_at", "now", "due"),
    [
        # Pulled after yesterday's slot: not due before today's, due from it.
        (_at(9, 12, 1), _at(10, 11, 59), False),
        (_at(9, 12, 1), _at(10, 12, 0), True),
        # Pulled after today's slot: a restart later today bills nothing.
        (_at(10, 12, 1), _at(10, 18, 0), False),
        (_at(10, 12, 1), _at(11, 11, 59), False),
        # Pulled exactly at the slot counts for that slot.
        (_at(10, 12, 0), _at(10, 12, 0), False),
        # The worker was down across the slot: due when it comes back.
        (_at(9, 12, 1), _at(10, 17, 30), True),
        (_at(8, 12, 1), _at(10, 9, 0), True),
    ],
)
def test_a_pull_is_due_once_per_daily_slot(db, pulled_at, now, due):
    db.add(BotCatchUpCursor(id=1, newest_post_id=int(FOREIGN_ID), pulled_at=pulled_at))
    db.commit()

    assert catch_up_due(db, now=now) is due


def test_the_next_slot_is_the_first_one_after_now():
    assert next_catch_up_slot(_at(10, 11, 59)) == _at(10, 12, 0)
    assert next_catch_up_slot(_at(10, 12, 0)) == _at(11, 12, 0)
    assert next_catch_up_slot(_at(10, 23, 0)) == _at(11, 12, 0)


def test_catch_up_recovers_a_mention_the_webhook_dropped(db, linked_owner):
    # The webhook dropped TAGGED_ID but queued the newer NO_COORD_ID. The pull
    # reads from its own cursor, not the table max, so it recovers TAGGED_ID.
    db.add(BotCatchUpCursor(id=1, newest_post_id=int(FOREIGN_ID), pulled_at=datetime.now(UTC)))
    db.add(
        BotMention(
            mention_post_id=NO_COORD_ID,
            author_x_handle=HANDLE,
            status="done",
            outcome="no_detection",
        )
    )
    db.commit()

    def handler(req: httpx.Request) -> httpx.Response:
        since = int(req.url.params["since_id"])
        data = [
            {"id": mid, "author_id": "u1", "text": _text(mid)}
            for mid in (TAGGED_ID, NO_COORD_ID)
            if int(mid) > since
        ]
        return mentions_response(data, {"u1": HANDLE})

    posted: list[dict[str, object]] = []
    with (
        _ingest_client() as syn,
        httpx.Client(transport=httpx.MockTransport(handler)) as read,
        write_client(posted) as write,
    ):
        outcome = _pass(db, ingest_client=syn, x_read_client=read, x_write_client=write)

    assert outcome.created_event_count == 1  # the dropped mention processed
    assert outcome.queued == 1  # the ledgered one re-read, absorbed
    ledger = _ledger(db, TAGGED_ID)
    assert ledger.outcome == "created"


def test_unlinked_handle_records_no_account_and_is_told_to_ask_for_one(db):
    # No account carries HANDLE: nothing is written, and the reply says where to ask.
    outcome, _, posted = _run(db, [TAGGED_ID])

    assert outcome.outcomes["no_account"] == 1
    assert outcome.created_event_count == 0
    assert outcome.replies_posted == 1
    (payload,) = posted
    assert payload["reply"] == {"in_reply_to_tweet_id": TAGGED_ID}
    assert payload["text"] == compose_no_account_reply(mention_id=TAGGED_ID)
    assert db.query(User).filter(User.x_handle == HANDLE).first() is None
    ledger = _ledger(db, TAGGED_ID)
    assert ledger.outcome == "no_account"
    assert ledger.created_event_count == 0
    assert ledger.reply_post_id == 777


def test_unlinked_handle_is_answered_once(db):
    # X bills each reply: a second tag from the same handle is ledgered only.
    _run(db, [TAGGED_ID])
    outcome, _, posted = _run(db, [MIRROR_TG_GEO_ID])

    assert outcome.outcomes["no_account"] == 1
    assert posted == []
    assert _ledger(db, MIRROR_TG_GEO_ID).reply_post_id is None


def test_no_account_reply_loop_guard_on_replies_to_the_bot(db):
    outcome, _, posted = _run(db, [TAGGED_ID], reply_to={TAGGED_ID: BOT_USER_ID})

    assert outcome.outcomes["no_account"] == 1
    assert posted == []


def test_deactivated_linked_owner_records_no_account(db, linked_owner):
    # A suspended account must not accrue detections or billed gestures.
    linked_owner.is_active = False
    db.commit()

    outcome, _, posted = _run(db, [TAGGED_ID])

    assert outcome.outcomes["no_account"] == 1
    assert outcome.created_event_count == 0
    assert posted == []


def test_a_linked_owner_who_has_not_accepted_the_terms_is_told_to(db, linked_owner, terms_file):
    fetched: list[str] = []
    outcome, _, posted = _run(db, [TAGGED_ID], fetched=fetched)

    assert outcome.created_event_count == 0
    assert _ledger(db, TAGGED_ID).outcome == "no_detection"
    (payload,) = posted
    assert REFUSAL_MESSAGES["terms_not_accepted"] in payload["text"]


def test_compose_no_account_reply_names_the_contact_and_stays_in_the_cap():
    first, warning, footer = compose_no_account_reply(mention_id="123456789").splitlines()
    assert first == "❌ No Vidit account linked to this handle"
    assert warning == "⚠ DM @vidithq to ask for one"
    assert footer == f"{_GUIDE} (m56789)"
    assert reply_weighted_len("\n".join([first, warning, footer])) <= REPLY_MAX_WEIGHTED_LEN


def test_a_persist_that_raised_on_every_detection_answers_the_analyst(
    db, linked_owner, _stub_cdn, monkeypatch
):
    """A post whose every detection raised mid-persist ledgers ``failed``; the bot
    answers with the generic reply pointing at the maintainers."""

    def _boom(*args, **kwargs):
        raise RuntimeError("storage is down")

    monkeypatch.setattr("app.services.detection.upload_prepared_media", _boom)
    # A coordinate post carrying footage, so the persist reaches the storage write.
    outcome, _, posted = _run(db, [MIRROR_TG_GEO_ID])

    assert outcome.outcomes["failed"] == 1
    assert outcome.created_event_count == 0
    ledger = _ledger(db, MIRROR_TG_GEO_ID)
    assert ledger.outcome == "failed"

    (payload,) = posted
    assert payload["text"].startswith("❌ Nothing saved\n⚠ Unexpected case. Reach out to @vidithq")
    assert ledger.reply_post_id is not None
    assert db.query(Event).filter(Event.owner_id == linked_owner.id).all() == []


def test_non_conforming_mention_from_unlinked_author_records_silently(db):
    # No linked account: no failure reply, no like.
    outcome, _, posted = _run(db, [NO_COORD_ID])

    assert outcome.outcomes["no_detection"] == 1
    assert outcome.created_event_count == 0
    assert posted == []
    ledger = _ledger(db, NO_COORD_ID)
    assert ledger.outcome == "no_detection"
    assert ledger.reply_post_id is None


def test_non_conforming_mention_from_linked_author_gets_failure_reply(db, linked_owner):
    outcome, _, posted = _run(db, [NO_COORD_ID])

    assert outcome.outcomes["no_detection"] == 1
    assert outcome.created_event_count == 0
    assert outcome.replies_posted == 1
    (payload,) = posted
    assert payload["reply"] == {"in_reply_to_tweet_id": NO_COORD_ID}
    text = payload["text"]
    assert isinstance(text, str)
    assert text.startswith("❌ Nothing saved\n⚠ No coordinate in the post\n")
    assert text.endswith(f"{_GUIDE} (m00004)")  # the guide link and the anti-duplicate tail
    ledger = _ledger(db, NO_COORD_ID)
    assert ledger.outcome == "no_detection"
    assert ledger.reply_post_id == 777


def test_failure_reply_loop_guard_on_replies_to_the_bot(db, linked_owner):
    # The tagged tweet is a reply to the bot; a failure reply would loop on every thanks.
    outcome, _, posted = _run(db, [NO_COORD_ID], reply_to={NO_COORD_ID: BOT_USER_ID})

    assert outcome.outcomes["no_detection"] == 1
    assert posted == []
    ledger = _ledger(db, NO_COORD_ID)
    assert ledger.reply_post_id is None


@pytest.mark.parametrize(
    ("text", "is_reply", "typed"),
    [
        # Not a reply: X wrote no prefix, so every mention is the author's.
        ("@other_analyst @viditbot look at this", False, True),
        # The field shape: four carried mentions, the bot third, then the analyst's sentence.
        (
            "@other_analyst @other_osint @viditbot @ministry_wire "
            "The guy who opens the window is on the third floor",
            True,
            False,
        ),
        # The run reads across newlines as well as spaces.
        ("@other_analyst\n@viditbot\nagreed", True, False),
        # The whole text is the run: the parent settles it.
        ("@other_analyst @viditbot", True, False),
        ("@viditbot", True, False),
        # A mention in the middle of the text, and one at the end: the author
        # typed both.
        ("@other_analyst agreed @viditbot, that is the tower", True, True),
        ("@other_analyst that is the tower @viditbot", True, True),
        # Case is X's to render.
        ("@other_analyst the depot @ViditBot", True, True),
        ("@ViditBot @other_analyst the depot", True, False),
        # The dot-mention: X never writes a period into a prefix, so it ends the run.
        (".@ViditBot 48.123456, 37.654321", True, True),
        # Repeated handle: X deduplicates its reply prefix, so a second occurrence is typed.
        ("@other_analyst @viditbot @viditbot", True, True),
        ("@ViditBot @viditbot", True, True),
        ("@other_analyst @viditbot @other_analyst thanks", True, False),
        # Somebody else's handle, whatever its position.
        ("@other_analyst @ministry_wire the depot", True, False),
        ("", True, False),
    ],
)
def test_tags_bot_reads_who_typed_the_tag(text, is_reply, typed):
    assert tags_bot(text, "viditbot", inherits_prefix=is_reply) is typed


def test_tags_bot_without_the_prefix_rule_answers_the_parent_question():
    # Asks whether the parent mentions the bot anywhere, its own inherited prefix included.
    assert tags_bot("@other_analyst @viditbot relayed", "viditbot", inherits_prefix=False) is True
    assert tags_bot("48.123456, 37.654321 depot", "viditbot", inherits_prefix=False) is False


def test_a_reply_that_only_inherits_the_tag_is_not_a_mention(db, linked_owner):
    # A colleague's post tagged the bot and X opened the analyst's reply with its
    # mentions; no coordinate in the thread. That must not earn a ❌ for a tag they never typed.
    fetched: list[str] = []
    outcome, _, posted = _run(
        db,
        [INHERITED_REPLY_ID],
        parent_of={INHERITED_REPLY_ID: INHERITED_PARENT_ID},
        fetched=fetched,
    )

    assert outcome.outcomes["inherited"] == 1
    assert outcome.outcomes["no_detection"] == 0
    assert outcome.created_event_count == 0
    assert posted == []
    # One post read (the parent's), no reply.
    assert fetched == [INHERITED_PARENT_ID]
    assert db.query(Event).filter(Event.owner_id == linked_owner.id).count() == 0
    ledger = _ledger(db, INHERITED_REPLY_ID)
    assert ledger.outcome == "inherited"
    assert ledger.reply_post_id is None


def test_a_tag_typed_under_someone_elses_post_is_processed(db, linked_owner):
    # Tag typed after the analyst's words: read as a tag; the foreign parent joins nothing.
    outcome, _, posted = _run(
        db,
        [TYPED_UNDER_FOREIGN_ID],
        parent_of={TYPED_UNDER_FOREIGN_ID: INHERITED_PARENT_ID},
    )

    assert outcome.outcomes["inherited"] == 0
    assert outcome.created_event_count == 1
    assert outcome.replies_posted == 1
    event = db.query(Event).filter(Event.owner_id == linked_owner.id).one()
    assert event.detection.from_url == f"https://x.com/{HANDLE}/status/{TYPED_UNDER_FOREIGN_ID}"
    point = to_shape(event.coords)
    assert point.y == pytest.approx(48.123456)
    ledger = _ledger(db, TYPED_UNDER_FOREIGN_ID)
    assert ledger.outcome == "created"
    assert posted


def test_a_bare_tag_under_an_untagged_parent_still_climbs(db, linked_owner):
    # A bare tag under the analyst's own geolocation: the parent tags nobody, so
    # the tag is typed and the climb re-anchors on the coordinate post.
    outcome, _, posted = _run(db, [BARE_TAG_ID], parent_of={BARE_TAG_ID: TWO_POST_PARENT_ID})

    assert outcome.outcomes["inherited"] == 0
    assert outcome.created_event_count == 1
    event = db.query(Event).filter(Event.owner_id == linked_owner.id).one()
    assert event.detection.from_url == f"https://x.com/{HANDLE}/status/{TWO_POST_PARENT_ID}"
    ledger = _ledger(db, BARE_TAG_ID)
    assert ledger.outcome == "created"
    assert posted


def test_a_climb_cut_by_a_parent_x_will_not_serve_says_so(db, linked_owner):
    # "No coordinate" would send the analyst to edit a post that was fine.
    outcome, _, posted = _run(
        db, [CUT_BARE_TAG_ID], parent_of={CUT_BARE_TAG_ID: CUT_SOURCE_REPLY_ID}
    )

    assert outcome.outcomes["no_detection"] == 1
    assert db.query(Event).filter(Event.owner_id == linked_owner.id).all() == []
    (payload,) = posted
    text = payload["text"]
    assert isinstance(text, str)
    assert text.startswith(f"\u274c Nothing saved\n\u26a0 {REFUSAL_MESSAGES[THREAD_TRUNCATED]}\n")
    ledger = _ledger(db, CUT_BARE_TAG_ID)
    assert ledger.outcome == "no_detection"


def test_a_follow_up_under_the_analysts_own_tagged_post_inherits(db, linked_owner):
    # The post above already tagged the bot and was answered: this prefix is not a second tag.
    outcome, _, posted = _run(db, [OWN_FOLLOW_UP_ID], parent_of={OWN_FOLLOW_UP_ID: TAGGED_ID})

    assert outcome.outcomes["inherited"] == 1
    assert outcome.created_event_count == 0
    assert posted == []
    ledger = _ledger(db, OWN_FOLLOW_UP_ID)
    assert ledger.outcome == "inherited"


def test_a_repeated_bot_tag_under_an_already_tagged_post_climbs(db, linked_owner):
    # Analyst re-tags the bot under their own already-tagged post (for example after linking an
    # account): X puts the bot in the reply prefix and the typed mention repeats it.
    outcome, _, posted = _run(
        db, [RETAG_UNDER_TAGGED_ID], parent_of={RETAG_UNDER_TAGGED_ID: TAGGED_ID}
    )

    assert outcome.outcomes["inherited"] == 0
    assert outcome.created_event_count == 1
    event = db.query(Event).filter(Event.owner_id == linked_owner.id).one()
    assert event.detection.from_url == f"https://x.com/{HANDLE}/status/{TAGGED_ID}"
    ledger = _ledger(db, RETAG_UNDER_TAGGED_ID)
    assert ledger.outcome == "created"
    assert posted


def test_an_unreadable_parent_reads_as_an_inherited_tag(db, linked_owner):
    # Parent deleted or protected: silence beats a ❌ for a tag that may not have been meant.
    fetched: list[str] = []
    outcome, _, posted = _run(
        db,
        [ORPHAN_REPLY_ID],
        parent_of={ORPHAN_REPLY_ID: UNREADABLE_PARENT_ID},
        fetched=fetched,
    )

    assert outcome.outcomes["inherited"] == 1
    assert posted == []
    assert fetched == [UNREADABLE_PARENT_ID]
    ledger = _ledger(db, ORPHAN_REPLY_ID)
    assert ledger.outcome == "inherited"


def test_a_parent_read_that_fails_upstream_requeues_the_mention(db, linked_owner):
    # An outage says nothing about the tag: settling ``inherited`` would drop a typed one for good.
    posted: list[dict[str, object]] = []
    with pytest.raises(TweetFetchFailed):
        _run(db, [ORPHAN_REPLY_ID], parent_of={ORPHAN_REPLY_ID: DOWN_PARENT_ID}, posted=posted)

    assert posted == []
    ledger = _ledger(db, ORPHAN_REPLY_ID)
    assert (ledger.status, ledger.outcome, ledger.attempt_count) == ("queued", None, 1)


@pytest.mark.parametrize("cap", ["bot_max_replies_per_hour", "bot_max_replies_per_author_per_hour"])
def test_reply_budget_cap_skips_reply_but_detection_still_lands(db, linked_owner, monkeypatch, cap):
    # Either cap spent: detection is unbilled, so it still lands and only the gesture is skipped.
    monkeypatch.setattr(settings, cap, 0)
    outcome, _, posted = _run(db, [TAGGED_ID])

    assert posted == []
    assert outcome.replies_posted == 0
    assert outcome.created_event_count == 1


def test_inherited_reply_under_ledgered_parent_skips_parent_fetch(db, linked_owner):
    # Once the parent is already in bot_mentions, a prefix-only reply settles as inherited
    # with zero billed X API reads.
    _run(db, [TAGGED_ID])
    fetched: list[str] = []
    outcome, _, posted = _run(
        db,
        [OWN_FOLLOW_UP_ID],
        parent_of={OWN_FOLLOW_UP_ID: TAGGED_ID},
        fetched=fetched,
    )

    assert outcome.outcomes["inherited"] == 1
    assert fetched == []
    assert posted == []


def test_no_account_reply_cap_is_isolated_from_linked_reply_budget(db, linked_owner, monkeypatch):
    # Spending the no_account hourly ceiling never starves linked analysts' replies.
    monkeypatch.setattr(settings, "bot_max_no_account_replies_per_hour", 0)
    monkeypatch.setattr(settings, "bot_max_replies_per_hour", 1)

    unlinked_id = "9100000000000000099"
    fetched: list[str] = []

    def read_handler(_req: httpx.Request) -> httpx.Response:
        return mentions_response(
            [
                {"id": unlinked_id, "author_id": "u_unlinked", "text": _text(TAGGED_ID)},
                {"id": TAGGED_ID, "author_id": "u1", "text": _text(TAGGED_ID)},
            ],
            {"u_unlinked": "stranger_one", "u1": HANDLE},
        )

    extra_posts = {
        **POSTS,
        unlinked_id: x_post_response(
            unlinked_id, "stranger_one", _text(TAGGED_ID), links=_SOURCE_LINKS
        ),
    }

    def _record_fetch(req: httpx.Request) -> httpx.Response | None:
        fetched.append(req.url.params.get("ids", ""))
        return None

    posted: list[dict[str, object]] = []
    try:
        with (
            ingest_client(extra_posts, route=_record_fetch) as syn,
            httpx.Client(transport=httpx.MockTransport(read_handler)) as read,
            write_client(posted) as write,
        ):
            outcome = _pass(db, ingest_client=syn, x_read_client=read, x_write_client=write)

        assert outcome.outcomes["no_account"] == 1
        assert outcome.outcomes["created"] == 1
        assert len(posted) == 1
        assert posted[0]["reply"] == {"in_reply_to_tweet_id": TAGGED_ID}
        # Unlinked author skipped chasing SOURCE_ID (only TAGGED_ID chased it).
        assert fetched.count(SOURCE_ID) == 1
    finally:
        db.query(BotMention).filter(BotMention.mention_post_id == int(unlinked_id)).delete(
            synchronize_session=False
        )
        db.commit()


@pytest.fixture
def _stub_cdn(monkeypatch):
    """Serve any fetched media as a tiny mp4 so the branch runs offline."""

    def _fetch(parsed, **_kwargs):
        return TINY_MP4, "video/mp4"

    monkeypatch.setattr("app.services.bot.fetch_cdn_media", _fetch)
    return _fetch


@pytest.mark.parametrize("mention_id", [MIRROR_TG_ID, MIRROR_X_ID, MIRROR_YT_ID])
def test_a_coordinate_less_mirror_post_refuses_coords_missing(
    db, linked_owner, _stub_cdn, mention_id
):
    """Without coordinates, even a mirror post carrying footage refuses with ``coords_missing``
    and writes no event."""
    outcome, _, posted = _run(db, [mention_id])

    assert outcome.outcomes["no_detection"] == 1
    assert outcome.created_event_count == 0
    assert outcome.replies_posted == 1
    assert db.query(Event).filter(Event.owner_id == linked_owner.id).all() == []

    (payload,) = posted
    assert payload["reply"] == {"in_reply_to_tweet_id": mention_id}
    assert payload["text"].startswith("\u274c Nothing saved\n\u26a0 No coordinate in the post\n")
    ledger = _ledger(db, mention_id)
    assert ledger.outcome == "no_detection"
    assert ledger.created_event_count == 0
    assert ledger.reply_post_id == 777


def test_the_bots_own_post_writes_no_row_and_the_cursor_passes_it(db):
    def handler(_req: httpx.Request) -> httpx.Response:
        return mentions_response(
            [{"id": NO_COORD_ID, "author_id": BOT_USER_ID, "text": "own reply"}],
            {BOT_USER_ID: "viditbot"},
        )

    with (
        httpx.Client(transport=httpx.MockTransport(handler)) as read,
        _ingest_client() as syn,
    ):
        outcome = _pass(db, ingest_client=syn, x_read_client=read)

    assert (outcome.mentions_seen, outcome.queued, outcome.mentions_processed) == (1, 0, 0)
    assert db.query(BotMention).filter(BotMention.mention_post_id == NO_COORD_ID).count() == 0
    cursor = _cursor(db)
    assert cursor is not None and cursor.newest_post_id == int(NO_COORD_ID)


def test_a_prefix_tag_under_the_bots_post_writes_no_row(db, linked_owner):
    # A thread reply under the bot's own reply: X's prefix carried the tag, and
    # the bot's post never types one, so the text settles it with no read.
    fetched: list[str] = []
    outcome, _, posted = _run(
        db,
        [BOT_THREAD_REPLY_ID],
        reply_to={BOT_THREAD_REPLY_ID: BOT_USER_ID},
        parent_of={BOT_THREAD_REPLY_ID: BOT_POST_ID},
        fetched=fetched,
    )

    assert (outcome.mentions_seen, outcome.queued, outcome.mentions_processed) == (1, 0, 0)
    assert fetched == []
    assert posted == []
    assert (
        db.query(BotMention).filter(BotMention.mention_post_id == BOT_THREAD_REPLY_ID).count() == 0
    )


def test_dropped_mentions_raise_no_webhook_gap(db, linked_owner, monkeypatch, caplog):
    monkeypatch.setattr(settings, "x_webhook_enabled", True)

    def handler(_req: httpx.Request) -> httpx.Response:
        return mentions_response(
            [
                {"id": NO_COORD_ID, "author_id": BOT_USER_ID, "text": "own reply"},
                {
                    "id": BOT_THREAD_REPLY_ID,
                    "author_id": "u1",
                    "text": _text(BOT_THREAD_REPLY_ID),
                    "in_reply_to_user_id": BOT_USER_ID,
                    "referenced_tweets": [{"type": "replied_to", "id": BOT_POST_ID}],
                },
            ],
            {BOT_USER_ID: "viditbot", "u1": HANDLE},
        )

    with (
        caplog.at_level(logging.WARNING, logger="app.services.bot"),
        httpx.Client(transport=httpx.MockTransport(handler)) as read,
    ):
        outcome = catch_up(db, x_read_client=read)

    assert (outcome.mentions_seen, outcome.queued) == (2, 0)
    assert not any("webhook gap" in record.getMessage() for record in caplog.records)


def test_poll_flags_a_webhook_gap_for_every_fresh_verdict(db, linked_owner, monkeypatch, caplog):
    """While the webhook is live, a mention the poll handles fresh means the webhook missed it:
    log a warning, whether the pipeline saved a detection or raised."""
    monkeypatch.setattr(settings, "x_webhook_enabled", True)

    with caplog.at_level(logging.WARNING, logger="app.services.bot"):
        _run(db, [TAGGED_ID])

        assert any(
            record.levelno == logging.WARNING
            and "webhook gap" in record.getMessage()
            and TAGGED_ID in record.getMessage()
            for record in caplog.records
        )

        unknown_id = "9100000000000000009"

        def read_handler(_req: httpx.Request) -> httpx.Response:
            return mentions_response(
                [{"id": unknown_id, "author_id": "u1", "text": "@viditbot hello"}], {"u1": HANDLE}
            )

        def syn_handler(_req: httpx.Request) -> httpx.Response:
            # X 5xx: the pipeline raises and the mention ledgers ``failed`` (a 404 or tombstone is ``no_detection``).
            return httpx.Response(500)

        posted: list[dict[str, object]] = []
        try:
            with (
                httpx.Client(transport=httpx.MockTransport(syn_handler)) as syn,
                httpx.Client(transport=httpx.MockTransport(read_handler)) as read,
                write_client(posted) as write,
            ):
                outcome = _pass(db, ingest_client=syn, x_read_client=read, x_write_client=write)

            assert outcome.outcomes["failed"] == 1
            assert any(
                record.levelno == logging.WARNING
                and "webhook gap" in record.getMessage()
                and unknown_id in record.getMessage()
                for record in caplog.records
            )
        finally:
            db.query(BotMention).filter(BotMention.mention_post_id == unknown_id).delete(
                synchronize_session=False
            )
            db.commit()


def test_poll_stays_gap_silent_while_webhook_disabled(db, linked_owner, caplog):
    with caplog.at_level(logging.WARNING, logger="app.services.bot"):
        _run(db, [TAGGED_ID])

    assert not any("webhook gap" in record.getMessage() for record in caplog.records)


def test_unconfigured_bot_refuses_to_run(db, monkeypatch):
    monkeypatch.setattr(settings, "x_bot_bearer_token", "")
    with pytest.raises(BotNotConfigured):
        catch_up(db)


def test_compose_reply_carries_one_line_per_warning_and_stays_in_the_cap(monkeypatch):
    """One ⚠ line per raised code, in table order, and the heaviest reply fits X's
    cap with the event link intact.

    Heaviest is four codes: the footage codes answer one question and the
    empty-source pair never co-occur. Both footage codes are composed because
    the fetch-failed sentence is the longer one.
    """
    event_id = str(uuid.uuid4())
    for frontend_url in (
        settings.frontend_url,
        "https://subdomain.example.org/nested/installation/path",
    ):
        monkeypatch.setattr(settings, "frontend_url", frontend_url)
        expected_url = f"{frontend_url.rstrip('/')}/events/{event_id}"
        for footage in (SOURCE_FOOTAGE_MISSING, SOURCE_FETCH_FAILED):
            heaviest = [
                SEVERAL_COORDINATES,
                footage,
                SOURCE_DATE_UNKNOWN,
                DUPLICATE_MEDIA,
            ]
            text = compose_reply(event_id, detections=3, warnings=heaviest)
            assert text.startswith("✅ 3 drafts saved\n")
            assert [line for line in text.splitlines() if line.startswith("⚠")] == [
                f"⚠ {WARNING_MESSAGES[code]}" for code in heaviest
            ]
            assert text.endswith(f"\n{expected_url}")
            assert reply_weighted_len(text) <= REPLY_MAX_WEIGHTED_LEN

    ambiguous = compose_reply(event_id, detections=2, warnings=[SOURCE_AMBIGUOUS, DUPLICATE_MEDIA])
    assert "Several source links" in ambiguous
    assert "The source served no footage" not in ambiguous and "post date" not in ambiguous
    assert reply_weighted_len(ambiguous) <= REPLY_MAX_WEIGHTED_LEN

    clean = compose_reply(event_id, detections=1, warnings=[])
    assert clean == f"✅ 1 draft saved\n{settings.frontend_url.rstrip('/')}/events/{event_id}"
    assert "⚠" not in clean


def test_compose_failure_reply_without_diagnosis_routes_to_the_maintainers():
    text = compose_failure_reply(mention_id="2081747867450957995")
    assert text.startswith("❌ Nothing saved\n")
    assert "@vidithq" in text
    # Footer intact, then the cap.
    assert text.endswith(f"{_GUIDE} (m57995)")
    assert reply_weighted_len(text) <= REPLY_MAX_WEIGHTED_LEN


def test_compose_failure_reply_carries_one_diagnosis_line_per_reason():
    # Header, one ⚠ diagnosis line and footer; unique per mention, inside the cap.
    for reason, diag in REFUSAL_MESSAGES.items():
        text = compose_failure_reply(reason, mention_id="123456789")
        first, warning, footer = text.splitlines()
        assert first == "❌ Nothing saved"
        assert warning == f"⚠ {diag}"
        assert footer == f"{_GUIDE} (m56789)"
        # The intact footer keeps this honest: an over-cap reply comes back truncated.
        assert reply_weighted_len(text) <= REPLY_MAX_WEIGHTED_LEN
    assert compose_failure_reply("no_such_reason", mention_id="1").startswith("❌ Nothing saved\n")


def test_compose_failure_replies_differ_across_mentions():
    # Same diagnosis, two distinct texts (X 403s a tweet identical to a recent one).
    a = compose_failure_reply("coords_missing", mention_id="1111100001")
    b = compose_failure_reply("coords_missing", mention_id="2222200002")
    assert a != b


def test_reply_weighted_len_counts_each_url_as_23_alongside_weighted_chars():
    short_url = "https://x.com/a"
    long_url = "https://example.org/events/" + "a" * 120
    assert reply_weighted_len(short_url) == 23
    assert reply_weighted_len(long_url) == 23
    assert reply_weighted_len(f"pre {short_url} mid {long_url} post") == (
        len("pre  mid  post") + 46
    )
    # Weight-2 characters (emoji and CJK) keep weight 2 outside URLs.
    assert reply_weighted_len(f"✅ 漢字 {long_url}") == 2 + 1 + 4 + 1 + 23


def test_success_reply_links_the_first_written_event():
    first_id = uuid.uuid4()
    second_id = uuid.uuid4()
    text = _success_reply(Outcome(created=[first_id, second_id], warnings={SEVERAL_COORDINATES: 1}))
    expected_url = f"{settings.frontend_url.rstrip('/')}/events/{first_id}"
    assert text.startswith("✅ 2 drafts saved\n")
    assert f"⚠ {WARNING_MESSAGES[SEVERAL_COORDINATES]}" in text
    assert text.endswith(f"\n{expected_url}")
    assert str(second_id) not in text


def test_within_reply_cap_drops_warnings_first_and_never_splits_urls():
    link = "https://example.org/events/" + "a" * 80

    # Overflowing warnings are dropped from the bottom upward so the link survives intact.
    with_warnings = "\n".join(
        [
            "✅ 2 drafts saved",
            "⚠ " + "w1 " * 40,
            "⚠ " + "w2 " * 40,
            "⚠ " + "w3 " * 40,
            link,
        ]
    )
    dropped = _within_reply_cap(with_warnings)
    assert reply_weighted_len(dropped) <= REPLY_MAX_WEIGHTED_LEN
    assert dropped.endswith(f"\n{link}")
    assert "⚠ w3" not in dropped
    assert "⚠ w1" in dropped

    # Overflowing non-warning header with trailing link preserves the trailing link intact.
    long_header_with_link = f"{'x' * 270}\n{link}"
    preserved_trailing = _within_reply_cap(long_header_with_link)
    assert reply_weighted_len(preserved_trailing) <= REPLY_MAX_WEIGHTED_LEN
    assert preserved_trailing.endswith(f"\n{link}")

    # Inline URL straddling the cap is omitted whole rather than cut in half.
    prefix = "p" * 265 + " "
    inline_straddle = f"{prefix}{link} tail"
    truncated = _within_reply_cap(inline_straddle)
    assert reply_weighted_len(truncated) <= REPLY_MAX_WEIGHTED_LEN
    assert truncated == prefix
    assert "https://" not in truncated


def test_compose_already_published_reply_formats_count_tail_and_cap():
    event_id = str(uuid.uuid4())
    single = compose_already_published_reply(event_id, count=1, mention_id="9100000000000050025")
    assert single == (f"✅ Already published on Vidit\n{app_url(f'/events/{event_id}')} (m50025)")
    assert reply_weighted_len(single) <= REPLY_MAX_WEIGHTED_LEN

    other = compose_already_published_reply(event_id, count=1, mention_id="9100000000000099999")
    assert other != single

    plural = compose_already_published_reply(event_id, count=2, mention_id="9100000000000050025")
    assert plural == (
        f"✅ 2 events already published on Vidit\n{app_url(f'/events/{event_id}')} (m50025)"
    )
    assert reply_weighted_len(plural) <= REPLY_MAX_WEIGHTED_LEN


def test_already_published_detection_replies_with_event_link_and_charges_budget(
    db, linked_owner, monkeypatch
):
    published = make_event(
        db,
        author=linked_owner,
        lat=48.123456,
        lng=37.654321,
        status=STATUS_GEOLOCATED,
        version_no=1,
        source_url=_SOURCE_URL,
    )
    monkeypatch.setattr(settings, "bot_max_replies_per_hour", 1)

    outcome, _, posted = _run(db, [TAGGED_ID])

    assert outcome.created_event_count == 0
    assert outcome.outcomes["skipped"] == 1
    assert outcome.replies_posted == 1
    (payload,) = posted
    assert payload["reply"] == {"in_reply_to_tweet_id": TAGGED_ID}
    assert payload["text"] == (
        f"✅ Already published on Vidit\n{app_url(f'/events/{published.id}')} (m{TAGGED_ID[-5:]})"
    )
    ledger = _ledger(db, TAGGED_ID)
    assert ledger.outcome == "skipped"
    assert ledger.reply_post_id == 777


def test_already_published_detection_respects_reply_budget_cap(
    db, linked_owner, monkeypatch, caplog
):
    make_event(
        db,
        author=linked_owner,
        lat=48.123456,
        lng=37.654321,
        status=STATUS_GEOLOCATED,
        version_no=1,
        source_url=_SOURCE_URL,
    )
    monkeypatch.setattr(settings, "bot_max_replies_per_hour", 0)

    with caplog.at_level(logging.WARNING, logger="app.services.bot"):
        outcome, _, posted = _run(db, [TAGGED_ID])

    assert posted == []
    assert outcome.outcomes["skipped"] == 1
    assert outcome.replies_posted == 0
    ledger = _ledger(db, TAGGED_ID)
    assert ledger.outcome == "skipped"
    assert ledger.reply_post_id is None
    assert any("already-published detection" in rec.message for rec in caplog.records)


def test_multi_coord_already_published_detection_replies_with_count_and_first_link(
    db, linked_owner
):
    multi_id = "9100000000000000095"
    first = make_event(
        db,
        author=linked_owner,
        lat=48.111111,
        lng=37.111111,
        status=STATUS_GEOLOCATED,
        version_no=1,
        source_url=_SOURCE_URL,
    )
    make_event(
        db,
        author=linked_owner,
        lat=48.222222,
        lng=37.222222,
        status=STATUS_GEOLOCATED,
        version_no=1,
        source_url=_SOURCE_URL,
    )

    multi_text = "@viditbot\nTwo hits\n48.111111, 37.111111\n48.222222, 37.222222\nhttps://t.co/src"
    extra_posts = {
        **POSTS,
        multi_id: x_post_response(multi_id, HANDLE, multi_text, links=_SOURCE_LINKS),
    }
    posted: list[dict[str, object]] = []
    try:
        with (
            ingest_client(extra_posts) as syn,
            httpx.Client(
                transport=httpx.MockTransport(
                    lambda _req: mentions_response(
                        [{"id": multi_id, "author_id": "u1", "text": multi_text}],
                        {"u1": HANDLE},
                    )
                )
            ) as read,
            write_client(posted) as write,
        ):
            outcome = _pass(db, ingest_client=syn, x_read_client=read, x_write_client=write)

        assert outcome.created_event_count == 0
        assert outcome.outcomes["skipped"] == 1
        assert outcome.replies_posted == 1
        (payload,) = posted
        assert payload["text"] == (
            f"✅ 2 events already published on Vidit\n"
            f"{app_url(f'/events/{first.id}')} (m{multi_id[-5:]})"
        )
    finally:
        clear_bot_state([multi_id])


@pytest.mark.parametrize("kind", ["closed", "deleted", "withheld", "draft"])
def test_non_published_skipped_detection_stays_silent(db, linked_owner, kind):
    if kind == "draft":
        # Create an unchanged open draft via the bot first, then re-tag under a new mention.
        first_outcome, _, _ = _run(db, [TAGGED_ID])
        assert first_outcome.created_event_count == 1
        second_id = "9100000000000000096"
        extra_posts = {
            **POSTS,
            second_id: x_post_response(second_id, HANDLE, _STRUCT_TEXT, links=_SOURCE_LINKS),
        }
        posted: list[dict[str, object]] = []
        try:
            with (
                ingest_client(extra_posts) as syn,
                httpx.Client(
                    transport=httpx.MockTransport(
                        lambda _req: mentions_response(
                            [
                                {
                                    "id": second_id,
                                    "author_id": "u1",
                                    "text": _STRUCT_TEXT,
                                }
                            ],
                            {"u1": HANDLE},
                        )
                    )
                ) as read,
                write_client(posted) as write,
            ):
                outcome = _pass(db, ingest_client=syn, x_read_client=read, x_write_client=write)
            assert outcome.outcomes["skipped"] == 1
            assert outcome.replies_posted == 0
            assert posted == []
            ledger = _ledger(db, second_id)
            assert ledger.outcome == "skipped"
            assert ledger.reply_post_id is None
        finally:
            clear_bot_state([second_id])
        return

    status = STATUS_CLOSED if kind == "closed" else STATUS_GEOLOCATED
    event = make_event(
        db,
        author=linked_owner,
        lat=48.123456,
        lng=37.654321,
        status=status,
        version_no=1,
        deleted=kind == "deleted",
        source_url=_SOURCE_URL,
    )
    if kind == "withheld":
        event.hidden_at = datetime.now(UTC)
        db.commit()

    outcome, _, posted = _run(db, [TAGGED_ID])

    assert outcome.created_event_count == 0
    assert outcome.outcomes["skipped"] == 1
    assert outcome.replies_posted == 0
    assert posted == []
    ledger = _ledger(db, TAGGED_ID)
    assert ledger.outcome == "skipped"
    assert ledger.reply_post_id is None


def test_post_without_bot_mention_in_own_text_is_dropped_before_queue(db, linked_owner):
    from app.services.x_api import Mention

    unmentioned_id = "9100000000000000097"
    tagged_quote_id = "9100000000000000098"
    unmentioned = Mention(
        tweet_id=unmentioned_id,
        author_id="u1",
        author_handle=HANDLE,
        text="Quoted post commentary 48.123456, 37.654321 https://t.co/src",
    )
    tagged_quote = Mention(
        tweet_id=tagged_quote_id,
        author_id="u1",
        author_handle=HANDLE,
        text="Strike on depot\n48.123456, 37.654321\nhttps://t.co/src\n@ViditBot",
    )
    try:
        assert enqueue_mentions(db, [unmentioned]) == []
        assert (
            db.query(BotMention).filter(BotMention.mention_post_id == int(unmentioned_id)).first()
            is None
        )
        assert enqueue_mentions(db, [tagged_quote]) == [tagged_quote]
        assert (
            db.query(BotMention).filter(BotMention.mention_post_id == int(tagged_quote_id)).count()
            == 1
        )
    finally:
        clear_bot_state([unmentioned_id, tagged_quote_id], unfinished=True)

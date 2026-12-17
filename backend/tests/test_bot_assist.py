"""Tests for X bot `@ViditBot geolocate` and `@ViditBot prove` commands."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from app.config import settings
from app.models.assist_run import AssistRun
from app.models.source import Source
from app.services import assist_client, bot, bot_assist
from app.services.tweet_ingest.records import ParsedMedia, TweetRecord
from app.services.x_api import Mention
from tests._fixtures import TINY_JPEG, clear_bot_state

_TEST_MENTION_IDS = (
    "1867867999123456789",
    "1867868111123456789",
    "1867868222123456789",
    "1867868333123456789",
)


@pytest.fixture(autouse=True)
def _clean_bot_tables():
    clear_bot_state(_TEST_MENTION_IDS, unfinished=True)
    yield
    clear_bot_state(_TEST_MENTION_IDS, unfinished=True)


def _enable_assist(monkeypatch) -> None:
    monkeypatch.setattr(settings, "geolocation_assist_url", "http://assist.internal:8000")
    monkeypatch.setattr(settings, "geolocation_assist_secret", "test-secret")
    monkeypatch.setattr(settings, "geolocation_assist_allowed_usernames", "")
    monkeypatch.setattr(settings, "geolocation_assist_daily_geolocate_limit", 2)
    monkeypatch.setattr(settings, "geolocation_assist_daily_prove_limit", 5)
    monkeypatch.setattr(settings, "geolocation_assist_global_daily_cap", 20)
    monkeypatch.setattr(settings, "geolocation_assist_monthly_budget_usd", 0.0)
    monkeypatch.setattr(settings, "x_bot_handle", "ViditBot")
    monkeypatch.setattr(settings, "x_bot_user_id", "999999")
    monkeypatch.setattr(settings, "x_api_consumer_key", "ck")
    monkeypatch.setattr(settings, "x_api_consumer_secret", "cs")
    monkeypatch.setattr(settings, "x_bot_access_token", "at")
    monkeypatch.setattr(settings, "x_bot_access_token_secret", "ats")


def test_parse_assist_command_variants():
    cmd = bot_assist.parse_assist_command(
        "@osint_feed @ViditBot geolocate near Pokrovsk", "ViditBot"
    )
    assert cmd is not None
    assert cmd.mode == "geolocate"
    assert cmd.note == "near Pokrovsk"
    assert cmd.target is None

    cmd_bare = bot_assist.parse_assist_command("@ViditBot GEOLOCATE", "ViditBot")
    assert cmd_bare is not None
    assert cmd_bare.mode == "geolocate"
    assert cmd_bare.note == ""

    cmd_prove = bot_assist.parse_assist_command(
        "@osint_feed @ViditBot prove 48.2791, 37.1880 camera facing north", "ViditBot"
    )
    assert cmd_prove is not None
    assert cmd_prove.mode == "prove"
    assert cmd_prove.missing_target is False
    assert cmd_prove.target is not None
    assert abs(cmd_prove.target.lat - 48.2791) < 1e-6
    assert abs(cmd_prove.target.lng - 37.1880) < 1e-6

    cmd_prove_missing = bot_assist.parse_assist_command(
        "@ViditBot prove no coords here", "ViditBot"
    )
    assert cmd_prove_missing is not None
    assert cmd_prove_missing.mode == "prove"
    assert cmd_prove_missing.missing_target is True

    # Regular geolocation ingestion mention does not trigger assist.
    assert bot_assist.parse_assist_command("@ViditBot 48.2791, 37.1880", "ViditBot") is None
    assert bot_assist.parse_assist_command("@ViditBot", "ViditBot") is None


def test_x_bot_geolocate_stages_upload_without_publishing_public_source(
    db, regular_user, monkeypatch
):
    _enable_assist(monkeypatch)
    regular_user.x_handle = "analyst_eu"
    db.commit()

    parent_id = "1867867890123456789"
    mention_id = "1867867999123456789"
    parent_record = TweetRecord(
        tweet_id=parent_id,
        handle="osint_feed",
        text="Smoke rising from rail yard east of Pokrovsk.",
        created_at="2024-12-14T09:42:11Z",
        media=[
            ParsedMedia(
                kind="image",
                remote_url="https://pbs.twimg.com/media/sample.jpg",
                origin="op",
            )
        ],
    )
    mention_record = TweetRecord(
        tweet_id=mention_id,
        handle="analyst_eu",
        text="@osint_feed @ViditBot geolocate eastern industrial siding",
        created_at="2024-12-14T09:50:00Z",
        in_reply_to_status_id=parent_id,
    )

    def fake_record_by_id(tid: str, *, handle: str, client=None) -> TweetRecord:
        if tid == mention_id:
            return mention_record
        if tid == parent_id:
            return parent_record
        raise AssertionError(f"Unexpected tweet lookup: {tid}")

    submitted: list[tuple[dict[str, Any], bytes]] = []
    replies: list[tuple[str, str]] = []

    monkeypatch.setattr(bot_assist, "record_by_id", fake_record_by_id)
    monkeypatch.setattr(bot, "record_by_id", fake_record_by_id)
    monkeypatch.setattr(
        bot_assist, "fetch_cdn_media", lambda _m, client=None: (TINY_JPEG, "image/jpeg")
    )
    monkeypatch.setattr(
        assist_client,
        "submit_job",
        lambda req, osa_zip, **_kw: (
            submitted.append((req, osa_zip))
            or assist_client.ProviderSubmitResponse(
                job_id="prov-bot-1",
                mode=req["mode"],
                status="queued",
                created_at=datetime.now(UTC),
            )
        ),
    )
    monkeypatch.setattr(
        bot,
        "post_reply",
        lambda *, text, in_reply_to_tweet_id, credentials, client=None: (
            replies.append((in_reply_to_tweet_id, text)) or "1867868000000000001"
        ),
    )

    mention = Mention(
        tweet_id=mention_id,
        author_id="42",
        author_handle="analyst_eu",
        text=mention_record.text,
        in_reply_to_status_id=parent_id,
        in_reply_to_user_id="777",
    )
    bot.enqueue_mentions(db, [mention])
    outcome = bot.drain_mentions(db)

    assert outcome.mentions_processed == 1
    assert outcome.replies_posted == 1
    assert len(replies) == 1
    assert len(submitted) == 1

    # No public Source is published before the analyst validates the result.
    sources = db.query(Source).filter(Source.owner_id == regular_user.id).all()
    assert sources == []

    runs = db.query(AssistRun).filter(AssistRun.user_id == regular_user.id).all()
    assert len(runs) == 1
    run = runs[0]
    assert run.mode == "geolocate"
    assert run.source_kind == "link"
    assert run.source_id is None
    assert run.source_url == f"https://x.com/osint_feed/status/{parent_id}"
    assert run.source_posted_at is not None
    assert run.title == "Smoke rising from rail yard east of Pokrovsk."
    assert run.context is not None
    assert "Smoke rising from rail yard east of Pokrovsk." in run.context
    assert "eastern industrial siding" in run.context
    # Raw post timestamp stays in source_posted_at, never injected into context prose.
    assert "2024-12-14" not in run.context
    assert f"/assist/{run.id}" in replies[0][1]


def test_x_bot_prove_unlinked_silence_and_quota_preflight(db, regular_user, monkeypatch):
    _enable_assist(monkeypatch)
    regular_user.x_handle = "analyst_eu"
    db.commit()

    parent_id = "1867867890123456789"
    mention_id = "1867868111123456789"
    unlinked_id = "1867868222123456789"

    parent_record = TweetRecord(
        tweet_id=parent_id,
        handle="osint_feed",
        text="Impact near eastern depot.",
        created_at="2024-12-14T09:42:11Z",
        media=[
            ParsedMedia(
                kind="image",
                remote_url="https://pbs.twimg.com/media/sample.jpg",
                origin="op",
            )
        ],
    )
    prove_record = TweetRecord(
        tweet_id=mention_id,
        handle="analyst_eu",
        text="@osint_feed @ViditBot prove 48.2791, 37.1880 camera facing north",
        created_at="2024-12-14T09:55:00Z",
        in_reply_to_status_id=parent_id,
    )

    def fake_record_by_id(tid: str, *, handle: str, client=None) -> TweetRecord:
        if tid == mention_id:
            return prove_record
        return parent_record

    replies: list[str] = []
    monkeypatch.setattr(bot_assist, "record_by_id", fake_record_by_id)
    monkeypatch.setattr(bot, "record_by_id", fake_record_by_id)
    monkeypatch.setattr(
        bot_assist, "fetch_cdn_media", lambda _m, client=None: (TINY_JPEG, "image/jpeg")
    )
    monkeypatch.setattr(
        assist_client,
        "submit_job",
        lambda req, _zip, **_kw: assist_client.ProviderSubmitResponse(
            job_id="prov-bot-prove",
            mode=req["mode"],
            status="queued",
            created_at=datetime.now(UTC),
        ),
    )
    monkeypatch.setattr(
        bot,
        "post_reply",
        lambda *, text, in_reply_to_tweet_id, credentials, client=None: (
            replies.append(text) or "1867868000000000002"
        ),
    )

    bot.enqueue_mentions(
        db,
        [
            Mention(
                tweet_id=unlinked_id,
                author_id="99",
                author_handle="stranger_handle",
                text="@osint_feed @ViditBot geolocate",
                in_reply_to_status_id=parent_id,
                in_reply_to_user_id="777",
            ),
            Mention(
                tweet_id=mention_id,
                author_id="42",
                author_handle="analyst_eu",
                text=prove_record.text,
                in_reply_to_status_id=parent_id,
                in_reply_to_user_id="777",
            ),
        ],
    )
    outcome = bot.drain_mentions(db)

    assert outcome.mentions_processed == 2
    assert outcome.outcomes["no_account"] == 1
    assert outcome.outcomes["created"] == 1
    assert len(replies) == 1
    assert "Proof run started" in replies[0]

    run = db.query(AssistRun).filter(AssistRun.user_id == regular_user.id).one()
    assert run.mode == "prove"
    assert abs((run.target_lat or 0) - 48.2791) < 1e-6
    assert abs((run.target_lng or 0) - 37.1880) < 1e-6
    assert db.query(Source).filter(Source.owner_id == regular_user.id).count() == 0

    # When restricted by allowlist, bot refuses before fetching external media.
    monkeypatch.setattr(settings, "geolocation_assist_allowed_usernames", "other_tester")
    fetch_called = False

    def should_not_fetch(_m, client=None):
        nonlocal fetch_called
        fetch_called = True
        return (TINY_JPEG, "image/jpeg")

    monkeypatch.setattr(bot_assist, "fetch_cdn_media", should_not_fetch)
    run_id, refusal = bot_assist.handle_assist_mention(
        db,
        mention=Mention(
            tweet_id="1867868333123456789",
            author_id="42",
            author_handle="analyst_eu",
            text="@ViditBot geolocate",
            in_reply_to_status_id=parent_id,
            in_reply_to_user_id="777",
        ),
        command=bot_assist.AssistBotCommand(mode="geolocate", note=""),
        owner=regular_user,
        syndication_client=None,
    )
    assert run_id is None
    assert refusal is not None and "restricted" in refusal.lower()
    assert fetch_called is False

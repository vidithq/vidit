"""Tests for X bot `@ViditBot geolocate` and `@ViditBot prove` commands."""

from __future__ import annotations

import io
import zipfile
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from PIL import Image

from app.config import settings
from app.errors import AssistProviderError
from app.models.assist_run import AssistRun
from app.models.source import Source
from app.models.upload import Upload
from app.schemas.assist import ASSIST_CONTEXT_MAX_LENGTH, ASSIST_MAX_MEDIA, AssistClipRange
from app.services import assist_client, bot, bot_assist
from app.services.tweet_ingest.records import ParsedMedia, TweetRecord
from app.services.x_api import Mention
from tests._fixtures import (
    TINY_JPEG,
    TINY_MP4,
    clear_bot_state,
    mock_http_client,
    x_post_response,
)

_TEST_MENTION_IDS = (
    "1867867999123456789",
    "1867868111123456789",
    "1867868222123456789",
    "1867868333123456789",
    "1867868444123456789",
    "1867868555123456789",
    "1867868666123456789",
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
    assert cmd_prove.note == "camera facing north"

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
    # The unlinked author is told where to ask for an account; the linked one gets the run.
    assert len(replies) == 2
    assert replies[0] == bot.compose_no_account_reply(mention_id=unlinked_id)
    assert "Public proof run started" in replies[1]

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
    result = bot_assist.handle_assist_mention(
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
        ingest_client=None,
    )
    assert result.run_id is None
    assert result.refusal is not None and "restricted" in result.refusal.lower()
    assert fetch_called is False


def _shots(count: int) -> assist_client.ProviderShotsResponse:
    return assist_client.ProviderShotsResponse(
        duration_s=4.0 * count,
        shots=[
            assist_client.ProviderShot(
                index=i + 1,
                start_s=4.0 * i,
                end_s=4.0 * (i + 1),
                duration_s=4.0,
                thumbnail_url=f"https://assist.example/shot-{i + 1}.jpg",
            )
            for i in range(count)
        ],
    )


def _drain_video_mention(
    db,
    user,
    monkeypatch,
    *,
    text: str,
    detect_shots,
    parent_author_id: str = "777",
    parent_handle: str = "osint_feed",
    linked: bool = True,
) -> list[str]:
    """Drain one mention under a video post; returns the replies posted."""
    _enable_assist(monkeypatch)
    user.x_handle = "analyst_eu" if linked else None
    db.commit()

    parent_id = "1867868440123456789"
    mention_id = "1867868444123456789"
    records = {
        parent_id: TweetRecord(
            tweet_id=parent_id,
            handle=parent_handle,
            text="Convoy on the bridge, then the depot burning.",
            created_at="2024-12-14T09:42:11Z",
            media=[
                ParsedMedia(
                    kind="video",
                    remote_url="https://video.twimg.com/ext_tw_video/1/vid/720x1280/a.mp4",
                    origin="op",
                )
            ],
        ),
        mention_id: TweetRecord(
            tweet_id=mention_id,
            handle="analyst_eu",
            text=text,
            created_at="2024-12-14T09:50:00Z",
            in_reply_to_status_id=parent_id,
        ),
    }
    replies: list[str] = []

    def fake_record_by_id(tid: str, *, handle: str, client=None) -> TweetRecord:
        return records[tid]

    monkeypatch.setattr(bot_assist, "record_by_id", fake_record_by_id)
    monkeypatch.setattr(bot, "record_by_id", fake_record_by_id)
    monkeypatch.setattr(
        bot_assist, "fetch_cdn_media", lambda _m, client=None: (TINY_MP4, "video/mp4")
    )
    monkeypatch.setattr(assist_client, "detect_shots", detect_shots)
    monkeypatch.setattr(
        assist_client,
        "submit_job",
        lambda req, _zip, **_kw: assist_client.ProviderSubmitResponse(
            job_id="prov-bot-shots",
            mode=req["mode"],
            status="queued",
            created_at=datetime.now(UTC),
        ),
    )
    monkeypatch.setattr(
        bot,
        "post_reply",
        lambda *, text, in_reply_to_tweet_id, credentials, client=None: (
            replies.append(text) or "1867868000000000009"
        ),
    )
    bot.enqueue_mentions(
        db,
        [
            Mention(
                tweet_id=mention_id,
                author_id="42",
                author_handle="analyst_eu",
                text=text,
                in_reply_to_status_id=parent_id,
                in_reply_to_user_id=parent_author_id,
            )
        ],
    )
    assert bot.drain_mentions(db).mentions_processed == 1
    return replies


@pytest.mark.parametrize(
    ("command", "query", "expected_tail"),
    [
        ("geolocate the depot", "mode=geolocate", "&note=the+depot"),
        ("prove 48.2791, 37.1880", "mode=prove", "&lat=48.2791&lng=37.188"),
        (
            "prove 48.2791, 37.1880 facing north",
            "mode=prove",
            "&lat=48.2791&lng=37.188&note=facing+north",
        ),
    ],
)
def test_a_video_of_several_shots_gets_a_shot_selection_link_and_no_run(
    db, regular_user, monkeypatch, command, query, expected_tail
):
    replies = _drain_video_mention(
        db,
        regular_user,
        monkeypatch,
        text=f"@osint_feed @ViditBot {command}",
        detect_shots=lambda _data, **_kw: _shots(3),
    )

    assert db.query(AssistRun).filter(AssistRun.user_id == regular_user.id).count() == 0
    assert db.query(Upload).filter(Upload.uploader_id == regular_user.id).count() == 0
    [reply] = replies
    head, link = reply.split("\n")
    assert head == f"⚠ Several shots detected: pick the ones to {command.split()[0]}"
    source = "source_url=https%3A%2F%2Fx.com%2Fosint_feed%2Fstatus%2F1867868440123456789"
    assert link.startswith(f"{settings.frontend_url.rstrip('/')}/assist?{query}&{source}")
    assert link.endswith(expected_tail)


def _provider_down(_data, **_kw):
    raise AssistProviderError("Could not reach the geolocation assist provider.")


@pytest.mark.parametrize("detect_shots", [lambda _data, **_kw: _shots(1), _provider_down])
def test_a_one_shot_or_uncut_video_starts_the_run_on_the_whole_file(
    db, regular_user, monkeypatch, detect_shots
):
    replies = _drain_video_mention(
        db,
        regular_user,
        monkeypatch,
        text="@osint_feed @ViditBot geolocate",
        detect_shots=detect_shots,
    )

    run = db.query(AssistRun).filter(AssistRun.user_id == regular_user.id).one()
    assert replies == [
        f"✅ Public geolocation run started\n{settings.frontend_url.rstrip('/')}/assist/{run.id}"
    ]


def _one_shot(_data, **_kw):
    return _shots(1)


def test_a_bare_tag_under_another_authors_post_starts_a_geolocation_run(
    db, regular_user, monkeypatch
):
    replies = _drain_video_mention(
        db, regular_user, monkeypatch, text="@osint_feed @ViditBot", detect_shots=_one_shot
    )

    run = db.query(AssistRun).filter(AssistRun.user_id == regular_user.id).one()
    assert run.mode == "geolocate"
    assert run.source_url == "https://x.com/osint_feed/status/1867868440123456789"
    assert replies == [
        f"✅ Public geolocation run started\n{settings.frontend_url.rstrip('/')}/assist/{run.id}"
    ]


@pytest.mark.parametrize(
    ("text", "parent_author_id", "parent_handle"),
    [
        # A typed sentence must not spend a run.
        ("@osint_feed @ViditBot nice find", "777", "osint_feed"),
        # A coordinate is a geolocation to import.
        ("@osint_feed @ViditBot 48.2791, 37.1880", "777", "osint_feed"),
        # Under the analyst's own post, a bare tag climbs to the coordinate.
        ("@analyst_eu @ViditBot", "42", "analyst_eu"),
    ],
)
def test_only_a_bare_tag_under_another_author_is_an_implicit_geolocate(
    db, regular_user, monkeypatch, text, parent_author_id, parent_handle
):
    _enable_assist(monkeypatch)
    mention = Mention(
        tweet_id="1867868444123456789",
        author_id="42",
        author_handle="analyst_eu",
        text=text,
        in_reply_to_status_id="1867868440123456789",
        in_reply_to_user_id=parent_author_id,
    )

    assert bot_assist.implicit_geolocate_command(mention, bot_user_id="999999") is None


def test_a_bare_tag_is_no_command_without_a_parent_under_the_bot_or_with_assist_off(monkeypatch):
    _enable_assist(monkeypatch)

    def command(**overrides: Any) -> bot_assist.AssistBotCommand | None:
        fields: dict[str, Any] = {
            "tweet_id": "1867868444123456789",
            "author_id": "42",
            "author_handle": "analyst_eu",
            "text": "@osint_feed @ViditBot",
            "in_reply_to_status_id": "1867868440123456789",
            "in_reply_to_user_id": "777",
        }
        return bot_assist.implicit_geolocate_command(
            Mention(**(fields | overrides)), bot_user_id="999999"
        )

    assert command() == bot_assist.AssistBotCommand(mode="geolocate", note="")
    assert command(in_reply_to_status_id=None, in_reply_to_user_id=None) is None
    assert command(in_reply_to_user_id=None) is None
    assert command(in_reply_to_user_id="999999") is None
    monkeypatch.setattr(settings, "geolocation_assist_url", "")
    assert command() is None


def test_a_bare_tag_from_an_unlinked_author_is_told_to_ask_for_an_account(
    db, regular_user, monkeypatch
):
    replies = _drain_video_mention(
        db,
        regular_user,
        monkeypatch,
        text="@osint_feed @ViditBot",
        detect_shots=_one_shot,
        linked=False,
    )

    assert db.query(AssistRun).count() == 0
    assert replies == [bot.compose_no_account_reply(mention_id="1867868444123456789")]


def test_an_assist_refusal_reply_names_the_reason_and_links_the_guide():
    reason = "No photo or video found on the parent or quoted post."
    first, warning, footer = bot.compose_assist_failure_reply(
        reason, mention_id="123456789"
    ).splitlines()

    assert first == "❌ Assist run not started"
    assert warning == f"⚠ {reason}"
    assert footer == f"{settings.frontend_url.rstrip('/')}/bot (m56789)"


def test_the_bot_context_orders_the_post_the_note_then_the_posts_it_names():
    quoted_id = "1780000000000000001"

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["ids"] == quoted_id
        return httpx.Response(
            200, json=x_post_response(quoted_id, "origin", "Blast at the plant in Smallville.")
        )

    post = bot_assist._SourcePostCandidate(
        source_url="https://x.com/osint_feed/status/1790000000000000000",
        handle="osint_feed",
        text="Explosions overnight.",
        media=(),
        quoted_status_id=quoted_id,
    )
    client = mock_http_client(handler)
    try:
        context = bot_assist._compose_context(post, "seen from the east", client=client)
    finally:
        client.close()
    assert context == (
        "Source post (@osint_feed): Explosions overnight.\n\n"
        "Analyst note: seen from the east\n\n"
        "Quoted post: Blast at the plant in Smallville."
    )


@pytest.mark.parametrize(
    ("text", "expected_ranges", "expected_note"),
    [
        (
            "@ViditBot geolocate 0:12-0:24 near Pokrovsk",
            (AssistClipRange(start_s=12.0, end_s=24.0),),
            "near Pokrovsk",
        ),
        (
            "@ViditBot geolocate 0:40-0:52, 0:12-0:24 eastern rail yard",
            (
                AssistClipRange(start_s=12.0, end_s=24.0),
                AssistClipRange(start_s=40.0, end_s=52.0),
            ),
            "eastern rail yard",
        ),
        (
            "@ViditBot geolocate 0:12-0:24 and 0:40-0:52",
            (
                AssistClipRange(start_s=12.0, end_s=24.0),
                AssistClipRange(start_s=40.0, end_s=52.0),
            ),
            "",
        ),
        (
            "@ViditBot geolocate the location between the timestamps 00:12 and 00:24",
            (AssistClipRange(start_s=12.0, end_s=24.0),),
            "the location",
        ),
        (
            "@ViditBot geolocate from 1:02:05 to 1:02:20 bridge south of town",
            (AssistClipRange(start_s=3725.0, end_s=3740.0),),
            "bridge south of town",
        ),
        (
            "@ViditBot geolocate 0:12.5 -> 0:24.5",
            (AssistClipRange(start_s=12.5, end_s=24.5),),
            "",
        ),
        (
            "@ViditBot geolocate filmed between 14:00 and 14:15 UTC near river",
            (),
            "filmed between 14:00 and 14:15 UTC near river",
        ),
        (
            "@ViditBot geolocate seen at 14:30 near river",
            (),
            "seen at 14:30 near river",
        ),
    ],
)
def test_parse_assist_command_clip_ranges(text, expected_ranges, expected_note):
    cmd = bot_assist.parse_assist_command(text, "ViditBot")
    assert cmd is not None
    assert cmd.clip_error is None
    assert cmd.clip_ranges == expected_ranges
    assert cmd.note == expected_note


def test_parse_assist_command_prove_with_clip_ranges():
    cmd = bot_assist.parse_assist_command(
        "@osint_feed @ViditBot prove 48.2791, 37.1880 0:10-0:22 camera facing north",
        "ViditBot",
    )
    assert cmd is not None
    assert cmd.mode == "prove"
    assert cmd.clip_error is None
    assert cmd.target is not None
    assert abs(cmd.target.lat - 48.2791) < 1e-6
    assert abs(cmd.target.lng - 37.1880) < 1e-6
    assert cmd.clip_ranges == (AssistClipRange(start_s=10.0, end_s=22.0),)
    assert cmd.note == "camera facing north"


@pytest.mark.parametrize(
    ("text", "expected_fragment"),
    [
        ("@ViditBot geolocate 0:30-0:10", "after start time"),
        ("@ViditBot geolocate 0:10-0:10", "after start time"),
        ("@ViditBot geolocate 0:10-0:25, 0:20-0:30", "overlap"),
        ("@ViditBot geolocate 0:75-0:90", "Invalid timestamp"),
        ("@ViditBot geolocate 0:00-10:01", "10 minutes"),
        (
            "@ViditBot geolocate " + " ".join(f"{i}:00-{i}:10" for i in range(21)),
            "at most 20",
        ),
    ],
)
def test_parse_assist_command_rejects_invalid_clip_ranges(text, expected_fragment):
    cmd = bot_assist.parse_assist_command(text, "ViditBot")
    assert cmd is not None
    assert cmd.clip_ranges == ()
    assert cmd.clip_error is not None
    assert expected_fragment in cmd.clip_error


def test_video_with_explicit_timestamps_skips_shot_detection_and_trims(
    db, regular_user, monkeypatch
):
    detect_called = False

    def fail_if_called(_data, **_kw):
        nonlocal detect_called
        detect_called = True
        return _shots(3)

    submitted: list[dict[str, Any]] = []
    _enable_assist(monkeypatch)
    regular_user.x_handle = "analyst_eu"
    db.commit()

    parent_id = "1867868440123456789"
    mention_id = "1867868444123456789"
    text = "@osint_feed @ViditBot geolocate 0:12-0:24, 0:40-0:52 eastern rail yard"
    records = {
        parent_id: TweetRecord(
            tweet_id=parent_id,
            handle="osint_feed",
            text="Compilation from the front.",
            created_at="2024-12-14T09:42:11Z",
            media=[
                ParsedMedia(
                    kind="video",
                    remote_url="https://video.twimg.com/ext_tw_video/1/vid/720x1280/a.mp4",
                    origin="op",
                )
            ],
        ),
        mention_id: TweetRecord(
            tweet_id=mention_id,
            handle="analyst_eu",
            text=text,
            created_at="2024-12-14T09:50:00Z",
            in_reply_to_status_id=parent_id,
        ),
    }
    replies: list[str] = []
    monkeypatch.setattr(bot_assist, "record_by_id", lambda tid, **_kw: records[tid])
    monkeypatch.setattr(bot, "record_by_id", lambda tid, **_kw: records[tid])
    monkeypatch.setattr(
        bot_assist, "fetch_cdn_media", lambda _m, client=None: (TINY_MP4, "video/mp4")
    )
    monkeypatch.setattr(assist_client, "detect_shots", fail_if_called)
    monkeypatch.setattr(
        assist_client,
        "submit_job",
        lambda req, _zip, **_kw: (
            submitted.append(req)
            or assist_client.ProviderSubmitResponse(
                job_id="prov-bot-clips",
                mode=req["mode"],
                status="queued",
                created_at=datetime.now(UTC),
            )
        ),
    )
    monkeypatch.setattr(
        bot,
        "post_reply",
        lambda *, text, **_kw: replies.append(text) or "1867868000000000010",
    )

    bot.enqueue_mentions(
        db,
        [
            Mention(
                tweet_id=mention_id,
                author_id="42",
                author_handle="analyst_eu",
                text=text,
                in_reply_to_status_id=parent_id,
                in_reply_to_user_id="777",
            )
        ],
    )
    assert bot.drain_mentions(db).mentions_processed == 1
    assert detect_called is False
    assert len(submitted) == 1
    assert submitted[0]["clip_ranges"] == [
        {"start_s": 12.0, "end_s": 24.0},
        {"start_s": 40.0, "end_s": 52.0},
    ]

    run = db.query(AssistRun).filter(AssistRun.user_id == regular_user.id).one()
    assert run.context is not None
    assert "Analyst note: eastern rail yard" in run.context
    assert "0:12" not in run.context
    assert "0:40" not in run.context
    assert replies == [
        f"✅ Public geolocation run started (0:12 -> 0:24, 0:40 -> 0:52)\n"
        f"{settings.frontend_url.rstrip('/')}/assist/{run.id}"
    ]


def test_timestamps_on_a_photo_refuse_before_media_download(db, regular_user, monkeypatch):
    _enable_assist(monkeypatch)
    regular_user.x_handle = "analyst_eu"
    db.commit()

    parent_id = "1867867890123456789"
    mention_id = "1867868333123456789"
    records = {
        parent_id: TweetRecord(
            tweet_id=parent_id,
            handle="osint_feed",
            text="Still photo of the bridge.",
            created_at="2024-12-14T09:42:11Z",
            media=[
                ParsedMedia(
                    kind="image",
                    remote_url="https://pbs.twimg.com/media/sample.jpg",
                    origin="op",
                )
            ],
        ),
        mention_id: TweetRecord(
            tweet_id=mention_id,
            handle="analyst_eu",
            text="@osint_feed @ViditBot geolocate 0:12-0:24",
            created_at="2024-12-14T09:50:00Z",
            in_reply_to_status_id=parent_id,
        ),
    }
    fetch_called = False

    def should_not_fetch(_m, client=None):
        nonlocal fetch_called
        fetch_called = True
        return (TINY_JPEG, "image/jpeg")

    monkeypatch.setattr(bot_assist, "record_by_id", lambda tid, **_kw: records[tid])
    monkeypatch.setattr(bot_assist, "fetch_cdn_media", should_not_fetch)

    cmd = bot_assist.parse_assist_command(records[mention_id].text, "ViditBot")
    assert cmd is not None
    result = bot_assist.handle_assist_mention(
        db,
        mention=Mention(
            tweet_id=mention_id,
            author_id="42",
            author_handle="analyst_eu",
            text=records[mention_id].text,
            in_reply_to_status_id=parent_id,
            in_reply_to_user_id="777",
        ),
        command=cmd,
        owner=regular_user,
        ingest_client=None,
    )
    assert result.run_id is None
    assert result.refusal == "Video timestamps can only be used on video footage."
    assert fetch_called is False


def test_compose_assist_reply_summarizes_three_or_more_clips():
    ranges = (
        AssistClipRange(start_s=0.0, end_s=5.0),
        AssistClipRange(start_s=10.0, end_s=15.0),
        AssistClipRange(start_s=20.0, end_s=25.0),
    )
    reply = bot.compose_assist_reply("run-1", mode="geolocate", clip_ranges=ranges)
    assert reply.startswith("✅ Public geolocation run started (3 clips)\n")


def test_compose_context_preserves_long_analyst_note():
    long_note = "N" * (ASSIST_CONTEXT_MAX_LENGTH - 80)
    post = bot_assist._SourcePostCandidate(
        source_url="https://x.com/osint_feed/status/1790000000000000000",
        handle="osint_feed",
        text="S" * 1200,
        media=(),
    )
    context = bot_assist._compose_context(post, long_note, client=None)
    assert context is not None
    assert len(context) <= ASSIST_CONTEXT_MAX_LENGTH
    assert f"Analyst note: {long_note}" in context


def _jpeg_bytes(color: tuple[int, int, int]) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), color=color).save(buf, format="JPEG")
    return buf.getvalue()


def test_select_source_media_caps_count_and_keeps_one_video_in_order():
    items = (
        ParsedMedia(kind="image", remote_url="https://pbs.twimg.com/media/1.jpg", origin="op"),
        ParsedMedia(kind="video", remote_url="https://video.twimg.com/v1.mp4", origin="op"),
        ParsedMedia(kind="video", remote_url="https://video.twimg.com/v2.mp4", origin="op"),
        *(
            ParsedMedia(
                kind="image",
                remote_url=f"https://pbs.twimg.com/media/{i}.jpg",
                origin="op",
            )
            for i in range(2, ASSIST_MAX_MEDIA + 4)
        ),
    )

    selected = bot_assist._select_source_media(items)
    assert len(selected) == ASSIST_MAX_MEDIA
    assert [m.kind for m in selected].count("video") == 1
    assert selected[0].remote_url == "https://pbs.twimg.com/media/1.jpg"
    assert selected[1].remote_url == "https://video.twimg.com/v1.mp4"
    assert selected[2].remote_url == "https://pbs.twimg.com/media/2.jpg"


def test_x_bot_geolocate_attaches_all_photos_from_multi_photo_post(db, regular_user, monkeypatch):
    _enable_assist(monkeypatch)
    regular_user.x_handle = "analyst_eu"
    db.commit()

    parent_id = "1867867890123456789"
    mention_id = "1867867999123456789"
    url_1 = "https://pbs.twimg.com/media/closeup.jpg"
    url_2 = "https://pbs.twimg.com/media/wide.jpg"
    parent_record = TweetRecord(
        tweet_id=parent_id,
        handle="osint_feed",
        text="Fire in the forest, close-up and wide view.",
        created_at="2024-12-14T09:42:11Z",
        media=[
            ParsedMedia(kind="image", remote_url=url_1, origin="op"),
            ParsedMedia(kind="image", remote_url=url_2, origin="op"),
        ],
    )
    mention_record = TweetRecord(
        tweet_id=mention_id,
        handle="analyst_eu",
        text="@osint_feed @ViditBot geolocate",
        created_at="2024-12-14T09:50:00Z",
        in_reply_to_status_id=parent_id,
    )

    records = {parent_id: parent_record, mention_id: mention_record}
    media_bytes = {
        url_1: (_jpeg_bytes((200, 40, 40)), "image/jpeg"),
        url_2: (_jpeg_bytes((40, 120, 220)), "image/jpeg"),
    }
    submitted: list[bytes] = []

    monkeypatch.setattr(bot_assist, "record_by_id", lambda tid, **_kw: records[tid])
    monkeypatch.setattr(bot, "record_by_id", lambda tid, **_kw: records[tid])
    monkeypatch.setattr(
        bot_assist, "fetch_cdn_media", lambda m, client=None: media_bytes[m.remote_url]
    )
    monkeypatch.setattr(
        assist_client,
        "submit_job",
        lambda req, osa_zip, **_kw: (
            submitted.append(osa_zip)
            or assist_client.ProviderSubmitResponse(
                job_id="prov-bot-multi",
                mode=req["mode"],
                status="queued",
                created_at=datetime.now(UTC),
            )
        ),
    )
    monkeypatch.setattr(
        bot,
        "post_reply",
        lambda **_kw: "1867868000000000011",
    )

    bot.enqueue_mentions(
        db,
        [
            Mention(
                tweet_id=mention_id,
                author_id="42",
                author_handle="analyst_eu",
                text=mention_record.text,
                in_reply_to_status_id=parent_id,
                in_reply_to_user_id="777",
            )
        ],
    )
    assert bot.drain_mentions(db).mentions_processed == 1
    assert len(submitted) == 1

    run = db.query(AssistRun).filter(AssistRun.user_id == regular_user.id).one()
    assert len(run.source_media or []) == 2
    with zipfile.ZipFile(io.BytesIO(submitted[0])) as archive:
        file_names = [name for name in archive.namelist() if name.startswith("files/")]
    assert len(file_names) == 2


def test_mixed_photo_and_multi_shot_video_defers_without_staging_uploads(
    db, regular_user, monkeypatch
):
    _enable_assist(monkeypatch)
    regular_user.x_handle = "analyst_eu"
    db.commit()

    parent_id = "1867868440123456789"
    mention_id = "1867868444123456789"
    photo_url = "https://pbs.twimg.com/media/scene.jpg"
    video_url = "https://video.twimg.com/ext_tw_video/1/vid/720x1280/a.mp4"
    records = {
        parent_id: TweetRecord(
            tweet_id=parent_id,
            handle="osint_feed",
            text="Photo and compilation clip.",
            created_at="2024-12-14T09:42:11Z",
            media=[
                ParsedMedia(kind="image", remote_url=photo_url, origin="op"),
                ParsedMedia(kind="video", remote_url=video_url, origin="op"),
            ],
        ),
        mention_id: TweetRecord(
            tweet_id=mention_id,
            handle="analyst_eu",
            text="@osint_feed @ViditBot geolocate",
            created_at="2024-12-14T09:50:00Z",
            in_reply_to_status_id=parent_id,
        ),
    }

    monkeypatch.setattr(bot_assist, "record_by_id", lambda tid, **_kw: records[tid])
    monkeypatch.setattr(
        bot_assist,
        "fetch_cdn_media",
        lambda m, client=None: (
            (TINY_JPEG, "image/jpeg") if m.kind == "image" else (TINY_MP4, "video/mp4")
        ),
    )
    monkeypatch.setattr(assist_client, "detect_shots", lambda _data, **_kw: _shots(3))

    result = bot_assist.handle_assist_mention(
        db,
        mention=Mention(
            tweet_id=mention_id,
            author_id="42",
            author_handle="analyst_eu",
            text="@osint_feed @ViditBot geolocate",
            in_reply_to_status_id=parent_id,
            in_reply_to_user_id="777",
        ),
        command=bot_assist.AssistBotCommand(mode="geolocate", note=""),
        owner=regular_user,
        ingest_client=None,
    )
    assert result.run_id is None
    assert result.shots_source_url == f"https://x.com/osint_feed/status/{parent_id}"
    assert db.query(Upload).filter(Upload.uploader_id == regular_user.id).count() == 0


def test_x_bot_deduplicates_iso_mentions_and_keeps_distinct_notes_separate(
    db, regular_user, second_user, monkeypatch
):
    _enable_assist(monkeypatch)
    regular_user.x_handle = "analyst_one"
    second_user.x_handle = "analyst_two"
    db.commit()

    parent_id = "1867867890123456789"
    m1_id = "1867867999123456789"
    m2_id = "1867868555123456789"
    m3_id = "1867868666123456789"
    m4_id = "1867868333123456789"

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
    records = {
        parent_id: parent_record,
        m1_id: TweetRecord(
            tweet_id=m1_id,
            handle="analyst_one",
            text="@osint_feed @ViditBot",
            created_at="2024-12-14T09:50:00Z",
            in_reply_to_status_id=parent_id,
        ),
        m2_id: TweetRecord(
            tweet_id=m2_id,
            handle="analyst_two",
            text="@osint_feed @ViditBot geolocate",
            created_at="2024-12-14T09:51:00Z",
            in_reply_to_status_id=parent_id,
        ),
        m3_id: TweetRecord(
            tweet_id=m3_id,
            handle="analyst_two",
            text="@osint_feed @ViditBot geolocate near the northern bridge",
            created_at="2024-12-14T09:52:00Z",
            in_reply_to_status_id=parent_id,
        ),
        m4_id: TweetRecord(
            tweet_id=m4_id,
            handle="analyst_two",
            text="@osint_feed @ViditBot",
            created_at="2024-12-14T09:55:00Z",
            in_reply_to_status_id=parent_id,
        ),
    }

    submitted: list[dict[str, Any]] = []
    replies: list[tuple[str, str]] = []
    monkeypatch.setattr(bot_assist, "record_by_id", lambda tid, **_kw: records[tid])
    monkeypatch.setattr(bot, "record_by_id", lambda tid, **_kw: records[tid])
    monkeypatch.setattr(
        bot_assist, "fetch_cdn_media", lambda _m, client=None: (TINY_JPEG, "image/jpeg")
    )
    monkeypatch.setattr(
        assist_client,
        "submit_job",
        lambda req, _zip, **_kw: (
            submitted.append(req)
            or assist_client.ProviderSubmitResponse(
                job_id=f"prov-bot-dedup-{len(submitted)}",
                mode=req["mode"],
                status="queued",
                created_at=datetime.now(UTC),
            )
        ),
    )
    monkeypatch.setattr(
        bot,
        "post_reply",
        lambda *, text, in_reply_to_tweet_id, **_kw: (
            replies.append((in_reply_to_tweet_id, text)) or f"18678680000000000{len(replies):02d}"
        ),
    )

    bot.enqueue_mentions(
        db,
        [
            Mention(
                tweet_id=m1_id,
                author_id="41",
                author_handle="analyst_one",
                text=records[m1_id].text,
                in_reply_to_status_id=parent_id,
                in_reply_to_user_id="777",
            ),
            Mention(
                tweet_id=m2_id,
                author_id="42",
                author_handle="analyst_two",
                text=records[m2_id].text,
                in_reply_to_status_id=parent_id,
                in_reply_to_user_id="777",
            ),
            Mention(
                tweet_id=m3_id,
                author_id="42",
                author_handle="analyst_two",
                text=records[m3_id].text,
                in_reply_to_status_id=parent_id,
                in_reply_to_user_id="777",
            ),
        ],
    )
    outcome = bot.drain_mentions(db)
    assert outcome.mentions_processed == 3
    assert outcome.outcomes["created"] == 2
    assert outcome.outcomes["skipped"] == 1
    assert len(submitted) == 2

    run1 = db.query(AssistRun).filter(AssistRun.user_id == regular_user.id).one()
    run2 = db.query(AssistRun).filter(AssistRun.user_id == second_user.id).one()
    assert replies[0] == (
        m1_id,
        f"✅ Public geolocation run started\n{settings.frontend_url.rstrip('/')}/assist/{run1.id}",
    )
    assert replies[1] == (
        m2_id,
        f"⚠ Geolocation run already in progress by {regular_user.username}\n"
        f"{settings.frontend_url.rstrip('/')}/assist/{run1.id} (m{m2_id[-5:]})",
    )
    assert replies[2] == (
        m3_id,
        f"✅ Public geolocation run started\n"
        f"⚠ {regular_user.username} already has a run in progress on this source "
        f"(different context): {settings.frontend_url.rstrip('/')}/assist/{run1.id}\n"
        f"Your run: {settings.frontend_url.rstrip('/')}/assist/{run2.id}",
    )

    # Mark run1 succeeded with place and verify the reused reply uses the completed copy.
    run1.status = "succeeded"
    run1.outcome = "place"
    db.commit()

    # Same author tagging again gets the own-run copy; another analyst gets the by-<author> copy.
    own_m_id = "1867868111123456789"
    records[own_m_id] = TweetRecord(
        tweet_id=own_m_id,
        handle="analyst_one",
        text="@osint_feed @ViditBot",
        created_at="2024-12-14T09:54:00Z",
        in_reply_to_status_id=parent_id,
    )
    bot.enqueue_mentions(
        db,
        [
            Mention(
                tweet_id=own_m_id,
                author_id="41",
                author_handle="analyst_one",
                text=records[own_m_id].text,
                in_reply_to_status_id=parent_id,
                in_reply_to_user_id="777",
            ),
            Mention(
                tweet_id=m4_id,
                author_id="42",
                author_handle="analyst_two",
                text=records[m4_id].text,
                in_reply_to_status_id=parent_id,
                in_reply_to_user_id="777",
            ),
        ],
    )
    outcome2 = bot.drain_mentions(db)
    assert outcome2.outcomes["skipped"] == 2
    assert len(submitted) == 2
    assert replies[3] == (
        own_m_id,
        f"⚠ You already geolocated this source\n"
        f"{settings.frontend_url.rstrip('/')}/assist/{run1.id} (m{own_m_id[-5:]})",
    )
    assert replies[4] == (
        m4_id,
        f"⚠ Already geolocated by {regular_user.username}\n"
        f"{settings.frontend_url.rstrip('/')}/assist/{run1.id} (m{m4_id[-5:]})",
    )

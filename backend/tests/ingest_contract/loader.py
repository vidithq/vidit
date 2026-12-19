"""Load typology fixtures and assemble them into records / a test archive.

A typology ships ``body.json`` (the X API lookup response for the post, or raw archive
entries under ``thread`` for archive-only shapes), ``expected.json``, and the response for
any further post the acquisition reads: ``parent_<id>.json`` (reply parent),
``quoted_<id>.json`` (quoted post), ``chased_<id>.json`` (linked status), plus
``embed.html`` (linked Telegram post). :func:`ingest_client` serves them and X's not-found
answer elsewhere, so every path runs offline.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.services.tweet_ingest import Detection, Resolution, acquire_thread, read_tweets, stitch
from app.services.tweet_ingest.records import TweetRecord
from app.services.tweet_ingest.urls import TELEGRAM_HOST_RE
from tests import _fixtures
from tests._fixtures import TINY_JPEG, TINY_MP4, write_archive_js

FIXTURES_DIR = Path(__file__).parent / "fixtures"

# Twitter's archive ``created_at`` format.
_TWITTER_TIME_FMT = "%a %b %d %H:%M:%S %z %Y"


def typology_names() -> list[str]:
    return sorted(p.name for p in FIXTURES_DIR.iterdir() if p.is_dir())


def load_body(typology: str) -> dict[str, Any]:
    return json.loads((FIXTURES_DIR / typology / "body.json").read_text(encoding="utf-8"))


def load_expected(typology: str) -> dict[str, Any]:
    return json.loads((FIXTURES_DIR / typology / "expected.json").read_text(encoding="utf-8"))


def load_embed(typology: str) -> str | None:
    """The Telegram embed the typology ships, or ``None``.

    Also read by ``tests/test_bot.py`` so the bot's Telegram payload and the catalogue's cannot drift.
    """
    embed = FIXTURES_DIR / typology / "embed.html"
    return embed.read_text(encoding="utf-8") if embed.is_file() else None


def typologies_for_path(path: str) -> list[str]:
    """Every typology one entry path runs.

    A typology is in unless its ``expected.json`` carries ``paths.<path>.skip`` with a
    reason, so a newly added typology enters every entry's run by default.
    """
    return [
        typology
        for typology in typology_names()
        if "skip" not in load_expected(typology).get("paths", {}).get(path, {})
    ]


def load_chased(typology: str, tweet_id: str) -> dict[str, Any]:
    return json.loads(
        (FIXTURES_DIR / typology / f"chased_{tweet_id}.json").read_text(encoding="utf-8")
    )


def expected_for_path(typology: str, path: str) -> dict[str, Any]:
    """``expected.json`` as one entry path sees it.

    The shared top level is the whole answer; a ``paths.<path>`` block holds only that
    entry's own vocabulary (the bot's failure reason) or a ``skip``.
    """
    expected = load_expected(typology)
    overrides = expected.get("paths", {}).get(path, {})
    return {**expected, **overrides}


def secondary_sources_of(detection: Detection) -> list[dict[str, Any]]:
    """A detection's mirrors and context links in ``expected.json``'s shape."""
    return [
        {
            "url": extra.url,
            "role": extra.role,
            "capture_device": extra.capture_device,
            "title": extra.title,
            "posted_at": extra.posted_at.isoformat() if extra.posted_at else None,
        }
        for extra in detection.secondary_sources
    ]


def media_roles(media: list[Any]) -> list[list[str]]:
    return [[m.kind, m.origin] for m in media]


def assert_resolution_matches(typology: str, path: str, resolution: Resolution) -> None:
    """Assert one entry's resolution answers the typology's expectation.

    One detection per coordinate, in order, each carrying the coordinate, the head post it
    anchors on when the expectation names one, the title, source, mirrors and context links,
    warnings and media split the expectation names. ``paths.<path>.reason`` pins that entry's refusal.
    """
    block = load_expected(typology).get("paths", {}).get(path, {})
    expected = expected_for_path(typology, path)

    assert len(resolution.detections) == len(expected["coords"]), typology
    if "reason" in block:
        assert resolution.reason == block["reason"], typology
    for detection, (lat, lng) in zip(resolution.detections, expected["coords"], strict=True):
        assert detection.coordinate.lat == pytest.approx(lat), typology
        assert detection.coordinate.lng == pytest.approx(lng), typology
        if "head_tweet_id" in expected:
            head = f"/status/{expected['head_tweet_id']}"
            assert detection.detected_from_url.endswith(head), typology
        assert detection.title == expected["title"], typology
        assert detection.source_url == expected["source_url"], typology
        assert secondary_sources_of(detection) == expected["secondary_sources"], typology
        assert detection.warnings == expected["warnings"], typology
        assert media_roles(detection.source_media) == [
            list(pair) for pair in expected["source_media"]
        ], typology
        assert media_roles(detection.proof_media) == [
            list(pair) for pair in expected["proof_media"]
        ], typology
        expected_posted = expected["source_posted_at"]
        if expected_posted is None:
            assert detection.source_posted_at is None, typology
        else:
            assert detection.source_posted_at == datetime.fromisoformat(expected_posted), typology
        expected_date = expected["occurred_date"]
        if expected_date is None:
            assert detection.occurred_date is None, typology
        else:
            assert detection.occurred_date == date.fromisoformat(expected_date), typology


def is_self_thread(body: dict[str, Any]) -> bool:
    """A ``self_thread`` fixture holds raw archive entries under ``thread``, not a lookup response."""
    return "thread" in body


def post_id(response: dict[str, Any]) -> str:
    return response["data"][0]["id"]


def author(response: dict[str, Any]) -> str:
    return response["includes"]["users"][0]["username"]


def owner_url(response: dict[str, Any]) -> str:
    return f"https://x.com/{author(response)}/status/{post_id(response)}"


def load_posts(typology: str) -> dict[str, dict[str, Any]]:
    """Every lookup response the typology ships, keyed by post id."""
    responses = (
        json.loads(path.read_text(encoding="utf-8"))
        for path in sorted((FIXTURES_DIR / typology).glob("*.json"))
        if path.name != "expected.json"
    )
    return _fixtures.x_posts(*(r for r in responses if not is_self_thread(r)))


def ingest_client(typology: str) -> httpx.Client:
    """A transport serving the typology's posts and embed, a not-found answer elsewhere.

    An X read answers from the lookup responses, a ``t.me`` read from ``embed.html``. An
    out-of-fixture chase gets X's not-found answer, so it fails soft offline.
    """
    embed = load_embed(typology)

    def route(request: httpx.Request) -> httpx.Response | None:
        if TELEGRAM_HOST_RE.match(request.url.host.lower()) is None:
            return None
        return httpx.Response(404) if embed is None else httpx.Response(200, text=embed)

    return _fixtures.ingest_client(load_posts(typology), route)


def thread_for(typology: str, tmp_path: Path) -> list[TweetRecord]:
    """The typology's thread as the live acquisition reads it (``acquire_thread``, or the throwaway archive for archive-only shapes)."""
    body = load_body(typology)
    if is_self_thread(body):
        threads = stitch(thread_from_self_thread(typology, tmp_path))
        assert len(threads) == 1, f"{typology}: expected one stitched thread"
        return threads[0]
    with ingest_client(typology) as client:
        return acquire_thread(post_id(body), handle=author(body), client=client).records


# Handle the unit-path ``self_thread`` archive is read under; the expected fields do not depend on it.
_UNIT_THREAD_HANDLE = "self_thread_owner"


def thread_from_self_thread(typology: str, tmp_path: Path) -> list[TweetRecord]:
    """Records for the ``self_thread`` typology, read from a throwaway ``tweets.js`` (a self-thread only exists in an archive). ``stitch`` is the caller's."""
    body = load_body(typology)
    archive = tmp_path / f"{typology}_archive"
    (archive / "tweets_media").mkdir(parents=True, exist_ok=True)
    write_archive_js(archive, list(body["thread"]))
    return read_tweets(archive, handle=_UNIT_THREAD_HANDLE)


@dataclass(frozen=True)
class ArchiveMediaFile:
    """One media file the consolidated archive writes: ``relative_path`` (``tweets_media/<id>-<basename>``) and its synthetic ``data``."""

    relative_path: str
    data: bytes


def _iso_to_twitter(iso: str) -> str:
    """Render an ISO 8601 fixture timestamp in the archive's ``created_at`` form."""
    parsed = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    return parsed.strftime(_TWITTER_TIME_FMT)


def _photo_entry(url: str) -> dict[str, Any]:
    return {"type": "photo", "media_url_https": url}


def _video_entry(mp4_url: str) -> dict[str, Any]:
    return {
        "type": "video",
        "video_info": {
            "variants": [
                {"content_type": "application/x-mpegURL", "url": mp4_url + ".m3u8"},
                {"bitrate": "2176000", "content_type": "video/mp4", "url": mp4_url},
            ]
        },
    }


def _best_mp4(variants: list[dict[str, Any]]) -> str | None:
    return next((v["url"] for v in variants if v.get("content_type") == "video/mp4"), None)


def _media_basename(url: str) -> str:
    return url.rsplit("/", 1)[-1].split("?", 1)[0]


def archive_tweet_from_body(
    response: dict[str, Any],
) -> tuple[dict[str, Any], list[ArchiveMediaFile]]:
    """Convert a lookup-response fixture into one raw X-export tweet entry plus the media
    files the reader finds on disk (a photo under its basename, a video under its mp4's).

    Quote fixtures are not routed here (an archive quote needs a join or a chase, tested separately).
    """
    post = response["data"][0]
    entry: dict[str, Any] = {
        "id_str": post["id"],
        "created_at": _iso_to_twitter(post["created_at"]),
        "full_text": post["text"],
    }
    media: list[dict[str, Any]] = []
    files: list[ArchiveMediaFile] = []
    for item in response["includes"].get("media", []):
        mp4 = _best_mp4(item.get("variants", []))
        url, data = (item["url"], TINY_JPEG) if item["type"] == "photo" else (mp4, TINY_MP4)
        if url is None:
            continue
        media.append(_photo_entry(url) if item["type"] == "photo" else _video_entry(url))
        files.append(ArchiveMediaFile(f"tweets_media/{post['id']}-{_media_basename(url)}", data))
    if media:
        entry["extended_entities"] = {"media": media}
    if "entities" in post:
        entry["entities"] = post["entities"]
    return entry, files


def archive_tweet_from_thread_entry(
    entry: dict[str, Any],
) -> list[ArchiveMediaFile]:
    """The ``tweets_media/`` files a raw ``self_thread`` entry (already in export shape) references."""
    container = entry.get("extended_entities") or entry.get("entities") or {}
    files: list[ArchiveMediaFile] = []
    for item in container.get("media") or []:
        mp4 = _best_mp4(item.get("video_info", {}).get("variants", []))
        photo = item["type"] == "photo"
        url, data = (item["media_url_https"], TINY_JPEG) if photo else (mp4, TINY_MP4)
        if url is not None:
            path = f"tweets_media/{entry['id_str']}-{_media_basename(url)}"
            files.append(ArchiveMediaFile(path, data))
    return files


def build_consolidated_archive(typologies: list[str], dest: Path) -> None:
    """Assemble the given typologies into one X export under ``dest`` (``tweets.js`` plus media files).

    A ``self_thread`` fixture expands into its raw entries so ``stitch`` rejoins them.
    """
    (dest / "tweets_media").mkdir(parents=True, exist_ok=True)
    tweets: list[dict[str, Any]] = []
    files: list[ArchiveMediaFile] = []
    for typology in typologies:
        body = load_body(typology)
        if is_self_thread(body):
            for entry in body["thread"]:
                tweets.append(entry)
                files.extend(archive_tweet_from_thread_entry(entry))
        else:
            entry, entry_files = archive_tweet_from_body(body)
            tweets.append(entry)
            files.extend(entry_files)
    write_archive_js(dest, tweets)
    for media_file in files:
        (dest / media_file.relative_path).write_bytes(media_file.data)

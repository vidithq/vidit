"""Unit tests for the tweets-only archive intake guard (``archive_zip``)."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from app.services.tweet_ingest import archive_zip
from app.services.tweet_ingest.archive_zip import (
    ArchiveTooLargeError,
    MalformedArchiveError,
    NoTweetsFileError,
    extract_allowlisted,
)

_TWEETS = b'window.YTD.tweets.part0 = [{"tweet": {"id_str": "1", "full_text": "hi"}}]'


def _zip(tmp_path: Path, entries: dict[str, bytes], name: str = "a.zip") -> Path:
    path = tmp_path / name
    with zipfile.ZipFile(path, "w") as zf:
        for arcname, data in entries.items():
            zf.writestr(arcname, data)
    return path


def test_allowlist_extracts_only_tweets_and_media(tmp_path):
    src = _zip(
        tmp_path,
        {
            "tweets.js": _TWEETS,
            "tweets_media/1-a.jpg": b"img",
            "direct-messages.js": b"secret DMs",
            "account.js": b"email + phone",
            "deleted-tweets.js": b"deleted",
        },
    )
    dest = tmp_path / "out"
    dest.mkdir()
    extract_allowlisted(src, dest)

    assert (dest / "tweets.js").read_bytes() == _TWEETS
    assert (dest / "tweets_media" / "1-a.jpg").read_bytes() == b"img"
    # Nothing outside the allowlist leaked in.
    assert {p.name for p in dest.rglob("*") if p.is_file()} == {"tweets.js", "1-a.jpg"}


def test_data_prefix_is_normalized(tmp_path):
    # The real export nests under ``data/``; the result is still flat.
    src = _zip(
        tmp_path,
        {
            "data/tweets.js": _TWEETS,
            "data/tweets_media/1-a.jpg": b"img",
            "data/account.js": b"nope",
        },
    )
    dest = tmp_path / "out"
    dest.mkdir()
    extract_allowlisted(src, dest)

    assert (dest / "tweets.js").read_bytes() == _TWEETS
    assert (dest / "tweets_media" / "1-a.jpg").exists()
    assert not (dest / "account.js").exists()


def test_deleted_tweets_media_is_not_extracted(tmp_path):
    # The media of deleted posts is outside the allowlist, and its directory
    # name contains ``tweets_media/`` as a substring: the prefix match has to
    # be anchored on the export root for it to stay out. The browser strip
    # anchors the same way (``frontend/src/lib/archive.ts``).
    src = _zip(
        tmp_path,
        {
            "data/tweets.js": _TWEETS,
            "data/tweets_media/1-a.jpg": b"img",
            "data/deleted_tweets_media/2-b.jpg": b"deleted media",
        },
    )
    dest = tmp_path / "out"
    dest.mkdir()
    extract_allowlisted(src, dest)

    assert {p.name for p in dest.rglob("*") if p.is_file()} == {"tweets.js", "1-a.jpg"}


def test_second_nested_export_media_is_not_extracted(tmp_path):
    # A zip holding a second, nested export: the shortest ``tweets.js`` wins
    # and only the media beside it is extracted.
    src = _zip(
        tmp_path,
        {
            "data/tweets.js": _TWEETS,
            "data/tweets_media/1-a.jpg": b"img",
            "other-export/data/tweets.js": b"other",
            "other-export/data/tweets_media/2-b.jpg": b"other media",
        },
    )
    dest = tmp_path / "out"
    dest.mkdir()
    extract_allowlisted(src, dest)

    assert (dest / "tweets.js").read_bytes() == _TWEETS
    assert {p.name for p in dest.rglob("*") if p.is_file()} == {"tweets.js", "1-a.jpg"}


def test_missing_tweets_js_raises(tmp_path):
    src = _zip(tmp_path, {"account.js": b"x", "tweets_media/1-a.jpg": b"img"})
    dest = tmp_path / "out"
    dest.mkdir()
    with pytest.raises(NoTweetsFileError):
        extract_allowlisted(src, dest)


def test_zip_slip_member_cannot_escape_dest(tmp_path):
    # A media member with a traversal path must not write outside dest, whether
    # the zip keeps the ``..`` (we write it by basename) or normalizes it away.
    src = _zip(tmp_path, {"tweets.js": _TWEETS, "tweets_media/../../evil.txt": b"pwned"})
    dest = tmp_path / "out"
    dest.mkdir()
    extract_allowlisted(src, dest)

    assert not (tmp_path / "evil.txt").exists()
    assert (dest / "tweets.js").exists()


def test_traversal_media_basenames_are_rejected(tmp_path):
    src = _zip(
        tmp_path,
        {
            "tweets.js": _TWEETS,
            "tweets_media/..": b"dotdot",
            "tweets_media/.": b"dot",
            "tweets_media/a\\..\\evil.txt": b"backslash",
            "tweets_media/ok.jpg": b"img",
        },
    )
    dest = tmp_path / "out"
    dest.mkdir()
    extract_allowlisted(src, dest)

    assert {p.name for p in dest.rglob("*") if p.is_file()} == {"tweets.js", "ok.jpg"}


def test_total_uncompressed_cap(tmp_path, monkeypatch):
    monkeypatch.setattr(archive_zip, "MAX_TOTAL_UNCOMPRESSED_BYTES", 10)
    src = _zip(tmp_path, {"tweets.js": b"x" * 100})
    dest = tmp_path / "out"
    dest.mkdir()
    with pytest.raises(ArchiveTooLargeError):
        extract_allowlisted(src, dest)


def test_per_file_uncompressed_cap(tmp_path, monkeypatch):
    monkeypatch.setattr(archive_zip, "MAX_FILE_UNCOMPRESSED_BYTES", 10)
    src = _zip(tmp_path, {"tweets.js": b"x" * 100})
    dest = tmp_path / "out"
    dest.mkdir()
    with pytest.raises(ArchiveTooLargeError):
        extract_allowlisted(src, dest)


def test_oversized_media_is_skipped_not_fatal(tmp_path, monkeypatch):
    # A real export can carry one long video past the per-file cap (a 229 MB
    # mp4 killed a 3790-post import); the member is dropped, everything else
    # extracts. tweets.js keeps the fatal cap (previous test).
    monkeypatch.setattr(archive_zip, "MAX_FILE_UNCOMPRESSED_BYTES", 10)
    src = _zip(
        tmp_path,
        {
            "data/tweets.js": b"x" * 8,
            "data/tweets_media/big.mp4": b"y" * 100,
            "data/tweets_media/ok.jpg": b"z" * 5,
        },
    )
    dest = tmp_path / "out"
    dest.mkdir()
    extract_allowlisted(src, dest)
    assert (dest / "tweets.js").exists()
    assert (dest / "tweets_media" / "ok.jpg").exists()
    assert not (dest / "tweets_media" / "big.mp4").exists()


def test_entry_count_cap(tmp_path, monkeypatch):
    # Millions of distinct-named empty tweets_media/* entries pass every byte
    # cap but would still write one inode each; the entry-count cap catches
    # this before any file is written.
    monkeypatch.setattr(archive_zip, "MAX_ENTRY_COUNT", 3)
    entries = {"tweets.js": _TWEETS}
    entries.update({f"tweets_media/{i}.jpg": b"" for i in range(5)})
    src = _zip(tmp_path, entries)
    dest = tmp_path / "out"
    dest.mkdir()
    with pytest.raises(ArchiveTooLargeError):
        extract_allowlisted(src, dest)
    assert list(dest.iterdir()) == []


def test_malformed_zip_raises(tmp_path):
    src = tmp_path / "bad.zip"
    src.write_bytes(b"this is not a zip")
    dest = tmp_path / "out"
    dest.mkdir()
    with pytest.raises(MalformedArchiveError):
        extract_allowlisted(src, dest)

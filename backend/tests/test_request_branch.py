"""The engine's second exit: which coordinate-less threads draft a request.

Pure, no DB. The three shapes that draft a request are pinned in
``tests/ingest_contract``; this file covers the boundary (threads that look
request-shaped and are not, one per condition in ``resolve._request_draft``) and
the canonical source spelling. Only the permanent refusal, a source with no
footage to store, names itself back (``request_not_possible``).

Every case also asserts the thread still reports ``coords_missing``, so entries
reading detections alone (the paste, the archive) are unchanged.
"""

from __future__ import annotations

from app.services.tweet_ingest import (
    COORDS_INVALID,
    COORDS_MISSING,
    REQUEST_NOT_POSSIBLE,
    RequestDraft,
)
from app.services.tweet_ingest.records import ParsedMedia, SourceLink, SourcePost, TweetRecord
from app.services.tweet_ingest.resolve import resolve_threads
from tests._fixtures import tweet_record

_TELEGRAM = SourceLink(url="https://t.me/example_channel/351", shortlink="https://t.co/fakeTG")
_YOUTUBE = SourceLink(
    url="https://www.youtube.com/watch?v=FAKEVIDEO01", shortlink="https://t.co/fakeYT"
)
_OWN_STATUS = SourceLink(url="https://x.com/analyst/status/17", shortlink="https://t.co/fakeOWN")
_X_PROFILE = SourceLink(url="https://x.com/front_owl", shortlink="https://t.co/fakePRO")

_VIDEO = ParsedMedia(kind="video", remote_url="https://video.twimg.com/v.mp4", origin="op")

# A real mirror post: words, channel link and re-uploaded clip on one line, no coordinate.
_MIRROR_TEXT = "Trabajo de la unidad de drones cerca del puente https://t.co/fakeTG"


def _rec(**kw: object) -> TweetRecord:
    """``tweet_record`` with this module's mirror-post identity."""
    return tweet_record(
        **{"tweet_id": "9200000000000000001", "created_at": "2026-03-12T08:30:00Z", **kw}
    )


def _draft(thread: list[TweetRecord]) -> RequestDraft | None:
    """The draft the thread yields, or ``None``; also asserts the ``coords_missing`` refusal."""
    resolution = resolve_threads([thread], with_requests=True)
    assert resolution.detections == []
    assert resolution.reason == COORDS_MISSING
    return resolution.requests[0] if resolution.requests else None


def test_a_mirror_post_with_a_telegram_link_and_a_video_drafts_a_request() -> None:
    """The t.me post is the source, the clip is the footage, and the title is the line as written."""
    draft = _draft([_rec(text=_MIRROR_TEXT, media=[_VIDEO], external_sources=[_TELEGRAM])])

    assert draft is not None
    assert draft.source_url == "https://t.me/example_channel/351"
    assert draft.footage_candidates == [_VIDEO]
    assert draft.title.startswith("Trabajo de la unidad de drones")
    assert draft.detected_from_post_id == 9200000000000000001
    assert draft.detected_from_url == "https://x.com/analyst/status/9200000000000000001"
    # A pure thread fetches nothing, so the source's date is unknown.
    assert draft.source_posted_at is None


def test_a_sole_link_off_the_chase_vocabulary_drafts_over_the_own_video() -> None:
    """A source is a source whatever its host. Nothing chases a YouTube link, so the
    analyst's clip is the footage and the link is stored as written."""
    draft = _draft(
        [
            _rec(
                text="Clip worth a look\nhttps://t.co/fakeYT",
                media=[_VIDEO],
                external_sources=[_YOUTUBE],
            )
        ]
    )

    assert draft is not None
    assert draft.source_url == "https://www.youtube.com/watch?v=FAKEVIDEO01"
    assert draft.footage_candidates == [_VIDEO]
    assert draft.source_posted_at is None


def test_a_video_with_no_link_and_no_quote_drafts_nothing() -> None:
    """Footage with no source: a request must not invent one."""
    assert _draft([_rec(text="Something is burning out there", media=[_VIDEO])]) is None


def test_a_telegram_link_with_no_footage_anywhere_drafts_nothing() -> None:
    """``events.submit_request`` requires a file, so a source with nothing to store is refused."""
    assert (
        _draft([_rec(text="Worth reading\nhttps://t.co/fakeTG", external_sources=[_TELEGRAM])])
        is None
    )


def test_a_photo_is_not_promoted_into_the_footage_slot() -> None:
    """An analyst's photo (map crop, screenshot) is never footage: nothing is drafted."""
    photo = ParsedMedia(kind="image", remote_url="https://pbs.twimg.com/media/x.jpg", origin="op")
    assert (
        _draft(
            [
                _rec(
                    text="Worth reading\nhttps://t.co/fakeTG",
                    media=[photo],
                    external_sources=[_TELEGRAM],
                )
            ]
        )
        is None
    )


def test_a_blank_title_drafts_nothing() -> None:
    """``submit_request`` requires a title and a link-only post has no text line."""
    assert (
        _draft([_rec(text="https://t.co/fakeTG", media=[_VIDEO], external_sources=[_TELEGRAM])])
        is None
    )


def test_an_out_of_bounds_coordinate_drafts_nothing() -> None:
    """``coords_invalid`` is a fixable typo: the draft rides the ``coords_missing`` leg only."""
    thread = [
        _rec(
            text="Strike at 91.000000, 200.000000\nhttps://t.co/fakeTG",
            media=[_VIDEO],
            external_sources=[_TELEGRAM],
        )
    ]
    resolution = resolve_threads([thread], with_requests=True)

    assert resolution.detections == []
    assert resolution.reason == COORDS_INVALID
    assert resolution.requests == []


def test_a_link_back_to_the_analysts_own_status_drafts_nothing() -> None:
    """An own-status link is a cross-reference, never a source."""
    assert (
        _draft(
            [
                _rec(
                    text="As I said here\nhttps://t.co/fakeOWN",
                    media=[_VIDEO],
                    external_sources=[_OWN_STATUS],
                )
            ]
        )
        is None
    )


def test_an_x_profile_link_drafts_nothing() -> None:
    """On X footage lives at a status, so a profile link credits an author and is no source."""
    assert (
        _draft(
            [
                _rec(
                    text="Credit to this account\nhttps://t.co/fakePRO",
                    media=[_VIDEO],
                    external_sources=[_X_PROFILE],
                )
            ]
        )
        is None
    )


def test_two_candidate_links_draft_nothing() -> None:
    """An ambiguous source leaves the slot empty, and a request cannot name an empty slot."""
    assert (
        _draft(
            [
                _rec(
                    text="Two places to look\nhttps://t.co/fakeTG\nhttps://t.co/fakeYT",
                    media=[_VIDEO],
                    external_sources=[_TELEGRAM, _YOUTUBE],
                )
            ]
        )
        is None
    )


def test_a_quoted_status_carrying_footage_drafts_a_request() -> None:
    """A quoted X status opens a request like a linked one: its footage and its date."""
    quote = SourcePost.x_status(
        status_id="9200000000000000002",
        author="front_owl",
        text="Column moving at first light",
        posted_at="2026-03-11T18:40:00.000Z",
        media=[
            ParsedMedia(kind="video", remote_url="https://video.twimg.com/q.mp4", origin="quote")
        ],
    )
    draft = _draft([_rec(text="Worth a look at this", quoted=quote)])

    assert draft is not None
    assert draft.source_url == "https://x.com/front_owl/status/9200000000000000002"
    assert [m.origin for m in draft.footage_candidates] == ["quote"]
    assert draft.source_posted_at is not None


def test_a_post_id_the_column_cannot_hold_drafts_nothing() -> None:
    """The provenance id is what a repeat mention matches on; without a usable one the
    next tag would open a second request, so the engine refuses it."""
    assert (
        _draft(
            [
                _rec(
                    tweet_id="not-a-post-id",
                    text="Worth reading\nhttps://t.co/fakeTG",
                    media=[_VIDEO],
                    external_sources=[_TELEGRAM],
                )
            ]
        )
        is None
    )


def test_a_coordinate_in_the_quoted_post_drafts_nothing() -> None:
    """A coordinate anywhere in the thread, quoted post included, makes it a geolocation, not a request.

    A request over it would ask the board to geolocate footage already geolocated.
    """
    quote = SourcePost.x_status(
        status_id="9200000000000000002",
        author="raw_feed",
        text="Vehicles burning at 48.123456, 37.654321",
        posted_at="2026-03-11T18:40:00.000Z",
        media=[
            ParsedMedia(kind="video", remote_url="https://video.twimg.com/q.mp4", origin="quote")
        ],
    )
    assert _draft([_rec(text="Geolocated the clip below", quoted=quote)]) is None


def test_two_spellings_of_one_telegram_post_draft_one_source_url() -> None:
    """The source is stored canonical: dedup compares a source link's URL as a string
    (``detection._match_legs``), so ``www.`` and share parameters must not change it."""
    spellings = [
        "https://t.me/example_channel/351",
        "https://www.t.me/example_channel/351?single",
        "http://t.me/example_channel/351?comment=9",
    ]
    stored = set()
    for index, url in enumerate(spellings):
        link = SourceLink(url=url, shortlink=f"https://t.co/fakeTG{index}")
        draft = _draft(
            [
                _rec(
                    text=f"Channel footage worth a look\nhttps://t.co/fakeTG{index}",
                    media=[_VIDEO],
                    external_sources=[link],
                )
            ]
        )
        assert draft is not None
        stored.add(draft.source_url)

    assert stored == {"https://t.me/example_channel/351"}


def test_telegram_www_and_query_variant_leaves_no_duplicate_secondary_source() -> None:
    link = SourceLink(
        url="https://www.t.me/example_channel/351?comment=9", shortlink="https://t.co/fakeTG"
    )
    draft = _draft(
        [
            _rec(
                text="Channel footage worth a look\nhttps://t.co/fakeTG",
                media=[_VIDEO],
                external_sources=[link],
            )
        ]
    )
    assert draft is not None
    assert draft.source_url == "https://t.me/example_channel/351"
    assert draft.secondary_sources == []


def test_an_x_status_link_is_stored_canonical() -> None:
    """The tracking parameter and ``twitter.com`` host come off: one status, one source URL."""
    link = SourceLink(
        url="https://twitter.com/front_owl/status/9200000000000000002?s=20",
        shortlink="https://t.co/fakeXS",
    )
    draft = _draft(
        [_rec(text="Worth a look\nhttps://t.co/fakeXS", media=[_VIDEO], external_sources=[link])]
    )

    assert draft is not None
    assert draft.source_url == "https://x.com/front_owl/status/9200000000000000002"


def test_a_transient_chase_failure_drafts_nothing() -> None:
    """The upstream is unreachable and retries are spent: a request now would store the
    analyst's copy under an unread post and block the re-tag that could fix it."""
    assert (
        _draft(
            [
                _rec(
                    text="Channel footage worth a look\nhttps://t.co/fakeTG",
                    media=[_VIDEO],
                    external_sources=[_TELEGRAM],
                    chase_outcome="transient_failure",
                )
            ]
        )
        is None
    )


def test_a_definitive_chase_failure_drafts_a_request_with_footage_and_no_warning() -> None:
    """The source is gone or restricted, so the analyst's copy backs the footage slot.
    The row later raises ``source_date_unknown`` because the chase served no date."""
    draft = _draft(
        [
            _rec(
                text="Channel footage worth a look\nhttps://t.co/fakeTG",
                media=[_VIDEO],
                external_sources=[_TELEGRAM],
                chase_outcome="not_accessible",
            )
        ]
    )

    assert draft is not None
    assert draft.source_posted_at is None
    assert draft.footage_candidates == [_VIDEO]


def test_a_coordinate_behind_a_shortlink_in_a_quoted_post_drafts_nothing() -> None:
    """The coordinate guard expands ``t.co`` wrappers in quoted text first: a maps link there is a geolocation."""
    quote = SourcePost.x_status(
        status_id="9200000000000000002",
        author="raw_feed",
        text="Vehicles burning here https://t.co/fakeMAP",
        posted_at="2026-03-11T18:40:00.000Z",
        media=[
            ParsedMedia(kind="video", remote_url="https://video.twimg.com/q.mp4", origin="quote")
        ],
        external_sources=[
            SourceLink(
                url="https://www.google.com/maps/@48.123456,37.654321,15z",
                shortlink="https://t.co/fakeMAP",
            )
        ],
    )
    assert _draft([_rec(text="Someone please locate this", quoted=quote)]) is None


def test_the_own_video_rides_behind_the_sources_footage_as_a_fallback() -> None:
    """The write path takes the first candidate that fetches: the source's footage, then the analyst's copy."""
    quote = SourcePost.x_status(
        status_id="9200000000000000002",
        author="front_owl",
        text="Column moving at first light",
        posted_at="2026-03-11T18:40:00.000Z",
        media=[
            ParsedMedia(kind="video", remote_url="https://video.twimg.com/q.mp4", origin="quote")
        ],
    )
    draft = _draft([_rec(text="Worth a look at this", media=[_VIDEO], quoted=quote)])

    assert draft is not None
    assert [media.origin for media in draft.footage_candidates] == ["quote", "op"]


def _request_reason(thread: list[TweetRecord]) -> str | None:
    """Why no request opened, as the bot reads it; entries that never ask for requests see no reason."""
    resolution = resolve_threads([thread], with_requests=True)
    assert resolution.reason == COORDS_MISSING
    assert resolve_threads([thread]).request_refusals == {}
    return resolution.request_reason


def test_a_source_off_the_chase_vocabulary_and_no_own_clip_names_why() -> None:
    """Nothing chases a YouTube link and no clip is attached: name what to attach."""
    assert (
        _request_reason(
            [_rec(text="Clip worth a look\nhttps://t.co/fakeYT", external_sources=[_YOUTUBE])]
        )
        == REQUEST_NOT_POSSIBLE
    )


def test_a_chased_source_with_no_footage_names_why_no_request_opened() -> None:
    """Same on a chased host: the t.me post served no media and none is attached."""
    assert (
        _request_reason(
            [_rec(text="Worth reading\nhttps://t.co/fakeTG", external_sources=[_TELEGRAM])]
        )
        == REQUEST_NOT_POSSIBLE
    )


def test_a_thread_pointing_at_no_source_keeps_the_plain_refusal() -> None:
    """No source means no request shape to explain; the missing coordinate is the reason."""
    assert _request_reason([_rec(text="Something is burning out there", media=[_VIDEO])]) is None


def test_a_transient_chase_failure_keeps_the_plain_refusal() -> None:
    """The next tag can still read the source, so the thread is not named unservable."""
    assert (
        _request_reason(
            [
                _rec(
                    text="Channel footage worth a look\nhttps://t.co/fakeTG",
                    media=[_VIDEO],
                    external_sources=[_TELEGRAM],
                    chase_outcome="transient_failure",
                )
            ]
        )
        is None
    )


def test_a_coordinate_in_the_quoted_post_keeps_the_plain_refusal() -> None:
    """Source and footage exist; the coordinate one post down is what stops the request."""
    quote = SourcePost.x_status(
        status_id="9200000000000000002",
        author="raw_feed",
        text="Vehicles burning at 48.123456, 37.654321",
        posted_at="2026-03-11T18:40:00.000Z",
        media=[
            ParsedMedia(kind="video", remote_url="https://video.twimg.com/q.mp4", origin="quote")
        ],
    )
    assert _request_reason([_rec(text="Geolocated the clip below", quoted=quote)]) is None


def test_a_blank_title_keeps_the_plain_refusal() -> None:
    """A link-only post has no shape to explain back."""
    assert (
        _request_reason(
            [_rec(text="https://t.co/fakeTG", media=[_VIDEO], external_sources=[_TELEGRAM])]
        )
        is None
    )


def test_a_post_id_the_column_cannot_hold_keeps_the_plain_refusal() -> None:
    """No adapter writes such an id, so the analyst has nothing to act on."""
    assert (
        _request_reason(
            [
                _rec(
                    tweet_id="not-a-post-id",
                    text="Worth reading\nhttps://t.co/fakeTG",
                    media=[_VIDEO],
                    external_sources=[_TELEGRAM],
                )
            ]
        )
        is None
    )

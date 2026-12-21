import uuid
from datetime import datetime
from typing import Any, Literal

from sqlalchemy import Date, Row, and_, exists, false, literal, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Query as SAQuery
from sqlalchemy.orm import Session, joinedload

from app.errors import CodedError
from app.models.assist_run import AssistRun
from app.models.event import STATUS_DRAFT, Event, feed_at
from app.models.follow import Follow
from app.models.media import Media
from app.models.source import Source
from app.models.user import User
from app.schemas.assist import FeedAssistRead
from app.schemas.event import FeedItemRead
from app.schemas.user import ExternalLinksRead, UserProfile
from app.services import assist, notifications
from app.services.case_reads import visible_source_predicate
from app.services.event_filters import (
    EventFilters,
    date_histogram,
    owner_username_matches,
    published_credited_to,
    published_events,
)
from app.services.events.queries import CARD_LOADS, build_feed_item
from app.services.pagination import keyset_before

FeedType = Literal["event", "assist"]
FeedScope = Literal["following", "all"]
FollowDirection = Literal["followers", "following"]


class CannotFollowSelfError(CodedError):
    code = "cannot_follow_self"
    status_code = 400


def follow_user(db: Session, *, follower_id: uuid.UUID, followed_user: User) -> bool:
    """Two requests can race past the existence check. The INSERT runs in a SAVEPOINT so the
    loser's ``IntegrityError`` rolls back without poisoning the outer transaction."""
    if follower_id == followed_user.id:
        raise CannotFollowSelfError("Cannot follow yourself")
    if is_following(db, follower_id=follower_id, followed_id=followed_user.id):
        return False
    try:
        with db.begin_nested():
            db.add(Follow(follower_id=follower_id, followed_id=followed_user.id))
    except IntegrityError:
        return False
    notifications.notify_new_follower(db, follower_id=follower_id, followed_id=followed_user.id)
    db.commit()
    return True


def unfollow_user(db: Session, *, follower_id: uuid.UUID, followed_user: User) -> bool:
    follow = db.get(Follow, (follower_id, followed_user.id))
    if follow is None:
        return False
    db.delete(follow)
    db.commit()
    return True


def is_following(db: Session, *, follower_id: uuid.UUID, followed_id: uuid.UUID) -> bool:
    return db.get(Follow, (follower_id, followed_id)) is not None


def _feed_queries(
    db: Session,
    *,
    viewer: User,
    scope: FeedScope,
    types: list[FeedType] | None,
    filters: EventFilters,
) -> tuple[SAQuery, SAQuery | None]:
    followed = select(Follow.followed_id).where(Follow.follower_id == viewer.id)
    if scope == "following":
        legs = or_(
            published_credited_to(followed),
            and_(Event.status == STATUS_DRAFT, Event.owner_id.in_(followed)),
        )
    else:
        legs = or_(published_events(), Event.status == STATUS_DRAFT)
    events = filters.apply(db.query(Event).filter(legs))
    if types and "event" not in types:
        events = events.filter(false())

    # A status alone selects events. An explicit mixed pick narrows only its events by status.
    include_runs = "assist" in types if types else not filters.status
    if (
        not include_runs
        or filters.active_beyond("status", "author", "media", "submitted_from", "submitted_to")
        or not assist.viewer_can_read_runs(viewer)
    ):
        return events, None
    runs = db.query(AssistRun).filter(
        *assist.visible_runs(None), AssistRun.user.has(User.deleted_at.is_(None))
    )
    if scope == "following":
        runs = runs.filter(AssistRun.user_id.in_(followed))
    if filters.author:
        runs = runs.filter(AssistRun.user.has(owner_username_matches(filters.author)))
    if filters.media:
        kinds = filters.media
        runs = runs.filter(
            or_(
                *(AssistRun.source_media.contains([{"kind": kind}]) for kind in kinds),
                AssistRun.source_id.in_(
                    select(Source.id).where(
                        visible_source_predicate(viewer, allow_removed_for_owner=True),
                        Source.media.has(Media.kind.in_(kinds)),
                    )
                ),
                AssistRun.proof_image_key.is_not(None) if "image" in kinds else false(),
            )
        )
    return events, filters.apply_submitted(runs, AssistRun.created_at)


def get_feed(
    db: Session,
    *,
    viewer: User,
    scope: FeedScope,
    size: int,
    filters: EventFilters,
    types: list[FeedType] | None = None,
    cursor: tuple[datetime, uuid.UUID] | None = None,
) -> list[FeedItemRead | FeedAssistRead]:
    """Take at most one page per kind under the same cursor, then merge by feed time and id."""
    events, runs = _feed_queries(db, viewer=viewer, scope=scope, types=types, filters=filters)
    key = feed_at()
    if cursor is not None:
        events = events.filter(keyset_before((key, Event.id), cursor))
    event_rows = (
        events.add_columns(key)
        .options(*CARD_LOADS)
        .order_by(key.desc(), Event.id.desc())
        .limit(size + 1)
    )
    items: list[FeedItemRead | FeedAssistRead] = [
        build_feed_item(geo, at) for geo, at in event_rows
    ]
    if runs is None:
        return items
    if cursor is not None:
        runs = runs.filter(keyset_before((AssistRun.created_at, AssistRun.id), cursor))
    graphic = or_(
        exists().where(Source.id == AssistRun.source_id, Source.is_graphic),
        exists().where(Event.id == AssistRun.published_event_id, Event.is_graphic),
    )
    run_rows = (
        runs.add_columns(graphic)
        .options(joinedload(AssistRun.user))
        .order_by(AssistRun.created_at.desc(), AssistRun.id.desc())
        .limit(size + 1)
        .all()
    )
    cards = assist.build_run_list(db, [run for run, _ in run_rows], viewer=viewer)
    items.extend(
        FeedAssistRead(**card.model_dump(), feed_at=card.created_at, is_graphic=flag)
        for card, (_, flag) in zip(cards, run_rows, strict=True)
    )
    items.sort(key=lambda item: (item.feed_at, item.id), reverse=True)
    return items[: size + 1]


def get_feed_dates(
    db: Session,
    *,
    viewer: User,
    scope: FeedScope,
    filters: EventFilters,
    types: list[FeedType] | None = None,
) -> dict[str, Any]:
    """A run has an added date but no event date."""

    def rows(window: EventFilters) -> SAQuery:
        events, runs = _feed_queries(db, viewer=viewer, scope=scope, types=types, filters=window)
        dates = events.with_entities(
            Event.occurred_date.label("occurred_date"), Event.created_at.label("created_at")
        )
        if runs is None:
            return dates
        return dates.union_all(runs.with_entities(literal(None, Date), AssistRun.created_at))

    return date_histogram(rows, filters)


def list_follows(
    db: Session,
    *,
    user_id: uuid.UUID,
    direction: FollowDirection,
    limit: int,
    cursor: tuple[datetime, uuid.UUID] | None = None,
) -> list[Row[tuple[User, datetime]]]:
    """One window of live users following or followed by ``user_id``, newest follow first,
    over-fetched by one row for ``pagination.paged``."""
    if direction == "followers":
        filter_col, join_col = Follow.followed_id, Follow.follower_id
    else:
        filter_col, join_col = Follow.follower_id, Follow.followed_id

    query = (
        db.query(User, Follow.created_at)
        .join(Follow, join_col == User.id)
        .filter(filter_col == user_id, User.deleted_at.is_(None))
    )
    if cursor is not None:
        query = query.filter(keyset_before((Follow.created_at, join_col), cursor))
    return query.order_by(Follow.created_at.desc(), join_col.desc()).limit(limit + 1).all()


def build_profile(
    db: Session,
    user: User,
    *,
    viewer: User | None,
) -> UserProfile:
    """The public profile of ``user`` as ``viewer`` reads it."""
    followers_count = (
        db.query(Follow)
        .join(User, User.id == Follow.follower_id)
        .filter(Follow.followed_id == user.id, User.deleted_at.is_(None))
        .count()
    )
    following_count = (
        db.query(Follow)
        .join(User, User.id == Follow.followed_id)
        .filter(Follow.follower_id == user.id, User.deleted_at.is_(None))
        .count()
    )
    following = (
        viewer is not None
        and viewer.id != user.id
        and is_following(db, follower_id=viewer.id, followed_id=user.id)
    )
    return UserProfile(
        id=user.id,
        username=user.username,
        bio=user.bio,
        avatar_url=user.avatar_url,
        external_links=ExternalLinksRead.model_validate(user.external_links or {}),
        created_at=user.created_at,
        followers_count=followers_count,
        following_count=following_count,
        is_following=following,
    )

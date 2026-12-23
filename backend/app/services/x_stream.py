"""X API v2 Filtered Stream: real-time mention delivery with viral circuit breaker.

Replaces Account Activity webhooks and the ``/users/:id/mentions`` catch-up when
``X_STREAM_ENABLED=true`` (``docs/ingestion.md``). Two rule sets keep every current
bot use case working in real time while bounding spend on viral threads:

* ``vidit:linked``: ``@<bot> -is:retweet (from:h1 OR from:h2 ...)`` for every live
  account with a linked ``x_handle``. Always active, never paused.
* ``vidit:public``: ``@<bot> -is:retweet -from:<bot> -to:<bot>`` minus any active
  ``-conversation_id:<id>`` mutes. Delivers non-linked mentions for one-time
  ``no_account`` replies until a conversation or global rate threshold trips.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from collections import deque
from collections.abc import Callable, Iterable, Sequence
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy.orm import Session

from app.config import settings
from app.database import SessionLocal
from app.models.user import User
from app.services import bot
from app.services.detection import linked_owner
from app.services.tweet_ingest import x_post
from app.services.x_api import (
    STREAM_PARAMS,
    STREAM_URL,
    StreamRule,
    XApiError,
    list_stream_rules,
    parse_stream_event,
    update_stream_rules,
)

logger = logging.getLogger(__name__)

# X pay-per-use filtered stream cap per rule, verified via dry_run=true.
RULE_MAX_LEN = 1024
LINKED_RULE_TAG = "vidit:linked"
PUBLIC_RULE_TAG = "vidit:public"

# Viral circuit breaker defaults for non-linked (public) mentions.
CONVERSATION_MUTE_THRESHOLD = 15
CONVERSATION_MUTE_WINDOW = timedelta(minutes=10)
CONVERSATION_MUTE_TTL = timedelta(hours=24)

PUBLIC_RULE_GLOBAL_THRESHOLD = 60
PUBLIC_RULE_GLOBAL_WINDOW = timedelta(minutes=15)
PUBLIC_RULE_PAUSE_TTL = timedelta(hours=1)

# Periodic reconciliation for linked handle changes and expired mutes.
RULE_SYNC_INTERVAL = timedelta(minutes=5)

_STREAM_CONNECT_TIMEOUT_S = 15.0
# X sends a CRLF heartbeat every 20s on an idle stream; 60s catches silent drops.
_STREAM_READ_TIMEOUT_S = 60.0
_INITIAL_BACKOFF_S = 5.0
_MAX_BACKOFF_S = 120.0
_USER_AGENT = "vidit-bot/1.0"

_VALID_HANDLE_RE = re.compile(r"^[a-z0-9_]{1,15}$")
_NEGATED_CONV_RE = re.compile(r"(?:^|\s)-conversation_id:(\d+)\b")


def _clean_handle(raw: str) -> str | None:
    handle = raw.strip().lstrip("@").lower()
    return handle if _VALID_HANDLE_RE.fullmatch(handle) else None


def linked_x_handles(db: Session) -> list[str]:
    """Every valid normalized ``x_handle`` belonging to a live Vidit account."""
    rows = db.query(User.x_handle).filter(User.is_live, User.x_handle.isnot(None)).all()
    handles: set[str] = set()
    for (raw,) in rows:
        if isinstance(raw, str):
            cleaned = _clean_handle(raw)
            if cleaned is not None:
                handles.add(cleaned)
    return sorted(handles)


def build_linked_rules(
    bot_handle: str,
    handles: Iterable[str],
    *,
    max_len: int = RULE_MAX_LEN,
) -> list[str]:
    """Pack linked handles into ``@<bot> -is:retweet (from:a OR from:b)`` rules <= ``max_len``."""
    bot_clean = _clean_handle(bot_handle)
    if bot_clean is None:
        return []
    unique = sorted(
        {
            cleaned
            for raw in handles
            if (cleaned := _clean_handle(raw)) is not None and cleaned != bot_clean
        }
    )
    if not unique:
        return []

    prefix = f"@{bot_clean} -is:retweet ("
    suffix = ")"
    rules: list[str] = []
    batch: list[str] = []
    batch_len = len(prefix) + len(suffix)

    for handle in unique:
        clause = f"from:{handle}"
        added_len = len(clause) if not batch else len(" OR ") + len(clause)
        if batch and batch_len + added_len > max_len:
            rules.append(f"{prefix}{' OR '.join(batch)}{suffix}")
            batch = [clause]
            batch_len = len(prefix) + len(suffix) + len(clause)
        elif len(prefix) + len(suffix) + len(clause) <= max_len:
            batch.append(clause)
            batch_len += added_len

    if batch:
        rules.append(f"{prefix}{' OR '.join(batch)}{suffix}")
    return rules


def build_public_rule(
    bot_handle: str,
    muted_conversation_ids: Sequence[str] = (),
    *,
    paused: bool = False,
    max_len: int = RULE_MAX_LEN,
) -> str | None:
    """Build the public catch-all rule excluding muted viral conversations.

    Returns ``None`` when ``paused`` is true or when active muted conversations no longer fit
    within ``max_len`` (failing safe by pausing public delivery instead of unmuting a viral thread).
    """
    if paused:
        return None
    bot_clean = _clean_handle(bot_handle)
    if bot_clean is None:
        return None
    rule = f"@{bot_clean} -is:retweet -from:{bot_clean} -to:{bot_clean}"
    if len(rule) > max_len:
        return None
    seen: set[str] = set()
    for cid in muted_conversation_ids:
        if not cid.isascii() or not cid.isdigit() or cid in seen:
            continue
        seen.add(cid)
        token = f" -conversation_id:{cid}"
        if len(rule) + len(token) > max_len:
            return None
        rule += token
    return rule


def desired_rules(
    bot_handle: str,
    linked_handles: Iterable[str],
    muted_conversation_ids: Sequence[str] = (),
    *,
    public_paused: bool = False,
    max_len: int = RULE_MAX_LEN,
) -> list[tuple[str, str]]:
    """Desired ``(value, tag)`` rules for the X filtered stream."""
    rules: list[tuple[str, str]] = [
        (value, LINKED_RULE_TAG)
        for value in build_linked_rules(bot_handle, linked_handles, max_len=max_len)
    ]
    public_rule = build_public_rule(
        bot_handle,
        muted_conversation_ids,
        paused=public_paused,
        max_len=max_len,
    )
    if public_rule is not None:
        rules.append((public_rule, PUBLIC_RULE_TAG))
    return rules


def extract_muted_conversations(rules: Iterable[StreamRule]) -> list[str]:
    """Read ``-conversation_id:<id>`` exclusions from existing public stream rules."""
    found: list[str] = []
    seen: set[str] = set()
    for rule in rules:
        if rule.tag != PUBLIC_RULE_TAG:
            continue
        for cid in _NEGATED_CONV_RE.findall(rule.value):
            if cid not in seen:
                seen.add(cid)
                found.append(cid)
    return found


class ViralGuard:
    """Sliding-window circuit breaker for non-linked stream mentions."""

    def __init__(
        self,
        *,
        conv_threshold: int = CONVERSATION_MUTE_THRESHOLD,
        conv_window: timedelta = CONVERSATION_MUTE_WINDOW,
        conv_ttl: timedelta = CONVERSATION_MUTE_TTL,
        global_threshold: int = PUBLIC_RULE_GLOBAL_THRESHOLD,
        global_window: timedelta = PUBLIC_RULE_GLOBAL_WINDOW,
        pause_ttl: timedelta = PUBLIC_RULE_PAUSE_TTL,
    ) -> None:
        self._conv_threshold = conv_threshold
        self._conv_window = conv_window
        self._conv_ttl = conv_ttl
        self._global_threshold = global_threshold
        self._global_window = global_window
        self._pause_ttl = pause_ttl
        self._conv_hits: dict[str, deque[datetime]] = {}
        self._global_hits: deque[datetime] = deque()
        self._muted_until: dict[str, datetime] = {}
        self._public_paused_until: datetime | None = None

    def hydrate_from_rules(self, rules: Iterable[StreamRule], now: datetime) -> None:
        """Preserve active conversation mutes already present on X across worker restarts."""
        expiry = now + self._conv_ttl
        for cid in extract_muted_conversations(rules):
            if cid not in self._muted_until:
                self._muted_until[cid] = expiry

    def is_public_paused(self, now: datetime) -> bool:
        return self._public_paused_until is not None and now < self._public_paused_until

    def active_muted_conversations(self, now: datetime) -> list[str]:
        active = [(cid, exp) for cid, exp in self._muted_until.items() if now < exp]
        active.sort(key=lambda item: (-item[1].timestamp(), item[0]))
        return [cid for cid, _ in active]

    def prune_expired(self, now: datetime) -> bool:
        """Drop expired mutes and pauses; return whether the active rule set changed."""
        changed = False
        expired_mutes = [cid for cid, exp in self._muted_until.items() if now >= exp]
        for cid in expired_mutes:
            del self._muted_until[cid]
            changed = True
        if self._public_paused_until is not None and now >= self._public_paused_until:
            self._public_paused_until = None
            changed = True

        global_cutoff = now - self._global_window
        while self._global_hits and self._global_hits[0] < global_cutoff:
            self._global_hits.popleft()

        conv_cutoff = now - self._conv_window
        stale_convs: list[str] = []
        for cid, hits in self._conv_hits.items():
            while hits and hits[0] < conv_cutoff:
                hits.popleft()
            if not hits:
                stale_convs.append(cid)
        for cid in stale_convs:
            del self._conv_hits[cid]

        return changed

    def record_public_mention(self, conversation_id: str | None, now: datetime) -> bool:
        """Record one non-linked mention; return True if a circuit breaker tripped."""
        changed = False
        self._global_hits.append(now)
        global_cutoff = now - self._global_window
        while self._global_hits and self._global_hits[0] < global_cutoff:
            self._global_hits.popleft()

        if (
            conversation_id is not None
            and conversation_id.isascii()
            and conversation_id.isdigit()
            and now >= self._muted_until.get(conversation_id, datetime.min.replace(tzinfo=UTC))
        ):
            hits = self._conv_hits.setdefault(conversation_id, deque())
            hits.append(now)
            conv_cutoff = now - self._conv_window
            while hits and hits[0] < conv_cutoff:
                hits.popleft()
            if len(hits) >= self._conv_threshold:
                self._muted_until[conversation_id] = now + self._conv_ttl
                del self._conv_hits[conversation_id]
                logger.warning(
                    "X stream viral guard muted conversation %s for %s (%d public mentions in %s)",
                    conversation_id,
                    self._conv_ttl,
                    self._conv_threshold,
                    self._conv_window,
                )
                changed = True

        if not self.is_public_paused(now) and len(self._global_hits) >= self._global_threshold:
            self._public_paused_until = now + self._pause_ttl
            logger.warning(
                "X stream viral guard paused public rule for %s (%d public mentions in %s)",
                self._pause_ttl,
                self._global_threshold,
                self._global_window,
            )
            changed = True

        return changed


def sync_rules(
    db: Session,
    *,
    guard: ViralGuard,
    bearer_token: str | None = None,
    bot_handle: str | None = None,
    hydrate: bool = False,
    client: httpx.Client | None = None,
    now: datetime | None = None,
) -> list[StreamRule]:
    """Reconcile X filtered stream rules with linked accounts and ``guard``."""
    token = bearer_token if bearer_token is not None else settings.x_bot_bearer_token
    handle = bot_handle if bot_handle is not None else settings.x_bot_handle
    current_time = now if now is not None else datetime.now(UTC)

    existing = list_stream_rules(bearer_token=token, client=client)
    if hydrate:
        guard.hydrate_from_rules(existing, current_time)
    guard.prune_expired(current_time)

    target = desired_rules(
        handle,
        linked_x_handles(db),
        guard.active_muted_conversations(current_time),
        public_paused=guard.is_public_paused(current_time),
    )
    target_set = set(target)
    existing_pairs = {(rule.value, rule.tag) for rule in existing}

    delete_ids = [rule.id for rule in existing if (rule.value, rule.tag) not in target_set]
    to_add = [pair for pair in target if pair not in existing_pairs]
    if not delete_ids and not to_add:
        return existing

    created = update_stream_rules(
        bearer_token=token,
        add=to_add,
        delete_ids=delete_ids,
        client=client,
    )
    logger.info(
        "X stream rules synced: %d deleted, %d added (%d total desired)",
        len(delete_ids),
        len(to_add),
        len(target),
    )
    kept = [rule for rule in existing if rule.id not in set(delete_ids)]
    return kept + created


def handle_stream_line(
    line: str,
    *,
    db: Session,
    guard: ViralGuard,
    now: datetime | None = None,
) -> tuple[bool, bool]:
    """Process one NDJSON line from the filtered stream.

    Returns ``(enqueued, should_sync_rules)``.
    """
    stripped = line.strip()
    if not stripped:
        return False, False
    try:
        payload = json.loads(stripped)
    except ValueError:
        logger.warning("Ignoring unparseable X stream line (%d bytes)", len(stripped))
        return False, False
    if not isinstance(payload, dict):
        return False, False
    if "data" not in payload:
        if payload.get("errors"):
            logger.warning("X stream reported errors: %r", payload["errors"])
        return False, False

    mention, tags = parse_stream_event(payload)
    if mention is None:
        return False, False

    raw_post = payload.get("data")
    raw_includes = payload.get("includes")
    if isinstance(raw_post, dict):
        x_post.cache_raw_post(raw_post, raw_includes if isinstance(raw_includes, dict) else None)

    queued = bot.enqueue_mentions(db, [mention])
    is_linked = LINKED_RULE_TAG in tags or linked_owner(db, mention.author_handle) is not None
    if is_linked:
        return bool(queued), False

    current_time = now if now is not None else datetime.now(UTC)
    tripped = guard.record_public_mention(mention.conversation_id, current_time)
    return bool(queued), tripped


def _default_stream_client() -> httpx.Client:
    return httpx.Client(
        timeout=httpx.Timeout(
            connect=_STREAM_CONNECT_TIMEOUT_S,
            read=_STREAM_READ_TIMEOUT_S,
            write=15.0,
            pool=15.0,
        )
    )


def run_stream_loop(
    stop: threading.Event,
    *,
    session_factory: Callable[[], Session] = SessionLocal,
    stream_client_factory: Callable[[], httpx.Client] = _default_stream_client,
    control_client_factory: Callable[[], httpx.Client] = lambda: httpx.Client(timeout=15.0),
    guard: ViralGuard | None = None,
) -> None:
    """Keep the X filtered stream connected until ``stop`` is set."""
    viral_guard = guard if guard is not None else ViralGuard()
    backoff = _INITIAL_BACKOFF_S
    hydrated = False
    connected_once = False

    while not stop.is_set():
        token = settings.x_bot_bearer_token
        if not token:
            stop.wait(_MAX_BACKOFF_S)
            continue

        try:
            db = session_factory()
            try:
                with control_client_factory() as ctrl:
                    sync_rules(db, guard=viral_guard, hydrate=not hydrated, client=ctrl)
                    hydrated = True
                    if connected_once:
                        outcome = bot.catch_up(db, x_read_client=ctrl)
                        if outcome.queued:
                            logger.info(
                                "X stream reconnect catch-up: %d seen, %d queued",
                                outcome.mentions_seen,
                                outcome.queued,
                            )
            finally:
                db.close()

            last_sync = datetime.now(UTC)
            headers = {"Authorization": f"Bearer {token}", "User-Agent": _USER_AGENT}
            with (
                stream_client_factory() as stream_client,
                stream_client.stream(
                    "GET", STREAM_URL, params=STREAM_PARAMS, headers=headers
                ) as response,
            ):
                if response.status_code != 200:
                    body = response.read().decode("utf-8", errors="replace")[:200]
                    raise XApiError(f"stream returned {response.status_code}: {body}")

                logger.info("Connected to X filtered stream")
                connected_once = True
                backoff = _INITIAL_BACKOFF_S

                for line in response.iter_lines():
                    if stop.is_set():
                        return
                    now = datetime.now(UTC)
                    should_sync = False
                    if line.strip():
                        db = session_factory()
                        try:
                            _, should_sync = handle_stream_line(
                                line, db=db, guard=viral_guard, now=now
                            )
                        finally:
                            db.close()
                    if should_sync or (now - last_sync) >= RULE_SYNC_INTERVAL:
                        db = session_factory()
                        try:
                            with control_client_factory() as ctrl:
                                sync_rules(db, guard=viral_guard, client=ctrl, now=now)
                        except XApiError:
                            logger.exception("X stream rule sync failed")
                        finally:
                            db.close()
                        last_sync = now
        except Exception:
            if stop.is_set():
                return
            logger.exception("X filtered stream disconnected; retrying in %.0fs", backoff)
            stop.wait(backoff)
            backoff = min(backoff * 2, _MAX_BACKOFF_S)

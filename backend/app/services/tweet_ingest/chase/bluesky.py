"""Chase a Bluesky post: its public AppView thread, for the post date and media."""

from __future__ import annotations

import httpx

from ..bluesky import fetch_bluesky_thread, post_view_to_source
from ..records import ChaseResult
from ..urls import parse_bluesky_post_url


def chase(target: str, *, client: httpx.Client | None = None) -> ChaseResult:
    """The Bluesky post ``target`` names, read through the public AT Protocol AppView.

    ``no_target`` for a non-Bluesky URL; ``not_accessible`` for a missing or blocked post.
    Transient failures raise out of ``fetch_bluesky_thread`` for ``chase.chase_post`` to map.
    """
    parsed = parse_bluesky_post_url(target)
    if parsed is None:
        return ChaseResult(outcome="no_target")
    actor, rkey = parsed
    thread = fetch_bluesky_thread(actor, rkey, depth=0, parent_height=0, client=client)
    post = post_view_to_source(thread["post"], target_url=target, client=client)
    if post is None:
        return ChaseResult(outcome="not_accessible")
    return ChaseResult(outcome="chased", post=post)

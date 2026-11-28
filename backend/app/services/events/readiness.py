"""The publish floor a detection's stored row must clear, projected into SQL for the queue."""

from __future__ import annotations

from typing import Literal

from sqlalchemy import ColumnElement, and_

from app.models.event import Event
from app.models.source import EVIDENCE_ROLES, EventSource, Source

# Proof-image leg as a regex over the stored HTML, the same verdict as
# :func:`sanitize.extract_image_srcs` on a canonical body: ``<img`` there is
# always markup (text escapes ``<``), and every attribute is a `` name="value"``
# token whose value escapes ``"``, so walking the tokens finds a real ``src``
# and never one spelled inside a value.
_PROOF_IMAGE_PATTERN = r'<img(\s[a-z-]+="[^"]*")*\ssrc="'


# Queue filter values of ``GET /events/detections``; ``all`` does not narrow.
DetectionReadiness = Literal["all", "ready", "incomplete"]


def detection_ready_predicate() -> ColumnElement[bool]:
    """The publish floor of a detection's stored row, as one SQL predicate.

    Ready means everything the review form cannot supply is on the row:

    1. ``coords`` present;
    2. a ``direct`` or ``indirect`` source with a file (``EXISTS``);
    3. no source without either a URL or a file;
    4. a proof image (:data:`_PROOF_IMAGE_PATTERN`).

    The conflict is supplied per row by the review, so it is not checked here.
    `batchCompletionBlockers` (``frontend/src/lib/events.ts``) draws the same line;
    keep the three in step (``tests/events/test_detections_readiness.py``).

    Every leg is TRUE or FALSE, never NULL, so ``not_()`` is the exact complement.
    """
    return and_(
        Event.coords.isnot(None),
        # ``.any()`` lowers to EXISTS, so several sources do not multiply rows.
        Event.event_sources.any(
            and_(
                EventSource.role.in_(EVIDENCE_ROLES),
                EventSource.source.has(Source.media.has()),
            )
        ),
        ~Event.sources.any(and_(~Source.links.any(), ~Source.media.has())),
        Event.proof.regexp_match(_PROOF_IMAGE_PATTERN),
    )

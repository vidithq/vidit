"""Tweet-import DTOs: the request and the outcome of ``import-from-tweet``."""

import uuid

from pydantic import BaseModel, ConfigDict, Field


class TweetImportRequest(BaseModel):
    """Body of ``POST /events/import-from-tweet``."""

    model_config = ConfigDict(extra="forbid")

    url: str = Field(..., min_length=1, max_length=2048)


class ImportNote(BaseModel):
    """One thing the import has to say: a stable code plus its sentence.

    The sentence comes from one backend table
    (``tweet_ingest.WARNING_MESSAGES`` / ``REFUSAL_MESSAGES``) shared with the
    bot's reply and the archive email, so the page renders what it is given.
    Branch on ``code``; ``message`` is prose and may be reworded.
    """

    code: str
    message: str


class TweetImportRead(BaseModel):
    """What one pasted post did, in the order the engine produced it.

    ``created`` holds new detections, ``updated`` open detections a re-import overwrote,
    ``skipped`` rows the import must not touch (published, closed, withheld) or found up to
    date. ``warnings`` is what review still has to answer, never a refusal. ``reason`` is the
    refusal when no detection was produced, else null. ``failed`` counts detections that raised
    mid-persist.
    """

    created: list[uuid.UUID]
    updated: list[uuid.UUID]
    skipped: list[uuid.UUID]
    warnings: list[ImportNote]
    reason: ImportNote | None
    failed: int

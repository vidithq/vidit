import re
import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.user import AuthorRef

_X_HANDLE_PATTERN = re.compile(r"^[a-z0-9_]{1,15}$")
_BLUESKY_HANDLE_PATTERN = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$"
)
_BLUESKY_DID_PATTERN = re.compile(r"^did:[a-z]+:[A-Za-z0-9._:%-]+$")


def _normalize_x_handle(v: str) -> str:
    cleaned = v.strip().removeprefix("@").lower()
    if not _X_HANDLE_PATTERN.fullmatch(cleaned):
        raise ValueError("15 characters at most: letters, digits and _")
    return cleaned


def _normalize_bluesky_handle(v: str) -> str:
    cleaned = v.strip().removeprefix("@").lower()
    if len(cleaned) > 253 or not _BLUESKY_HANDLE_PATTERN.fullmatch(cleaned):
        raise ValueError("Enter a valid Bluesky domain handle (for example analyst.bsky.social)")
    return cleaned


def _normalize_bluesky_did(v: str) -> str:
    cleaned = v.strip()
    if len(cleaned) > 255 or not _BLUESKY_DID_PATTERN.fullmatch(cleaned):
        raise ValueError("Enter a valid AT Protocol DID (for example did:plc:...)")
    return cleaned


# Every ``x_handle`` intake: one leading ``@`` stripped, lowercased, then the alphabet enforced.
XHandle = Annotated[str, AfterValidator(_normalize_x_handle)]
BlueskyHandle = Annotated[str, AfterValidator(_normalize_bluesky_handle)]
BlueskyDid = Annotated[str, AfterValidator(_normalize_bluesky_did)]


InviteCodeStatus = Literal["active", "exhausted", "revoked", "expired"]


class AdminInviteCodeCreate(BaseModel):
    """Body for `POST /admin/invite-codes`.

    Every code is single-use, so the audit trail (`used_by_id`, `used_at`) is
    unambiguous. ``x_handle`` optionally binds the code to an X handle that
    redemption copies onto the new account (same normalization as
    `PATCH /admin/users/{id}`).
    """

    model_config = ConfigDict(extra="forbid")

    expires_in_days: int | None = Field(default=None, ge=1, le=365)
    x_handle: XHandle | None = None
    bluesky_handle: BlueskyHandle | None = None
    bluesky_did: BlueskyDid | None = None


class AdminInviteRedeemerRead(BaseModel):
    """Onboarding snapshot of the account a code was redeemed by.

    Nested in `AdminInviteCodeRead` so the onboarding table needs no request
    per row. Same acting fields as `AdminUserRead` plus counters.
    """

    user_id: uuid.UUID
    username: str
    email: str
    is_admin: bool
    x_handle: str | None
    bluesky_handle: str | None = None
    bluesky_did: str | None = None
    is_invite_minting_enabled: bool
    # ``done`` archive-import jobs only.
    archives_imported: int
    # Sum of ``bot_mentions.created_event_count`` for the account's X handle.
    # Historical: a later-deleted detection still counted.
    bot_detection_count: int
    # Live drafts they own. The purge endpoint also sweeps soft-deleted
    # ones, so it may remove more.
    draft_count: int
    # Live ``geolocated`` events they own.
    geolocated_count: int
    # Most recent authenticated request (``users.last_seen_at``); NULL if never seen.
    last_seen_at: datetime | None
    # Set while the account is soft-deleted.
    deleted_at: datetime | None


class AdminInviteCodeRead(BaseModel):
    """Response shape for the admin invite-code list + create endpoints.

    ``status`` is computed at read time, never persisted, so an expired code
    stops showing active the moment ``expires_at`` passes.
    """

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    code: str
    expires_at: datetime | None
    created_at: datetime
    status: InviteCodeStatus
    # The X and Bluesky handles the code binds.
    x_handle: str | None
    bluesky_handle: str | None = None
    bluesky_did: str | None = None
    # The analyst who minted the code from Settings; NULL for an admin-minted
    # code, and once that account is erased.
    sponsor: AuthorRef | None
    # NULL while unredeemed, and once that account is erased.
    redeemer: AdminInviteRedeemerRead | None
    used_at: datetime | None
    can_revoke: bool
    can_delete: bool


class AdminUserRead(BaseModel):
    """User shape returned by the admin search endpoint: the bot-attribution
    `x_handle` plus `email`, which `UserProfile` omits.
    """

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    username: str
    email: str
    is_admin: bool
    x_handle: str | None
    bluesky_handle: str | None = None
    bluesky_did: str | None = None
    is_invite_minting_enabled: bool
    # Who minted the code the account was created from (``User.sponsor``).
    sponsor: AuthorRef | None
    created_at: datetime


class AdminUserDeleteResponse(BaseModel):
    """Response for `DELETE /admin/users/{id}`, with the cascade summary as a
    record of an irreversible action."""

    user_id: uuid.UUID
    username: str
    mode: Literal["soft", "hard"]
    deleted_at: datetime | None = None
    # Events cascaded with the account delete.
    cascaded_events: int = 0
    # Owned events handed to their earliest live co-geolocator instead of deleted.
    transferred_events: int = 0
    # Storage objects swept across those events (source and proof, derivatives
    # included), so higher than an event delete's media-row count.
    media_count: int = 0


class AdminUserRestoreResponse(BaseModel):
    user_id: uuid.UUID
    username: str
    # Events the soft delete hid, now live again.
    restored_events: int


SourceOutcome = Literal["deleted", "kept_in_owner_sources", "cited_by_event", "cited_by_case"]


class AdminEventDeleteSourceRead(BaseModel):
    """A source the hard-deleted event cited, named by its head, and what became of it."""

    source_id: uuid.UUID
    title: str
    outcome: SourceOutcome


class AdminEventDeleteResponse(BaseModel):
    event_id: uuid.UUID
    title: str
    mode: Literal["soft", "hard"]
    deleted_at: datetime | None = None
    # Stored files nothing names once the event is gone: proof images and the files of deleted
    # sources. Excludes the hero / thumb derivatives the sweep also removes.
    media_count: int = 0
    sources: list[AdminEventDeleteSourceRead] = []


class AdminCaseHideResponse(BaseModel):
    """Response for ``PATCH /admin/cases/{id}/moderation``.

    ``hidden_at`` is the stamp now carried (the original on an already
    withheld case, ``None`` once restored). Idempotent.
    """

    case_id: uuid.UUID
    title: str
    hidden_at: datetime | None


class AdminTakedownUpdate(BaseModel):
    """Body for ``PATCH /admin/{cases,sites,sources}/{id}/moderation``: withhold the row, or
    restore it."""

    model_config = ConfigDict(extra="forbid")

    hidden: bool


class AdminSiteModerationRead(BaseModel):
    """Response for ``PATCH /admin/sites/{id}/moderation``: the stamp the site now carries
    (``None`` once restored)."""

    site_id: uuid.UUID
    name: str
    hidden_at: datetime | None


class AdminSourceModerationRead(BaseModel):
    """Response for ``PATCH /admin/sources/{id}/moderation``: the stamp the source and every
    version of it now carry (``None`` once restored)."""

    source_id: uuid.UUID
    title: str
    hidden_at: datetime | None


class AdminAssistRunModerationRead(BaseModel):
    """Response for ``PATCH /admin/assist-runs/{id}/moderation``: the stamp the run now carries
    (``None`` once restored)."""

    assist_run_id: uuid.UUID
    hidden_at: datetime | None


class AdminEventModerationUpdate(BaseModel):
    """Body for ``PATCH /admin/events/{id}/moderation``.

    Two independent optional axes: ``is_graphic`` overrides the authors'
    declaration on every source of the event, ``hidden`` withholds or restores
    the event. ``None`` leaves that axis as is.
    """

    model_config = ConfigDict(extra="forbid")

    is_graphic: bool | None = None
    hidden: bool | None = None


class AdminEventModerationRead(BaseModel):
    """The moderation state of one event after the PATCH.

    Narrow on purpose: the full ``EventRead`` would make a toggle pay for the
    detail read's eager loads. ``hidden_at`` says when the takedown landed.
    """

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    # Whether any source is graphic (``Event.is_graphic``).
    is_graphic: bool
    hidden_at: datetime | None


class AdminPurgeDraftsResponse(BaseModel):
    """Response for `DELETE /admin/users/{id}/draft-events`: the
    broken-archive repair. Every draft the user owns is hard-deleted (rows
    + S3 media); the account is untouched."""

    user_id: uuid.UUID
    username: str
    deleted_events: int = 0
    # Storage objects swept (source and proof, derivatives included).
    media_count: int = 0


class AdminUserUpdate(BaseModel):
    """Body for `PATCH /admin/users/{id}`: an omitted field keeps its value.

    Setting ``x_handle`` or ``bluesky_handle`` to ``None`` clears the link.
    """

    model_config = ConfigDict(extra="forbid")

    x_handle: XHandle | None = None
    bluesky_handle: BlueskyHandle | None = None
    bluesky_did: BlueskyDid | None = None
    invite_minting: bool | None = None

    @field_validator("invite_minting")
    @classmethod
    def _invite_minting_not_null(cls, value: bool | None) -> bool:
        if value is None:
            raise ValueError("invite_minting is true or false")
        return value

    @model_validator(mode="after")
    def _one_field_at_least(self) -> "AdminUserUpdate":
        if not self.model_fields_set:
            raise ValueError("Send at least one field to update")
        return self


class AdminMaintenanceResponse(BaseModel):
    """Counts returned by ``POST /admin/maintenance/send-completion-digests``."""

    analysts_notified: int
    drafts_pending: int
    digest_send_failures: int


class AdminDetectionStatsRead(BaseModel):
    """Quality signal on the machine-extraction pipeline (admin-only).

    A machine detection is a row imported from X with an ``event_detections`` row.

    Reject-rate: the fraction of machine detections dismissed before
    publication, either closed by an owner straight out of ``draft``
    (``status = 'closed'``, ``version_no = 0``) or
    soft-deleted by an admin while ``draft`` (``deleted_at IS NOT NULL``,
    ``status = 'draft'``). A vouched (``geolocated``) detection is not a
    reject even if soft-deleted later; one awaiting review is not a reject yet.
    Both reject shapes are ones ``services/detection._row_disposition`` refuses
    to re-import. ``reject_rate`` is ``machine_rejected / machine_total`` (0..1,
    0 when there are none), counted over all machine rows, soft-deleted or not.

    One accepted edge, favouring over-counting: an account-departure cascade
    soft-delete counts that account's pending detections as rejects.

    The ``pending_*`` counts profile the live ``draft`` queue (machine rows,
    ``deleted_at IS NULL``): how many miss a piece the publish floor demands,
    so a poor extraction run shows before an analyst opens the queue.
    """

    machine_total: int
    machine_rejected: int
    reject_rate: float
    pending: int
    pending_missing_source_media: int
    pending_missing_proof_image: int
    pending_missing_source_url: int


class AdminAssistRunSummaryRead(BaseModel):
    """One recent geolocation assist run in the admin monitoring panel (includes spend)."""

    id: uuid.UUID
    mode: Literal["geolocate", "prove"]
    status: Literal["queued", "running", "succeeded", "failed", "cancelled"]
    outcome: Literal["place", "area", "none"] | None = None
    title: str | None = None
    author_username: str
    cost_usd: float | None = None
    duration_s: float | None = None
    published_event_id: uuid.UUID | None = None
    created_at: datetime


class AdminAssistStatsRead(BaseModel):
    """Operational telemetry and spend monitoring for geolocation assist (admin-only)."""

    enabled: bool
    allowed_usernames: list[str]
    daily_geolocate_limit: int
    daily_prove_limit: int
    monthly_budget_usd: float
    budget_exhausted: bool
    active_runs: int
    today_geolocate_runs: int
    today_prove_runs: int
    today_spend_usd: float
    month_total_runs: int
    month_geolocate_runs: int
    month_prove_runs: int
    month_place_runs: int
    month_area_runs: int
    month_none_runs: int
    month_failed_runs: int
    month_cancelled_runs: int
    month_spend_usd: float
    month_avg_cost_usd: float | None = None
    recent_runs: list[AdminAssistRunSummaryRead]

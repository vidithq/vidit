import re
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.routing import APIRoute

from app.config import settings
from app.dependencies import LAST_SEEN_THROTTLE
from app.main import app
from app.models.archive_import_job import ArchiveImportJob
from app.models.assist_run import AssistRun
from app.models.audit_log import ACTION_LOGIN, AuditLog
from app.models.bot_mention import BotMention
from app.models.event import (
    STATUS_CLOSED,
    STATUS_DRAFT,
    STATUS_GEOLOCATED,
    Event,
)
from app.models.invite_code import InviteCode
from app.models.media import Media
from app.models.source import EventSource, Source
from app.models.upload import UPLOAD_TTL, Upload
from app.models.user import User
from app.services import storage as storage_module
from tests._fixtures import (
    TINY_JPEG,
    audit_row,
    client,
    fake_sha256,
    make_event,
    source,
    store_bytes,
    stored_keys,
    stored_path,
)
from tests.conftest import DEFAULT_PASSWORD, login_as


def test_auth_me_carries_the_admin_role(admin_user, regular_user):
    assert client.get("/api/v1/auth/me", headers=login_as(client, admin_user)).json()["is_admin"]
    client.cookies.clear()
    body = client.get("/api/v1/auth/me", headers=login_as(client, regular_user)).json()
    assert body["is_admin"] is False


_ADMIN_ROUTES = sorted(
    (method, route.path)
    for route in app.routes
    if isinstance(route, APIRoute) and route.path.startswith("/api/v1/admin/")
    for method in route.methods
)


@pytest.mark.parametrize(
    ("method", "path"), _ADMIN_ROUTES, ids=[f"{m} {p}" for m, p in _ADMIN_ROUTES]
)
def test_every_admin_route_refuses_a_regular_user(regular_user, method, path):
    url = re.sub(r"\{[^}]+\}", str(uuid.UUID(int=0)), path)
    response = client.request(method, url, headers=login_as(client, regular_user))
    assert response.status_code == 403, response.text


@pytest.mark.parametrize(
    ("method", "path", "code"),
    [
        ("POST", "/api/v1/admin/invite-codes/{id}/revoke", None),
        ("DELETE", "/api/v1/admin/invite-codes/{id}", None),
        ("DELETE", "/api/v1/admin/users/{id}/draft-events", None),
        ("POST", "/api/v1/admin/users/{id}/restore", None),
        ("POST", "/api/v1/admin/users/{id}/assist-quota/reset", "user_not_found"),
        ("DELETE", "/api/v1/admin/users/{id}", "user_not_found"),
        ("DELETE", "/api/v1/admin/events/{id}", "event_not_found"),
    ],
)
def test_admin_routes_404_on_an_unknown_id(admin_user, method, path, code):
    url = path.format(id=uuid.uuid4())
    response = client.request(method, url, headers=login_as(client, admin_user))
    assert response.status_code == 404
    if code is not None:
        assert response.json()["detail"]["code"] == code


def test_create_invite_code_persists_and_returns_active(admin_user, db):
    response = client.post(
        "/api/v1/admin/invite-codes",
        json={"expires_in_days": 7},
        headers=login_as(client, admin_user),
    )
    assert response.status_code == 201
    body = response.json()
    # Codes are single-use: each names exactly one analyst.
    assert body["status"] == "active"
    assert body["expires_at"] is not None
    assert body["redeemer"] is None
    assert body["x_handle"] is None

    invite = db.query(InviteCode).filter(InviteCode.id == uuid.UUID(body["id"])).first()
    assert invite is not None
    assert invite.code == body["code"]


def test_create_invite_code_writes_admin_event(admin_user, db):
    response = client.post(
        "/api/v1/admin/invite-codes",
        json={},
        headers=login_as(client, admin_user),
    )
    assert response.status_code == 201
    invite_id = uuid.UUID(response.json()["id"])

    event = audit_row(db, admin_user, "invite_created")
    assert event.target == {"invite_code_id": str(invite_id)}


def test_create_invite_code_binds_x_handle_stripped_and_lowercased(admin_user, db):
    response = client.post(
        "/api/v1/admin/invite-codes",
        json={"x_handle": "@Invited_Analyst"},
        headers=login_as(client, admin_user),
    )
    assert response.status_code == 201
    body = response.json()
    assert body["x_handle"] == "invited_analyst"

    invite = db.query(InviteCode).filter(InviteCode.id == uuid.UUID(body["id"])).first()
    assert invite is not None
    assert invite.x_handle == "invited_analyst"

    event = audit_row(db, admin_user, "invite_created")
    assert event.target == {"invite_code_id": body["id"], "x_handle": "invited_analyst"}


def test_create_invite_code_409_when_x_handle_already_linked(admin_user, regular_user, db):
    regular_user.x_handle = f"taken{uuid.uuid4().hex[:8]}"
    db.commit()
    response = client.post(
        "/api/v1/admin/invite-codes",
        json={"x_handle": regular_user.x_handle},
        headers=login_as(client, admin_user),
    )
    assert response.status_code == 409
    assert response.json()["detail"] == {
        "code": "x_handle_conflict",
        "message": "x_handle is already linked to another account",
    }


def test_create_invite_code_422_on_invalid_x_handle(admin_user):
    response = client.post(
        "/api/v1/admin/invite-codes",
        json={"x_handle": "not a handle!"},
        headers=login_as(client, admin_user),
    )
    assert response.status_code == 422
    [error] = response.json()["detail"]
    assert error["loc"][-1] == "x_handle"
    assert error["msg"] == "Value error, 15 characters at most: letters, digits and _"


def test_list_invite_codes_includes_status(admin_user):
    create_response = client.post(
        "/api/v1/admin/invite-codes",
        json={},
        headers=login_as(client, admin_user),
    )
    code = create_response.json()["code"]

    list_response = client.get("/api/v1/admin/invite-codes", headers=login_as(client, admin_user))
    assert list_response.status_code == 200
    rows = list_response.json()
    matching = [r for r in rows if r["code"] == code]
    assert len(matching) == 1
    assert matching[0]["status"] == "active"
    assert (matching[0]["can_revoke"], matching[0]["can_delete"]) == (True, True)


def test_list_invite_codes_pages_on_a_cursor(admin_user):
    """The append-only invite table is read a bounded page at a time."""
    headers = login_as(client, admin_user)
    created = set()
    for _ in range(3):
        created.add(
            client.post("/api/v1/admin/invite-codes", json={}, headers=headers).json()["id"]
        )

    first = client.get("/api/v1/admin/invite-codes?limit=2", headers=headers)
    assert first.status_code == 200
    assert len(first.json()) == 2

    second = client.get(first.links["next"]["url"], headers=headers)
    assert second.status_code == 200
    walked = [row["id"] for row in first.json()] + [row["id"] for row in second.json()]
    assert len(walked) == len(set(walked)), "a row was served twice"
    assert created <= set(walked)


def test_list_invite_codes_rejects_garbage_paging(admin_user):
    headers = login_as(client, admin_user)
    for query in ("limit=0", "limit=abc", "cursor=garbage"):
        response = client.get(f"/api/v1/admin/invite-codes?{query}", headers=headers)
        assert response.status_code == 422, f"expected 422 for {query!r}"


def test_revoke_invite_code_marks_revoked(admin_user):
    create_response = client.post(
        "/api/v1/admin/invite-codes",
        json={},
        headers=login_as(client, admin_user),
    )
    invite_id = create_response.json()["id"]

    revoke_response = client.post(
        f"/api/v1/admin/invite-codes/{invite_id}/revoke",
        headers=login_as(client, admin_user),
    )
    assert revoke_response.status_code == 200
    body = revoke_response.json()
    assert body["status"] == "revoked"
    assert (body["can_revoke"], body["can_delete"]) == (False, True)


@pytest.mark.parametrize("revoked", [False, True], ids=["unused", "revoked-but-unused"])
def test_delete_invite_code_drops_an_unused_row(admin_user, db, revoked):
    headers = login_as(client, admin_user)
    created = client.post("/api/v1/admin/invite-codes", json={}, headers=headers).json()
    invite_id = uuid.UUID(created["id"])
    if revoked:
        client.post(f"/api/v1/admin/invite-codes/{invite_id}/revoke", headers=headers)

    response = client.delete(f"/api/v1/admin/invite-codes/{invite_id}", headers=headers)

    assert response.status_code == 204
    assert response.content == b""
    db.expire_all()
    assert db.query(InviteCode).filter(InviteCode.id == invite_id).first() is None


def test_delete_invite_code_writes_admin_event_carrying_the_code(admin_user, db):
    headers = login_as(client, admin_user)
    created = client.post("/api/v1/admin/invite-codes", json={}, headers=headers).json()

    client.delete(f"/api/v1/admin/invite-codes/{created['id']}", headers=headers)

    db.expire_all()
    event = audit_row(db, admin_user, "invite_deleted")
    assert event.target == {"invite_code_id": created["id"], "code": created["code"]}


def test_delete_invite_code_409_when_redeemed(admin_user, regular_user, db):
    invite_id = _redeem(db, regular_user).id
    response = client.delete(
        f"/api/v1/admin/invite-codes/{invite_id}",
        headers=login_as(client, admin_user),
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "invite_code_used"
    db.expire_all()
    assert db.query(InviteCode).filter(InviteCode.id == invite_id).first() is not None
    rows = client.get("/api/v1/admin/invite-codes", headers=login_as(client, admin_user)).json()
    redeemed = next(r for r in rows if r["id"] == str(invite_id))
    assert (redeemed["can_revoke"], redeemed["can_delete"]) == (False, False)


def test_list_invite_codes_carries_redeemer_onboarding_stats(admin_user, regular_user, db):
    handle = f"redeem{uuid.uuid4().hex[:8]}"
    regular_user.x_handle = handle
    invite = _redeem(db, regular_user)
    job = ArchiveImportJob(
        owner_id=regular_user.id, zip_key=f"staging/{uuid.uuid4().hex}.zip", status="done"
    )
    mention = BotMention(
        mention_post_id=uuid.uuid4().int >> 66,
        author_x_handle=handle.upper(),
        status="done",
        outcome="created",
        created_event_count=3,
    )
    login_event = AuditLog(actor_id=regular_user.id, action=ACTION_LOGIN)
    assist_geo = AssistRun(
        user_id=regular_user.id,
        mode="geolocate",
        status="succeeded",
        outcome="place",
        source_kind="link",
    )
    assist_prove = AssistRun(
        user_id=regular_user.id,
        mode="prove",
        status="failed",
        source_kind="link",
    )
    db.add_all([job, mention, login_event, assist_geo, assist_prove])
    db.commit()
    make_event(db, author=regular_user, status=STATUS_DRAFT)
    make_event(db, author=regular_user)
    try:
        rows = client.get("/api/v1/admin/invite-codes", headers=login_as(client, admin_user)).json()
        row = next(r for r in rows if r["code"] == invite.code)
        redeemer = row["redeemer"]
        assert redeemer["username"] == regular_user.username
        assert redeemer["x_handle"] == handle
        assert redeemer["archives_imported"] == 1
        # Case-insensitive handle match.
        assert redeemer["bot_detection_count"] == 3
        assert redeemer["draft_count"] == 1
        assert redeemer["geolocated_count"] == 1
        assert redeemer["assist_run_count"] == 2
        assert regular_user.last_seen_at is None
        assert redeemer["last_seen_at"] is None
    finally:
        db.expire_all()
        db.query(BotMention).filter(BotMention.id == mention.id).delete()
        db.commit()


def test_list_invite_codes_matches_mixed_case_user_x_handle(admin_user, regular_user, db):
    handle = f"Mixed{uuid.uuid4().hex[:8]}"
    regular_user.x_handle = handle
    invite = _redeem(db, regular_user)
    mention = BotMention(
        mention_post_id=uuid.uuid4().int >> 66,
        author_x_handle=handle.lower(),
        status="done",
        outcome="created",
        created_event_count=2,
    )
    db.add(mention)
    db.commit()
    try:
        rows = client.get("/api/v1/admin/invite-codes", headers=login_as(client, admin_user)).json()
        row = next(r for r in rows if r["code"] == invite.code)
        assert row["redeemer"]["bot_detection_count"] == 2
        assert row["redeemer"]["assist_run_count"] == 0
    finally:
        db.expire_all()
        db.query(BotMention).filter(BotMention.id == mention.id).delete()
        db.commit()


def _redeem(db, user: User) -> InviteCode:
    """Bind a fresh invite code to ``user`` so the onboarding list carries them."""
    invite = InviteCode(
        code=f"code{uuid.uuid4().hex[:12]}",
        used_by_id=user.id,
        used_at=datetime.now(UTC),
    )
    db.add(invite)
    db.commit()
    return invite


def _stored_last_seen(db, user: User) -> datetime | None:
    """``users.last_seen_at`` re-read from the row, not from a stale identity map."""
    db.expire_all()
    return db.query(User.last_seen_at).filter(User.id == user.id).scalar()


def test_authenticated_request_stamps_last_seen_and_the_onboarding_row_reads_it(
    admin_user, regular_user, db
):
    invite = _redeem(db, regular_user)
    assert client.get("/api/v1/auth/me", headers=login_as(client, regular_user)).status_code == 200
    stamped = _stored_last_seen(db, regular_user)
    assert stamped is not None
    client.cookies.clear()

    rows = client.get("/api/v1/admin/invite-codes", headers=login_as(client, admin_user)).json()
    row = next(r for r in rows if r["code"] == invite.code)
    assert datetime.fromisoformat(row["redeemer"]["last_seen_at"]) == stamped


def test_last_seen_is_rewritten_once_per_throttle_window(regular_user, db):
    """A second request inside the window costs no UPDATE; one past it stamps again."""
    headers = login_as(client, regular_user)
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 200
    first = _stored_last_seen(db, regular_user)
    assert first is not None

    assert client.get("/api/v1/auth/me", headers=headers).status_code == 200
    assert _stored_last_seen(db, regular_user) == first

    # Age the stored value past the window; the next request has to move it.
    stale = datetime.now(UTC) - LAST_SEEN_THROTTLE - timedelta(minutes=1)
    db.query(User).filter(User.id == regular_user.id).update({User.last_seen_at: stale})
    db.commit()
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 200
    refreshed = _stored_last_seen(db, regular_user)
    assert refreshed is not None and refreshed > stale


def test_purge_draft_events_sweeps_drafts_and_keeps_the_rest(admin_user, regular_user, db):
    detected_id = make_event(
        db, author=regular_user, status=STATUS_DRAFT, lat=None, lng=None, source_url=None
    ).id
    geolocated_id = make_event(db, author=regular_user, source_url=None).id

    response = client.delete(
        f"/api/v1/admin/users/{regular_user.id}/draft-events",
        headers=login_as(client, admin_user),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["username"] == regular_user.username
    assert body["deleted_events"] == 1

    db.expire_all()
    assert db.query(Event).filter(Event.id == detected_id).first() is None
    assert db.query(Event).filter(Event.id == geolocated_id).first() is not None
    assert db.query(User).filter(User.id == regular_user.id).first() is not None

    audit = audit_row(db, admin_user, "draft_events_purged")
    assert audit.target["deleted_events"] == 1


def test_login_auto_promotes_when_email_matches_admin_emails(monkeypatch, db, live_user):
    monkeypatch.setattr(settings, "admin_emails", live_user.email)
    response = client.post(
        "/api/v1/auth/login",
        json={"email": live_user.email, "password": DEFAULT_PASSWORD},
    )
    assert response.status_code == 200

    db.expire_all()
    promoted = db.query(User).filter(User.id == live_user.id).first()
    assert promoted is not None
    assert promoted.is_admin is True


def test_search_users_returns_matches_for_admin(admin_user, regular_user):
    response = client.get(
        f"/api/v1/admin/users?q={regular_user.username[:6]}",
        headers=login_as(client, admin_user),
    )
    assert response.status_code == 200
    rows = response.json()
    target = next(r for r in rows if r["id"] == str(regular_user.id))
    assert target["email"] == regular_user.email


@pytest.mark.parametrize("q", ["%", "_"])
def test_search_users_treats_like_wildcards_literally(admin_user, regular_user, q):
    response = client.get(
        "/api/v1/admin/users", params={"q": q}, headers=login_as(client, admin_user)
    )
    assert response.status_code == 200
    assert all(q in r["username"] or q in r["email"] for r in response.json())


def test_search_users_returns_empty_for_blank_query(admin_user):
    response = client.get("/api/v1/admin/users?q=", headers=login_as(client, admin_user))
    assert response.status_code == 200
    assert response.json() == []


@pytest.mark.parametrize(
    ("raw", "handle"), [("@OSINT_Hawk", "osint_hawk"), ("plain_handle", "plain_handle")]
)
def test_set_x_handle_normalizes_and_writes_audit(admin_user, regular_user, db, raw, handle):
    response = client.patch(
        f"/api/v1/admin/users/{regular_user.id}",
        json={"x_handle": raw},
        headers=login_as(client, admin_user),
    )
    assert response.status_code == 200
    assert response.json()["x_handle"] == handle

    db.expire_all()
    refreshed = db.query(User).filter(User.id == regular_user.id).first()
    assert refreshed.x_handle == handle

    event = audit_row(db, admin_user, "x_handle_linked")
    assert event.target == {"user_id": str(regular_user.id), "x_handle": handle}


def test_clear_x_handle_with_null(admin_user, regular_user, db):
    client.patch(
        f"/api/v1/admin/users/{regular_user.id}",
        json={"x_handle": "to_clear"},
        headers=login_as(client, admin_user),
    )
    response = client.patch(
        f"/api/v1/admin/users/{regular_user.id}",
        json={"x_handle": None},
        headers=login_as(client, admin_user),
    )
    assert response.status_code == 200
    assert response.json()["x_handle"] is None

    db.expire_all()
    refreshed = db.query(User).filter(User.id == regular_user.id).first()
    assert refreshed.x_handle is None

    event = audit_row(db, admin_user, "x_handle_cleared")
    assert event.target == {"user_id": str(regular_user.id)}


def test_set_x_handle_409_when_linked_to_another_user(admin_user, regular_user, make_user, db):
    held_handle = make_user("holder", x_handle=f"held{uuid.uuid4().hex[:8]}").x_handle
    response = client.patch(
        f"/api/v1/admin/users/{regular_user.id}",
        json={"x_handle": held_handle},
        headers=login_as(client, admin_user),
    )
    assert response.status_code == 409
    assert response.json()["detail"] == {
        "code": "x_handle_conflict",
        "message": "x_handle is already linked to another account",
    }
    db.expire_all()
    refreshed = db.query(User).filter(User.id == regular_user.id).first()
    assert refreshed.x_handle is None


@pytest.mark.parametrize(
    "bad_handle",
    ["", "@", "with space", "hyphen-ated", "waytoolonghandle1", "@@double", "émoji"],
)
def test_set_x_handle_422_on_invalid_handle(admin_user, regular_user, bad_handle):
    response = client.patch(
        f"/api/v1/admin/users/{regular_user.id}",
        json={"x_handle": bad_handle},
        headers=login_as(client, admin_user),
    )
    assert response.status_code == 422


def test_update_user_sets_both_fields_with_one_audit_row_each(admin_user, regular_user, db):
    response = client.patch(
        f"/api/v1/admin/users/{regular_user.id}",
        json={"x_handle": "both_fields", "invite_minting": False},
        headers=login_as(client, admin_user),
    )
    assert response.status_code == 200, response.text
    assert response.json()["x_handle"] == "both_fields"
    assert response.json()["is_invite_minting_enabled"] is False
    actions = sorted(
        row.action for row in db.query(AuditLog).filter(AuditLog.actor_id == admin_user.id)
    )
    assert actions == ["invite_minting_disabled", "x_handle_linked"]


@pytest.mark.parametrize("body", [{}, {"invite_minting": None}, {"enabled": False}])
def test_update_user_422_on_an_empty_or_unknown_body(admin_user, regular_user, body):
    response = client.patch(
        f"/api/v1/admin/users/{regular_user.id}", json=body, headers=login_as(client, admin_user)
    )
    assert response.status_code == 422


def test_update_user_leaves_an_omitted_field_alone(admin_user, regular_user, db):
    regular_user.x_handle = "kept_handle"
    db.commit()
    response = client.patch(
        f"/api/v1/admin/users/{regular_user.id}",
        json={"invite_minting": False},
        headers=login_as(client, admin_user),
    )
    assert response.json()["x_handle"] == "kept_handle"


def test_set_x_handle_404_for_soft_deleted_user(admin_user, regular_user, db):
    regular_user.deleted_at = datetime.now(UTC)
    db.commit()

    response = client.patch(
        f"/api/v1/admin/users/{regular_user.id}",
        json={"x_handle": "some_handle"},
        headers=login_as(client, admin_user),
    )
    assert response.status_code == 404


LOCAL = "http://localhost:8000/local-storage"


def _media(key: str, kind: str = "image") -> Media:
    return Media(sha256=fake_sha256(), storage_url=f"{LOCAL}/{key}", kind=kind)


def _copy_holder(db, owner: User, key: str) -> None:
    """An event of ``owner`` whose source copies the stored object at ``key``."""
    make_event(db, author=owner, sources=[source("https://example.com/source", media=_media(key))])


def _store_with_derivatives(key: str) -> set[str]:
    """Stage the image at ``key`` and its ``_hero`` / ``_thumb`` siblings; the keys staged."""
    stem = key.rsplit(".", 1)[0]
    keys = {key, f"{stem}_hero.jpg", f"{stem}_thumb.jpg"}
    for each in keys:
        store_bytes(TINY_JPEG, each)
    return keys


@pytest.fixture
def published_event(db, regular_user):
    return make_event(db, author=regular_user, capture_device=None)


def test_soft_delete_event_stamps_once_and_writes_one_admin_event(admin_user, published_event, db):
    """A second call keeps the first stamp and writes no second audit row."""
    geo_id, title = published_event.id, published_event.title
    headers = login_as(client, admin_user)
    first = client.delete(f"/api/v1/admin/events/{geo_id}", headers=headers)
    assert first.status_code == 200
    body = first.json()
    assert body["mode"] == "soft"
    assert body["deleted_at"] is not None
    assert body["event_id"] == str(geo_id)

    db.expire_all()
    refreshed = db.query(Event).filter(Event.id == geo_id).first()
    assert refreshed is not None
    assert refreshed.deleted_at is not None

    second = client.delete(f"/api/v1/admin/events/{geo_id}", headers=headers)
    assert second.status_code == 200
    assert second.json()["deleted_at"] == body["deleted_at"]

    event = audit_row(db, admin_user, "event_soft_deleted")
    assert event.target == {"event_id": str(geo_id), "title": title}


def test_soft_deleted_row_hidden_from_author_count(admin_user, regular_user, published_event):
    before = client.get(f"/api/v1/users/{regular_user.username}/stats").json()
    assert before["geolocated_count"] == 1

    client.delete(
        f"/api/v1/admin/events/{published_event.id}",
        headers=login_as(client, admin_user),
    )

    after = client.get(f"/api/v1/users/{regular_user.username}/stats").json()
    assert after["geolocated_count"] == before["geolocated_count"] - 1


def test_hard_delete_drops_row_and_writes_event(admin_user, published_event, db):
    # Capture before the API removes the row (a refresh after deletion raises ObjectDeletedError).
    geo_id = published_event.id
    geo_title = published_event.title

    response = client.delete(
        f"/api/v1/admin/events/{geo_id}?hard=true",
        headers=login_as(client, admin_user),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["mode"] == "hard"
    assert body["deleted_at"] is None
    assert body["event_id"] == str(geo_id)
    assert body["title"] == geo_title

    db.expire_all()
    assert db.query(Event).filter(Event.id == geo_id).first() is None

    event = audit_row(db, admin_user, "event_hard_deleted")
    assert event.target["event_id"] == str(geo_id)


def test_hard_delete_sweeps_image_derivatives(admin_user, published_event, db):
    """GDPR erasure leaves nothing on S3: every image's ``_hero`` / ``_thumb`` keys reach the
    sweep too, a proof image's included."""
    geo_id = published_event.id
    stem = uuid.uuid4().hex
    published_event.sources[0].media = _media(f"uploads/{stem}.png")
    published_event.media = [_media(f"proof_images/{stem}.jpg")]
    db.commit()
    staged = _store_with_derivatives(f"uploads/{stem}.png") | _store_with_derivatives(
        f"proof_images/{stem}.jpg"
    )
    assert stored_keys() == staged

    response = client.delete(
        f"/api/v1/admin/events/{geo_id}?hard=true",
        headers=login_as(client, admin_user),
    )
    assert response.status_code == 200

    assert stored_keys() == set()


def test_hard_delete_keeps_a_file_a_copy_on_another_event_names(
    admin_user, published_event, second_user, db
):
    """A source copied onto another event shares the stored object: erasing one event drops its
    media row and leaves the object to the copy."""
    key = f"uploads/{uuid.uuid4().hex}.jpg"
    published_event.sources[0].media = _media(key)
    _copy_holder(db, second_user, key)
    staged = _store_with_derivatives(key)

    response = client.delete(
        f"/api/v1/admin/events/{published_event.id}?hard=true",
        headers=login_as(client, admin_user),
    )
    assert response.status_code == 200
    assert stored_keys() == staged
    db.expire_all()
    assert db.query(Media).filter(Media.storage_url == f"{LOCAL}/{key}").count() == 1


def test_hard_delete_user_sweeps_source_image_derivatives(admin_user, regular_user, db):
    """Same derivative coverage on user-level erasure."""
    detection_id = _seed_detection(db, regular_user)
    assert _store_with_derivatives(f"uploads/{detection_id}.jpg") == stored_keys()

    response = client.delete(
        f"/api/v1/admin/users/{regular_user.id}?hard=true",
        headers=login_as(client, admin_user),
    )
    assert response.status_code == 200

    assert stored_keys() == set()
    assert response.json()["media_count"] == 1


def test_hard_delete_user_sweeps_their_staged_uploads(admin_user, regular_user, db):
    """A file the account staged and no event took yet is erased with it."""
    key = f"uploads/{uuid.uuid4().hex}.mp4"
    db.add(
        Upload(
            uploader_id=regular_user.id,
            storage_key=key,
            kind="video",
            sha256=fake_sha256(),
            expires_at=datetime.now(UTC) + UPLOAD_TTL,
        )
    )
    db.commit()
    store_bytes(b"clip", key)

    response = client.delete(
        f"/api/v1/admin/users/{regular_user.id}?hard=true",
        headers=login_as(client, admin_user),
    )
    assert response.status_code == 200

    assert not stored_path(key).exists()
    db.expire_all()
    assert db.query(Upload).filter(Upload.storage_key == key).count() == 0


def test_hard_delete_user_keeps_a_file_a_copy_on_another_event_names(
    admin_user, regular_user, second_user, db
):
    """The erasure drops the account's events, but an object a copy on someone else's event
    still names stays in storage."""
    detection_id = _seed_detection(db, regular_user)
    key = f"uploads/{detection_id}.jpg"
    _copy_holder(db, second_user, key)
    staged = _store_with_derivatives(key)

    response = client.delete(
        f"/api/v1/admin/users/{regular_user.id}?hard=true",
        headers=login_as(client, admin_user),
    )
    assert response.status_code == 200
    assert stored_keys() == staged
    db.expire_all()
    assert db.query(Event).filter(Event.id == detection_id).first() is None
    assert db.query(Media).filter(Media.storage_url == f"{LOCAL}/{key}").count() == 1


def test_hard_delete_user_sweeps_their_avatar(admin_user, regular_user, db):
    """The profile picture is personal data: it is erased with the account, not left addressable."""
    storage = storage_module.get_storage()
    key = f"avatars/{regular_user.id}/{uuid.uuid4()}.jpg"
    store_bytes(TINY_JPEG, key)
    stored = stored_path(key)
    assert stored.is_file()

    regular_user.avatar_url = storage.public_url(key)
    db.commit()

    response = client.delete(
        f"/api/v1/admin/users/{regular_user.id}?hard=true",
        headers=login_as(client, admin_user),
    )
    assert response.status_code == 200
    assert not stored.exists()


def test_soft_delete_user_marks_deleted_at_and_cascades_geos(
    admin_user, regular_user, published_event, db
):
    regular_user.x_handle = f"freed{uuid.uuid4().hex[:8]}"
    db.commit()

    response = client.delete(
        f"/api/v1/admin/users/{regular_user.id}",
        headers=login_as(client, admin_user),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["mode"] == "soft"
    assert body["deleted_at"] is not None
    assert body["cascaded_events"] == 1

    db.expire_all()
    refreshed_user = db.query(User).filter(User.id == regular_user.id).first()
    assert refreshed_user.deleted_at is not None
    # The handle is released with the tombstone (the UNIQUE spans tombstoned rows and PATCH refuses them).
    assert refreshed_user.x_handle is None
    refreshed_geo = db.query(Event).filter(Event.id == published_event.id).first()
    assert refreshed_geo.deleted_at is not None


def test_restore_user_revives_the_account_and_the_events_its_soft_delete_hid(
    admin_user, regular_user, published_event, db
):
    """An event soft-deleted on its own carries another stamp and stays deleted."""
    earlier = make_event(db, author=regular_user, source_url=None)
    earlier.deleted_at = datetime.now(UTC) - timedelta(days=1)
    db.commit()
    headers = login_as(client, admin_user)
    client.delete(f"/api/v1/admin/users/{regular_user.id}", headers=headers)

    response = client.post(f"/api/v1/admin/users/{regular_user.id}/restore", headers=headers)
    assert response.status_code == 200, response.text
    assert response.json() == {
        "user_id": str(regular_user.id),
        "username": regular_user.username,
        "restored_events": 1,
    }

    db.expire_all()
    assert db.get(User, regular_user.id).deleted_at is None
    assert db.get(Event, published_event.id).deleted_at is None
    assert db.get(Event, earlier.id).deleted_at is not None
    assert client.get(f"/api/v1/users/{regular_user.username}").status_code == 200
    audit = audit_row(db, admin_user, "user_restored")
    assert audit.target["restored_events"] == 1


def test_restore_user_is_a_no_op_on_a_live_account(admin_user, regular_user, db):
    response = client.post(
        f"/api/v1/admin/users/{regular_user.id}/restore", headers=login_as(client, admin_user)
    )
    assert response.status_code == 200, response.text
    assert response.json()["restored_events"] == 0
    assert audit_row(db, admin_user, "user_restored") is None


def test_list_invite_codes_marks_a_soft_deleted_redeemer(admin_user, regular_user, db):
    invite = _redeem(db, regular_user)
    headers = login_as(client, admin_user)
    deleted = client.delete(f"/api/v1/admin/users/{regular_user.id}", headers=headers).json()
    rows = client.get("/api/v1/admin/invite-codes", headers=headers).json()
    row = next(r for r in rows if r["code"] == invite.code)
    assert row["redeemer"]["deleted_at"] == deleted["deleted_at"]


def test_hard_delete_user_drops_row_and_events(admin_user, regular_user, published_event, db):
    """GDPR erasure takes the user's events, detections included; their media cascade via the
    source FK, and the S3 sweep after commit is counted in ``media_count``."""
    user_id = regular_user.id
    geo_id = published_event.id
    detection_id = _seed_detection(db, regular_user)
    media_id = (
        db.query(Media.id)
        .join(Source, Source.id == Media.source_id)
        .join(EventSource, EventSource.source_id == Source.id)
        .filter(EventSource.event_id == detection_id)
        .scalar()
    )

    response = client.delete(
        f"/api/v1/admin/users/{user_id}?hard=true",
        headers=login_as(client, admin_user),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["mode"] == "hard"
    assert body["deleted_at"] is None
    assert body["cascaded_events"] == 2
    assert body["media_count"] == 1

    db.expire_all()
    assert db.query(User).filter(User.id == user_id).first() is None
    assert db.query(Event).filter(Event.id.in_([geo_id, detection_id])).first() is None
    assert db.query(Media).filter(Media.id == media_id).first() is None

    event = audit_row(db, admin_user, "user_hard_deleted")
    assert event.target["user_id"] == str(user_id)


def test_hard_delete_user_preserves_invite_codes(admin_user, make_user, db):
    """Hard-deleting a user nulls their FK on ``invite_codes`` instead of cascading: the codes are platform audit trail, not the user's personal data."""
    user = make_user("audit")
    user_id = user.id

    invite = InviteCode(code=f"audit-code-{uuid.uuid4().hex}", used_by_id=user_id)
    db.add(invite)
    db.commit()
    invite_id = invite.id

    response = client.delete(
        f"/api/v1/admin/users/{user_id}?hard=true",
        headers=login_as(client, admin_user),
    )
    assert response.status_code == 200

    db.expire_all()
    assert db.query(User).filter(User.id == user_id).first() is None
    surviving = db.query(InviteCode).filter(InviteCode.id == invite_id).first()
    assert surviving is not None
    assert surviving.used_by_id is None

    db.delete(surviving)
    db.commit()


def test_search_users_excludes_soft_deleted(admin_user, regular_user, db):
    # Soft-delete directly, independent of the admin DELETE endpoint.
    regular_user.deleted_at = datetime.now(UTC)
    db.commit()

    response = client.get(
        f"/api/v1/admin/users?q={regular_user.username}",
        headers=login_as(client, admin_user),
    )
    assert response.status_code == 200
    rows = response.json()
    assert all(r["id"] != str(regular_user.id) for r in rows)


def _seed_detection(db, author: User) -> uuid.UUID:
    """A ``draft`` event with one source image at ``uploads/<id>.jpg``."""
    detection = make_event(db, author=author, status=STATUS_DRAFT, capture_device=None)
    detection.sources[0].media = _media(f"uploads/{detection.id}.jpg")
    db.commit()
    return detection.id


def test_soft_delete_user_cascades_to_detected_events(admin_user, regular_user, db):
    """Banning a user hides their detections like their published events; one ``cascaded_events`` count covers both."""
    detection_id = _seed_detection(db, regular_user)

    response = client.delete(
        f"/api/v1/admin/users/{regular_user.id}",
        headers=login_as(client, admin_user),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["mode"] == "soft"
    # One detection flipped.
    assert body["cascaded_events"] == 1

    db.expire_all()
    cascaded = db.query(Event).filter(Event.id == detection_id).one()
    assert cascaded.deleted_at is not None
    listing = client.get("/api/v1/events?status=draft").json()
    assert all(row["id"] != str(detection_id) for row in listing)


def test_soft_delete_user_cascade_count_is_idempotent(admin_user, regular_user, db):
    """Re-soft-deleting a soft-deleted user returns 0 cascades: the audit log records only what this call flipped."""
    _seed_detection(db, regular_user)

    first = client.delete(
        f"/api/v1/admin/users/{regular_user.id}",
        headers=login_as(client, admin_user),
    )
    second = client.delete(
        f"/api/v1/admin/users/{regular_user.id}",
        headers=login_as(client, admin_user),
    )
    assert first.status_code == second.status_code == 200
    assert first.json()["deleted_at"] == second.json()["deleted_at"]
    assert first.json()["cascaded_events"] == 1
    assert second.json()["cascaded_events"] == 0


def test_soft_delete_user_writes_admin_event(admin_user, regular_user, db):
    """The audit row names the user and carries the cascade count (detections included in ``cascaded_events``)."""
    _seed_detection(db, regular_user)

    client.delete(
        f"/api/v1/admin/users/{regular_user.id}",
        headers=login_as(client, admin_user),
    )
    event = audit_row(db, admin_user, "user_soft_deleted")
    assert event.target["user_id"] == str(regular_user.id)
    assert event.target["username"] == regular_user.username
    assert event.target["cascaded_events"] == 1


def _detection_stats(admin_user):
    response = client.get(
        "/api/v1/admin/detection-stats",
        headers=login_as(client, admin_user),
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_detection_stats_401_for_anonymous():
    response = client.get("/api/v1/admin/detection-stats")
    assert response.status_code == 401


_STATS = (
    "machine_total",
    "machine_rejected",
    "pending",
    "pending_missing_source_media",
    "pending_missing_proof_image",
    "pending_missing_source_url",
)
_FILED = "https://example.com/source"


def _stats_row(
    db,
    author: User,
    *,
    machine: bool = True,
    sources: tuple[tuple[str | None, str, bool], ...] = (),
    proof: tuple[str, ...] = (),
    **kw,
) -> None:
    """One event for the stats: ``machine`` gives it a detection row, ``sources`` its
    ``(url, level, has file)`` sources and ``proof`` the kinds of its proof media; ``kw`` are
    :func:`make_event` overrides."""
    stem = uuid.uuid4().hex
    event = make_event(
        db,
        author=author,
        detected_from_url=f"https://x.com/a/{stem}" if machine else None,
        sources=[
            source(url, role=role, media=_media(f"x/{stem}-{i}.jpg") if filed else None)
            for i, (url, role, filed) in enumerate(sources)
        ],
        **kw,
    )
    event.media = [_media(f"x/{stem}-p{i}", kind=kind) for i, kind in enumerate(proof)]
    db.commit()


@pytest.mark.parametrize(
    ("rows", "delta"),
    [
        pytest.param(
            [
                {"status": STATUS_CLOSED, "version_no": 0},
                {"status": STATUS_GEOLOCATED},
                {"status": STATUS_DRAFT},
            ],
            {
                "machine_total": 3,
                "machine_rejected": 1,
                "pending": 1,
                "pending_missing_source_media": 1,
                "pending_missing_proof_image": 1,
                "pending_missing_source_url": 1,
            },
            id="a-closed-detection-is-a-reject-a-geolocated-or-pending-one-is-not",
        ),
        pytest.param(
            [
                {
                    "status": STATUS_CLOSED,
                    "version_no": 1,
                    "machine": False,
                }
            ],
            {},
            id="a-human-submit-moves-nothing-even-closed",
        ),
        pytest.param(
            [
                {"status": STATUS_DRAFT},
                {
                    "status": STATUS_DRAFT,
                    "sources": ((_FILED, "direct", True),),
                    "proof": ("image",),
                },
            ],
            {
                "machine_total": 2,
                "pending": 2,
                "pending_missing_source_media": 1,
                "pending_missing_proof_image": 1,
                "pending_missing_source_url": 1,
            },
            id="pending-flags-each-missing-piece-a-complete-one-lifts-only-pending",
        ),
        pytest.param(
            [
                {
                    "status": STATUS_DRAFT,
                    "sources": (("https://example.com/c", "context", True),),
                    "proof": ("image",),
                },
                {
                    "status": STATUS_DRAFT,
                    "sources": (
                        (None, "indirect", True),
                        ("https://example.com/i", "context", False),
                    ),
                    "proof": ("image",),
                },
            ],
            {"machine_total": 2, "pending": 2, "pending_missing_source_media": 1},
            id="source-media-counts-direct-and-indirect-sources-only",
        ),
        pytest.param(
            [{"status": STATUS_DRAFT, "deleted": True}],
            {"machine_total": 1, "machine_rejected": 1},
            id="a-soft-deleted-detection-is-a-reject-and-leaves-the-pending-queue",
        ),
        pytest.param(
            [{"status": STATUS_GEOLOCATED, "deleted": True}],
            {"machine_total": 1},
            id="a-soft-deleted-geolocated-row-is-not-a-reject",
        ),
        pytest.param(
            [
                {
                    "status": STATUS_DRAFT,
                    "sources": ((_FILED, "direct", True),),
                    "proof": ("video",),
                }
            ],
            {"machine_total": 1, "pending": 1, "pending_missing_proof_image": 1},
            id="a-proof-video-is-no-proof-image",
        ),
    ],
)
def test_detection_stats_move_by(admin_user, regular_user, db, rows, delta):
    """The reject rate is over machine detections (a detection row and no request stamp); the
    pending counts are over the live ``draft`` queue."""
    before = _detection_stats(admin_user)
    for row in rows:
        _stats_row(db, regular_user, **row)
    after = _detection_stats(admin_user)

    assert {key: after[key] - before[key] for key in _STATS} == {
        key: delta.get(key, 0) for key in _STATS
    }
    if after["machine_total"]:
        assert abs(after["reject_rate"] - after["machine_rejected"] / after["machine_total"]) < 1e-9


def test_admin_overview_aggregates_activity_origins_and_pipelines(admin_user, regular_user, db):
    from app.models.assist_run import AssistRun
    from app.models.content_report import ContentReport

    now = datetime.now(UTC)
    ev = make_event(db, author=regular_user, status=STATUS_GEOLOCATED, title="Overview geo")
    db.add(
        AssistRun(
            user_id=regular_user.id,
            mode="geolocate",
            status="succeeded",
            outcome="place",
            source_kind="link",
            cost_usd=1.25,
            duration_s=45.0,
            published_event_id=ev.id,
            created_at=now,
        )
    )
    db.add(
        ContentReport(
            event_id=ev.id,
            reason="other",
            details="Needs review",
            created_at=now,
        )
    )
    db.add(
        ArchiveImportJob(
            owner_id=regular_user.id,
            zip_key="archive-imports/test.zip",
            status="failed",
            created_at=now,
        )
    )
    db.add(
        Source(
            owner_id=regular_user.id,
            title="Drone clip",
            capture_device="drone",
            created_at=now,
        )
    )
    mention = BotMention(
        mention_post_id=987654321,
        author_x_handle="bot_tester",
        status="done",
        outcome="created",
        created_event_count=1,
        created_at=now,
        processed_at=now,
    )
    db.add(mention)
    db.commit()

    try:
        resp = client.get("/api/v1/admin/overview?days=7", headers=login_as(client, admin_user))
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["window_days"] == 7
        assert len(body["daily_activity"]) == 7
        assert body["total_geolocated_events"] >= 1
        assert body["period_geolocated_events"] >= 1
        assert body["period_sources"] >= 1
        assert body["period_bot_mentions"] >= 1
        assert body["period_bot_events_created"] >= 1
        assert body["open_reports"] >= 1
        assert body["pipelines"]["archive_imports_failed_window"] >= 1
        assert any(item["key"] == "manual" for item in body["events_by_origin"])
        assert any(item["key"] == "drone" for item in body["sources_by_capture_device"])
        assert any(item["handle"] == "bot_tester" for item in body["top_bot_analysts"])
        assert sum(b["assist_runs"] for b in body["daily_activity"]) >= 1
        assert sum(b["bot_mentions"] for b in body["daily_activity"]) >= 1
    finally:
        db.delete(mention)
        db.commit()


def test_admin_assist_stats_trends_top_analysts_errors_and_runs_filter(
    admin_user, regular_user, db
):
    from app.models.assist_run import AssistRun

    now = datetime.now(UTC)
    ev_published = make_event(
        db, author=regular_user, status=STATUS_GEOLOCATED, title="Assist published"
    )
    ev_draft = make_event(db, author=regular_user, status=STATUS_DRAFT, title="Assist draft")
    ev_closed = make_event(db, author=regular_user, status=STATUS_CLOSED, title="Assist closed")
    ev_deleted = make_event(
        db, author=regular_user, status=STATUS_GEOLOCATED, title="Assist deleted"
    )
    ev_deleted.deleted_at = now
    db.flush()

    # Current window runs: only ev_published counts as published; drafts/closed/deleted do not.
    db.add_all(
        [
            AssistRun(
                user_id=regular_user.id,
                mode="geolocate",
                status="succeeded",
                outcome="place",
                source_kind="link",
                title="Run A",
                cost_usd=1.0,
                duration_s=40.0,
                published_event_id=ev_published.id,
                created_at=now - timedelta(days=1),
            ),
            AssistRun(
                user_id=regular_user.id,
                mode="geolocate",
                status="succeeded",
                outcome="place",
                source_kind="link",
                title="Run Draft",
                cost_usd=2.0,
                duration_s=60.0,
                published_event_id=ev_draft.id,
                created_at=now - timedelta(hours=2),
            ),
            AssistRun(
                user_id=regular_user.id,
                mode="geolocate",
                status="succeeded",
                outcome="place",
                source_kind="link",
                title="Run Closed",
                cost_usd=0.6,
                duration_s=50.0,
                published_event_id=ev_closed.id,
                created_at=now - timedelta(hours=3),
            ),
            AssistRun(
                user_id=regular_user.id,
                mode="geolocate",
                status="succeeded",
                outcome="place",
                source_kind="link",
                title="Run Deleted",
                cost_usd=0.4,
                duration_s=70.0,
                published_event_id=ev_deleted.id,
                created_at=now - timedelta(hours=4),
            ),
            AssistRun(
                user_id=regular_user.id,
                mode="prove",
                status="failed",
                source_kind="upload",
                title="Run B",
                cost_usd=0.5,
                duration_s=80.0,
                error_message="Run timed out before completing.",
                created_at=now,
            ),
            # Previous 7d window run for trend comparison
            AssistRun(
                user_id=admin_user.id,
                mode="geolocate",
                status="succeeded",
                outcome="place",
                source_kind="link",
                title="Prev run",
                cost_usd=2.0,
                duration_s=100.0,
                created_at=now - timedelta(days=9),
            ),
        ]
    )
    db.commit()

    headers = login_as(client, admin_user)
    stats_resp = client.get("/api/v1/admin/assist-stats?days=7", headers=headers)
    assert stats_resp.status_code == 200, stats_resp.text
    stats = stats_resp.json()
    assert stats["window_days"] == 7
    assert len(stats["daily_series"]) == 7
    assert stats["period_total_runs"] == 5
    assert stats["period_place_runs"] == 4
    assert stats["period_failed_runs"] == 1
    assert stats["period_published_runs"] == 1
    assert stats["period_avg_cost_usd"] == 0.9
    assert stats["period_cost_per_place_usd"] == 1.125
    assert stats["period_place_avg_cost_usd"] == 1.0
    assert stats["period_median_duration_s"] == 60.0
    assert stats["prev_period_total_runs"] == 1
    assert stats["prev_period_avg_cost_usd"] == 2.0
    assert stats["prev_period_cost_per_place_usd"] == 2.0
    assert stats["prev_period_median_duration_s"] == 100.0
    assert stats["top_analysts"][0]["username"] == regular_user.username
    assert stats["top_analysts"][0]["run_count"] == 5
    assert stats["top_analysts"][0]["place_runs"] == 4
    assert stats["top_analysts"][0]["published_runs"] == 1
    assert stats["top_errors"][0]["message"] == "Run timed out before completing."
    assert stats["top_errors"][0]["count"] == 1

    # 24h rolling window (days=1) returns 24 hourly buckets on both assist and overview endpoints.
    hourly_assist = client.get("/api/v1/admin/assist-stats?days=1", headers=headers)
    assert hourly_assist.status_code == 200, hourly_assist.text
    hourly_body = hourly_assist.json()
    assert hourly_body["window_days"] == 1
    assert len(hourly_body["daily_series"]) == 24
    assert hourly_body["daily_series"][0]["date"].endswith(":00:00Z")
    assert hourly_body["period_total_runs"] == 4
    assert hourly_body["period_place_runs"] == 3
    assert hourly_body["period_published_runs"] == 0

    hourly_overview = client.get("/api/v1/admin/overview?days=1", headers=headers)
    assert hourly_overview.status_code == 200, hourly_overview.text
    assert len(hourly_overview.json()["daily_activity"]) == 24
    assert hourly_overview.json()["daily_activity"][0]["date"].endswith(":00:00Z")

    # Runs endpoint exposes linked event status and hides soft-deleted events.
    all_runs = client.get("/api/v1/admin/assist-runs", headers=headers)
    assert all_runs.status_code == 200
    by_title = {row["title"]: row for row in all_runs.json()}
    assert by_title["Run A"]["published_event_status"] == "geolocated"
    assert by_title["Run Draft"]["published_event_status"] == "draft"
    assert by_title["Run Closed"]["published_event_status"] == "closed"
    assert by_title["Run Deleted"]["published_event_status"] is None
    assert by_title["Run Deleted"]["published_event_id"] is None

    # Filtered runs endpoint + cursor paging
    failed_resp = client.get("/api/v1/admin/assist-runs?status=failed&mode=prove", headers=headers)
    assert failed_resp.status_code == 200
    failed_rows = failed_resp.json()
    assert len(failed_rows) == 1
    assert failed_rows[0]["title"] == "Run B"
    assert failed_rows[0]["error_message"] == "Run timed out before completing."

    paged_resp = client.get("/api/v1/admin/assist-runs?limit=1", headers=headers)
    assert paged_resp.status_code == 200
    assert len(paged_resp.json()) == 1
    assert 'rel="next"' in paged_resp.headers.get("link", "")


def test_admin_audit_log_and_reports_open_only(admin_user, regular_user, db):
    from app.models.content_report import ContentReport

    headers = login_as(client, admin_user)
    db.add(AuditLog(actor_id=admin_user.id, action=ACTION_LOGIN))
    db.commit()
    # Create an admin audit entry via invite code mint
    mint = client.post("/api/v1/admin/invite-codes", json={}, headers=headers)
    assert mint.status_code == 201

    admin_only = client.get("/api/v1/admin/audit-log?scope=admin", headers=headers)
    assert admin_only.status_code == 200
    actions = [row["action"] for row in admin_only.json()]
    assert "invite_created" in actions
    assert ACTION_LOGIN not in actions

    all_events = client.get("/api/v1/admin/audit-log?scope=all", headers=headers)
    assert all_events.status_code == 200
    assert ACTION_LOGIN in [row["action"] for row in all_events.json()]

    ev = make_event(db, author=regular_user, status=STATUS_GEOLOCATED, title="Report filter event")
    db.add_all(
        [
            ContentReport(event_id=ev.id, reason="other", details="Open one"),
            ContentReport(
                event_id=ev.id,
                reason="other",
                details="Resolved one",
                resolution="dismissed",
                resolved_at=datetime.now(UTC),
                resolved_by_id=admin_user.id,
            ),
        ]
    )
    db.commit()

    open_resp = client.get("/api/v1/admin/reports?open_only=true", headers=headers)
    assert open_resp.status_code == 200
    open_items = open_resp.json()["items"]
    assert all(item["resolved_at"] is None for item in open_items)
    assert any(item["details"] == "Open one" for item in open_items)


def test_reset_user_assist_quota_clears_daily_usage_and_keeps_runs(
    admin_user, regular_user, db, monkeypatch
):
    from app.errors import AssistQuotaExceededError
    from app.models.assist_run import AssistRun
    from app.services import assist as assist_service

    monkeypatch.setattr(settings, "geolocation_assist_url", "http://ubi.local")
    monkeypatch.setattr(settings, "geolocation_assist_secret", "secret")
    monkeypatch.setattr(settings, "geolocation_assist_allowed_usernames", "")
    monkeypatch.setattr(settings, "geolocation_assist_daily_geolocate_limit", 2)
    monkeypatch.setattr(settings, "geolocation_assist_daily_prove_limit", 10)
    monkeypatch.setattr(settings, "geolocation_assist_global_daily_cap", 0)
    monkeypatch.setattr(settings, "geolocation_assist_monthly_budget_usd", 0.0)

    now = datetime.now(UTC)
    db.add_all(
        [
            AssistRun(
                user_id=regular_user.id,
                mode="geolocate",
                status="succeeded",
                outcome="place",
                source_kind="link",
                created_at=now - timedelta(minutes=10),
            ),
            AssistRun(
                user_id=regular_user.id,
                mode="geolocate",
                status="cancelled",
                source_kind="link",
                created_at=now - timedelta(minutes=5),
            ),
            # Exempt runs (failed and multiple_locations) do not consume personal daily quota.
            AssistRun(
                user_id=regular_user.id,
                mode="geolocate",
                status="failed",
                source_kind="link",
                created_at=now - timedelta(minutes=4),
            ),
            AssistRun(
                user_id=regular_user.id,
                mode="geolocate",
                status="succeeded",
                outcome="multiple_locations",
                source_kind="link",
                created_at=now - timedelta(minutes=3),
            ),
            AssistRun(
                user_id=regular_user.id,
                mode="prove",
                status="succeeded",
                outcome="place",
                source_kind="link",
                created_at=now - timedelta(minutes=2),
            ),
            # Yesterday's run should never count toward today's cleared totals.
            AssistRun(
                user_id=regular_user.id,
                mode="geolocate",
                status="succeeded",
                outcome="place",
                source_kind="link",
                created_at=now - timedelta(days=2),
            ),
        ]
    )
    db.commit()

    # Before reset, the analyst is blocked at 2/2 geolocate.
    with pytest.raises(AssistQuotaExceededError):
        assist_service._enforce_quotas(
            db, user=regular_user, mode="geolocate", now=datetime.now(UTC)
        )

    admin_headers = login_as(client, admin_user)
    search_before = client.get(
        f"/api/v1/admin/users?q={regular_user.username}", headers=admin_headers
    )
    assert search_before.status_code == 200
    assert search_before.json()[0]["assist_quota"] == {
        "geolocate_used": 2,
        "geolocate_limit": 2,
        "prove_used": 1,
        "prove_limit": 10,
    }

    reset_resp = client.post(
        f"/api/v1/admin/users/{regular_user.id}/assist-quota/reset",
        headers=admin_headers,
    )
    assert reset_resp.status_code == 200, reset_resp.text
    body = reset_resp.json()
    assert body["user_id"] == str(regular_user.id)
    assert body["username"] == regular_user.username
    assert body["geolocate_cleared"] == 2
    assert body["prove_cleared"] == 1
    assert body["reset_at"] is not None

    event = audit_row(db, admin_user, "assist_quota_reset")
    assert event.target["user_id"] == str(regular_user.id)
    assert event.target["geolocate_cleared"] == 2
    assert event.target["prove_cleared"] == 1

    # Past runs remain intact in the database.
    assert db.query(AssistRun).filter(AssistRun.user_id == regular_user.id).count() == 6

    # Admin search and /assist/config both reflect 0/limit now.
    search_after = client.get(
        f"/api/v1/admin/users?q={regular_user.username}", headers=admin_headers
    )
    assert search_after.json()[0]["assist_quota"] == {
        "geolocate_used": 0,
        "geolocate_limit": 2,
        "prove_used": 0,
        "prove_limit": 10,
    }

    db.refresh(regular_user)
    assist_service._enforce_quotas(db, user=regular_user, mode="geolocate", now=datetime.now(UTC))
    client.cookies.clear()
    config_after = client.get("/api/v1/assist/config", headers=login_as(client, regular_user))
    assert config_after.status_code == 200
    assert config_after.json()["quota"]["geolocate_used"] == 0
    assert config_after.json()["quota"]["prove_used"] == 0

    # A new run created after the reset counts against the fresh allowance.
    db.add(
        AssistRun(
            user_id=regular_user.id,
            mode="geolocate",
            status="succeeded",
            outcome="place",
            source_kind="link",
            created_at=datetime.now(UTC) + timedelta(seconds=1),
        )
    )
    db.commit()
    config_next = client.get("/api/v1/assist/config", headers=login_as(client, regular_user))
    assert config_next.json()["quota"]["geolocate_used"] == 1

    # Instance-wide global daily cap still counts all runs created today after a per-user reset.
    monkeypatch.setattr(settings, "geolocation_assist_global_daily_cap", 6)
    with pytest.raises(AssistQuotaExceededError):
        assist_service._enforce_quotas(
            db, user=regular_user, mode="geolocate", now=datetime.now(UTC)
        )


def test_reset_user_assist_quota_ignores_prior_day_reset_and_404s_soft_deleted(
    admin_user, regular_user, db
):
    from app.models.assist_run import AssistRun

    now = datetime.now(UTC)
    regular_user.assist_quota_reset_at = now - timedelta(days=2)
    db.add(
        AssistRun(
            user_id=regular_user.id,
            mode="prove",
            status="succeeded",
            outcome="place",
            source_kind="link",
            created_at=now,
        )
    )
    db.commit()

    headers = login_as(client, admin_user)
    # A reset from an earlier UTC day does not hide today's run.
    search_resp = client.get(f"/api/v1/admin/users?q={regular_user.username}", headers=headers)
    assert search_resp.json()[0]["assist_quota"]["prove_used"] == 1

    # Soft-deleting the user causes quota reset to 404.
    assert (
        client.delete(f"/api/v1/admin/users/{regular_user.id}", headers=headers).status_code == 200
    )
    resp = client.post(
        f"/api/v1/admin/users/{regular_user.id}/assist-quota/reset",
        headers=headers,
    )
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "user_not_found"

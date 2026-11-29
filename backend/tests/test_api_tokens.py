"""Personal API tokens: the lifecycle, and every rule a bearer request meets."""

from __future__ import annotations

import hashlib
import logging
import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from app.database import SessionLocal
from app.main import RATE_LIMITED_CODE, app
from app.models.api_token import ApiToken
from app.models.audit_log import AuditLog
from app.models.user import User
from app.ratelimit import authenticated_read_key
from app.services import admin as admin_service
from app.services import api_tokens
from app.services.auth import hash_password
from tests.conftest import login_as

client = TestClient(app)

TOKENS = "/api/v1/auth/tokens"
ME = "/api/v1/auth/me"
PASSWORD = "password123"


@pytest.fixture(autouse=True)
def _clear_cookies():
    client.cookies.clear()
    yield
    client.cookies.clear()


@pytest.fixture
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def make_user(db):
    created: list[uuid.UUID] = []

    def _make(**kw) -> User:
        user = User(
            username=f"tok{uuid.uuid4().hex[:8]}",
            email=f"{uuid.uuid4().hex}@example.com",
            password_hash=hash_password(PASSWORD),
            **kw,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        created.append(user.id)
        return user

    yield _make
    db.expire_all()
    db.query(AuditLog).filter(AuditLog.actor_id.in_(created)).delete(synchronize_session=False)
    db.query(User).filter(User.id.in_(created)).delete(synchronize_session=False)
    db.commit()


@pytest.fixture
def user(make_user):
    return make_user()


def _mint(user: User, name: str = "workstation") -> dict:
    response = client.post(TOKENS, json={"name": name}, headers=login_as(client, user))
    assert response.status_code == 201, response.text
    client.cookies.clear()
    return response.json()


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _code(response) -> str:
    return response.json()["detail"]["code"]


# ── Lifecycle ────────────────────────────────────────────────────────────


def test_create_returns_the_secret_once_and_stores_only_its_hash(user, db):
    created = _mint(user, "  laptop  ")
    token = created["token"]
    assert token.startswith("vdt_") and len(token) == 44
    assert created["name"] == "laptop"
    assert created["prefix"] == token[:12]
    assert created["last_used_at"] is None

    row = db.get(ApiToken, uuid.UUID(created["id"]))
    assert row is not None
    assert row.token_hash == hashlib.sha256(token.encode()).hexdigest()
    assert token not in (row.prefix, row.name, row.token_hash)

    listed = client.get(TOKENS, headers=login_as(client, user)).json()["items"]
    assert [item["id"] for item in listed] == [created["id"]]
    assert "token" not in listed[0]


def test_name_is_required_and_bounded(user):
    headers = login_as(client, user)
    assert client.post(TOKENS, json={"name": "   "}, headers=headers).status_code == 422
    assert client.post(TOKENS, json={"name": "x" * 101}, headers=headers).status_code == 422


def test_an_account_holds_at_most_ten_tokens(user):
    for index in range(api_tokens.MAX_ACTIVE_TOKENS_PER_USER):
        _mint(user, f"t{index}")
    response = client.post(TOKENS, json={"name": "one more"}, headers=login_as(client, user))
    assert response.status_code == 409
    assert _code(response) == "token_limit"


def test_revoke_is_immediate(user):
    created = _mint(user)
    assert client.get(ME, headers=_bearer(created["token"])).status_code == 200

    response = client.delete(f"{TOKENS}/{created['id']}", headers=login_as(client, user))
    assert response.status_code == 204
    client.cookies.clear()

    revoked = client.get(ME, headers=_bearer(created["token"]))
    assert revoked.status_code == 401
    assert _code(revoked) == "invalid_token"


def test_revoking_another_accounts_token_is_a_404(user, make_user):
    created = _mint(make_user())
    response = client.delete(f"{TOKENS}/{created['id']}", headers=login_as(client, user))
    assert response.status_code == 404
    assert _code(response) == "token_not_found"


def test_last_used_moves_at_most_once_a_minute(user, db):
    created = _mint(user)
    token_id = uuid.UUID(created["id"])
    client.get(ME, headers=_bearer(created["token"]))
    db.expire_all()
    first = db.get(ApiToken, token_id).last_used_at
    assert first is not None

    client.get(ME, headers=_bearer(created["token"]))
    db.expire_all()
    assert db.get(ApiToken, token_id).last_used_at == first

    row = db.get(ApiToken, token_id)
    row.last_used_at = first - timedelta(minutes=2)
    db.commit()
    client.get(ME, headers=_bearer(created["token"]))
    db.expire_all()
    assert db.get(ApiToken, token_id).last_used_at > first


# ── What a bearer request may do ─────────────────────────────────────────


def test_a_token_acts_as_its_account_without_csrf(user):
    token = _mint(user)["token"]
    me = client.get(ME, headers=_bearer(token))
    assert me.status_code == 200
    assert me.json()["username"] == user.username

    # A write with no cookie and no CSRF header on an allowlisted route.
    created = client.post(
        "/api/v1/cases",
        json={"title": "API case", "description": "<p>Created from a script.</p>"},
        headers=_bearer(token),
    )
    assert created.status_code == 201, created.text
    assert created.json()["owner"]["username"] == user.username


@pytest.mark.parametrize(
    "value",
    ["vdt_" + "a" * 40, "not-a-token", "vdt_short"],
)
def test_an_unknown_or_malformed_token_is_a_401(value):
    response = client.get(ME, headers=_bearer(value))
    assert response.status_code == 401
    assert _code(response) == "invalid_token"


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/tags",
        "/api/v1/conflicts",
        "/api/v1/events",
        f"/api/v1/events/{uuid.UUID(int=0)}",
        "/api/v1/search?q=test",
    ],
)
def test_a_bad_token_on_a_public_read_is_not_read_as_anonymous(path):
    response = client.get(path, headers=_bearer("vdt_" + "b" * 40))
    assert response.status_code == 401
    assert _code(response) == "invalid_token"


def test_the_token_never_reaches_the_logs(user, caplog):
    token = _mint(user)["token"]
    with caplog.at_level(logging.DEBUG):
        client.get(ME, headers=_bearer(token))
        client.get(ME, headers=_bearer(token[:-1] + "x"))
    assert all(token not in record.getMessage() for record in caplog.records)


@pytest.mark.parametrize(
    ("method", "path"),
    [("post", TOKENS), ("get", TOKENS), ("delete", f"{TOKENS}/{uuid.UUID(int=0)}")],
)
def test_a_token_cannot_manage_tokens(user, method, path):
    token = _mint(user)["token"]
    kwargs = {"json": {"name": "child"}} if method == "post" else {}
    response = getattr(client, method)(path, headers=_bearer(token), **kwargs)
    assert response.status_code == 403
    assert _code(response) == "token_cannot_manage_tokens"


@pytest.mark.parametrize("path", ["/api/v1/admin/detection-stats", "/api/v1/admin/users?q=a"])
def test_a_token_cannot_reach_admin_routes(make_user, path):
    admin = make_user(is_admin=True)
    token = _mint(admin)["token"]
    response = client.get(path, headers=_bearer(token))
    assert response.status_code == 403
    assert _code(response) == "token_not_allowed"


def test_a_cookie_and_a_token_together_are_refused(user):
    token = _mint(user)["token"]
    headers = {**login_as(client, user), **_bearer(token)}
    for response in (
        client.get(ME, headers=headers),
        client.patch("/api/v1/users/me", json={"bio": "x"}, headers=headers),
    ):
        assert response.status_code == 400
        assert _code(response) == "ambiguous_auth"


# ── Tokens die with the credential ───────────────────────────────────────


def test_a_password_change_revokes_every_token(user):
    token = _mint(user)["token"]
    response = client.post(
        "/api/v1/auth/change-password",
        json={"current_password": PASSWORD, "new_password": "brandnewpassword2"},
        headers=login_as(client, user),
    )
    assert response.status_code == 204
    client.cookies.clear()
    assert client.get(ME, headers=_bearer(token)).status_code == 401


def test_a_password_reset_revokes_every_token(user, db):
    from app.config import settings
    from app.services import password_reset_tokens

    token = _mint(user)["token"]
    raw = password_reset_tokens.mint(
        db, user_id=user.id, ttl_minutes=settings.password_reset_token_minutes
    )
    db.commit()
    response = client.post(
        "/api/v1/auth/reset-password", json={"token": raw, "new_password": "freshpassword3"}
    )
    assert response.status_code == 204
    assert client.get(ME, headers=_bearer(token)).status_code == 401


def test_a_soft_deleted_account_loses_its_tokens(user, make_user, db):
    token = _mint(user)["token"]
    admin_service.soft_delete_user(db, actor_id=make_user().id, user_id=user.id)
    assert client.get(ME, headers=_bearer(token)).status_code == 401
    assert db.query(ApiToken).filter(ApiToken.user_id == user.id).count() == 0


def test_a_deactivated_account_cannot_use_its_tokens(user, db):
    token = _mint(user)["token"]
    db.query(User).filter(User.id == user.id).update({User.is_active: False})
    db.commit()
    assert client.get(ME, headers=_bearer(token)).status_code == 401


def test_a_hard_deleted_account_takes_its_tokens(make_user, db):
    doomed = make_user()
    doomed_id = doomed.id
    _mint(doomed)
    db.query(AuditLog).filter(AuditLog.actor_id == doomed_id).delete(synchronize_session=False)
    db.query(User).filter(User.id == doomed_id).delete(synchronize_session=False)
    db.commit()
    assert db.query(ApiToken).filter(ApiToken.user_id == doomed_id).count() == 0


# ── Rate limits ──────────────────────────────────────────────────────────


@pytest.fixture
def live_limiter():
    limiter = app.state.limiter
    limiter.reset()
    limiter.enabled = True
    try:
        yield limiter
    finally:
        limiter.enabled = False
        limiter.reset()


def test_bearer_requests_meet_the_per_ip_limit(live_limiter, user):
    token = _mint(user)["token"]
    headers = {**_bearer(token), "X-Forwarded-For": "203.0.113.90"}
    body = {"title": "Rate limit case", "description": "<p>Probe.</p>"}
    for index in range(30):  # create_case is 30/minute
        response = client.post("/api/v1/cases", json=body, headers=headers)
        assert response.status_code == 201, f"request {index}: {response.text}"
    over = client.post("/api/v1/cases", json=body, headers=headers)
    assert over.status_code == 429
    assert _code(over) == RATE_LIMITED_CODE


def test_every_token_of_an_account_shares_its_read_quota(user):
    first, second = _mint(user, "a")["token"], _mint(user, "b")["token"]

    def key(token: str) -> str:
        headers = [(b"authorization", f"Bearer {token}".encode())]
        return authenticated_read_key(Request({"type": "http", "headers": headers}))

    assert key(first) == key(second) == f"user:{user.id}"
    assert key("vdt_" + "c" * 40) != f"user:{user.id}"


def test_allowlisted_bearer_read_skips_redundant_user_id_of_lookup(live_limiter, monkeypatch, user):
    token = _mint(user)["token"]

    def _fail(_raw: str):
        raise AssertionError("api_tokens.user_id_of should not run when _api_token_user_id is set")

    monkeypatch.setattr(api_tokens, "user_id_of", _fail)

    request = Request({"type": "http", "headers": [(b"authorization", f"Bearer {token}".encode())]})
    request.state._api_token_user_id = user.id
    assert authenticated_read_key(request) == f"user:{user.id}"

    response = client.get("/api/v1/events", headers=_bearer(token))
    assert response.status_code == 200

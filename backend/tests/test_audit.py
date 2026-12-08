"""HSTS header, account-action `audit_log` rows, and the rate-limit key's right-most-XFF extraction."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from starlette.datastructures import Headers

from app import ratelimit
from app.main import app
from app.models.audit_log import (
    ACTION_FAILED_LOGIN,
    ACTION_LOGIN,
    ACTION_LOGOUT,
    ACTION_PASSWORD_RESET_COMPLETED,
    ACTION_PASSWORD_RESET_REQUESTED,
    ACTION_REGISTER_CONFIRMED,
    ACTION_REGISTER_PENDING,
    ACTION_REGISTER_RESENT,
    AuditLog,
)
from app.models.pending_registration import PendingRegistration
from app.models.user import User
from app.services import auth as auth_service


@pytest.fixture
def existing_user(make_user):
    return make_user(password="originalpassword1")


def _null_actor_rows(db, action: str) -> int:
    """``action`` rows with no actor; a test reads the delta its call adds."""
    db.expire_all()
    return db.query(AuditLog).filter(AuditLog.action == action, AuditLog.actor_id.is_(None)).count()


def _events_for(db, *, action: str, since: datetime) -> list[AuditLog]:
    return (
        db.query(AuditLog)
        .filter(AuditLog.action == action, AuditLog.created_at >= since)
        .order_by(AuditLog.created_at)
        .all()
    )


def test_hsts_header_on_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.headers.get("strict-transport-security") == "max-age=15768000"


def test_hsts_header_on_404(client):
    response = client.get("/this-route-does-not-exist")
    assert response.status_code == 404
    # TLS-stripping attacks don't care whether the upstream is healthy.
    assert response.headers.get("strict-transport-security") == "max-age=15768000"


def test_login_success_writes_login_event(client, existing_user, db):
    cutoff = datetime.now(UTC) - timedelta(seconds=5)
    response = client.post(
        "/api/v1/auth/login",
        json={"email": existing_user.email, "password": "originalpassword1"},
    )
    assert response.status_code == 200

    rows = _events_for(db, action=ACTION_LOGIN, since=cutoff)
    matching = [r for r in rows if r.actor_id == existing_user.id]
    assert len(matching) == 1
    row = matching[0]
    assert row.action == ACTION_LOGIN
    assert row.actor_id == existing_user.id


def test_login_wrong_password_writes_failed_login_with_user_id(client, existing_user, db):
    cutoff = datetime.now(UTC) - timedelta(seconds=5)
    response = client.post(
        "/api/v1/auth/login",
        json={"email": existing_user.email, "password": "wrong"},
    )
    assert response.status_code == 401

    rows = _events_for(db, action=ACTION_FAILED_LOGIN, since=cutoff)
    matching = [r for r in rows if r.actor_id == existing_user.id]
    assert len(matching) == 1, "matched user → row carries user_id for forensics"


def test_login_unknown_email_writes_failed_login_with_null_user_id(client, db):
    before = _null_actor_rows(db, ACTION_FAILED_LOGIN)
    response = client.post(
        "/api/v1/auth/login",
        json={"email": f"nobody-{uuid.uuid4().hex}@example.com", "password": "wrong"},
    )
    assert response.status_code == 401

    assert _null_actor_rows(db, ACTION_FAILED_LOGIN) == before + 1


def test_logout_writes_logout_event_with_user_id(client, existing_user, db):
    login = client.post(
        "/api/v1/auth/login",
        json={"email": existing_user.email, "password": "originalpassword1"},
    )
    assert login.status_code == 200

    cutoff = datetime.now(UTC) - timedelta(seconds=5)
    response = client.post(
        "/api/v1/auth/logout",
        headers={"X-CSRF-Token": login.cookies.get("vidit_csrf", "")},
    )
    assert response.status_code == 204

    rows = _events_for(db, action=ACTION_LOGOUT, since=cutoff)
    assert any(r.actor_id == existing_user.id for r in rows)


def test_logout_without_session_writes_row_with_null_user_id(client, db):
    fresh = TestClient(app)
    before = _null_actor_rows(db, ACTION_LOGOUT)
    response = fresh.post("/api/v1/auth/logout")
    assert response.status_code == 204

    assert _null_actor_rows(db, ACTION_LOGOUT) == before + 1


def test_register_pending_writes_event_with_null_user_id(client, fresh_invite, sent_emails, db):
    before = _null_actor_rows(db, ACTION_REGISTER_PENDING)
    email_addr = f"reg-{uuid.uuid4().hex}@example.com"
    response = client.post(
        "/api/v1/auth/register",
        json={
            "email": email_addr,
            "username": f"u{uuid.uuid4().hex[:12]}",
            "password": "newpassword12",
            "invite_code": fresh_invite.code,
        },
    )
    assert response.status_code == 202

    assert _null_actor_rows(db, ACTION_REGISTER_PENDING) == before + 1


def test_confirm_registration_writes_event_with_user_id(
    client, fresh_invite, sent_emails, db, monkeypatch
):
    captured: dict[str, str] = {}

    def _capture(*, to: str, raw_token: str) -> None:
        captured["token"] = raw_token

    monkeypatch.setattr(auth_service, "send_registration_confirmation_best_effort", _capture)

    email_addr = f"reg-{uuid.uuid4().hex}@example.com"
    username = f"u{uuid.uuid4().hex[:12]}"
    register_resp = client.post(
        "/api/v1/auth/register",
        json={
            "email": email_addr,
            "username": username,
            "password": "newpassword12",
            "invite_code": fresh_invite.code,
        },
    )
    assert register_resp.status_code == 202
    assert "token" in captured

    cutoff = datetime.now(UTC) - timedelta(seconds=5)
    confirm_resp = client.post(
        "/api/v1/auth/confirm-registration",
        json={"token": captured["token"]},
    )
    assert confirm_resp.status_code == 200
    body = confirm_resp.json()
    created_user_id = uuid.UUID(body["id"])

    rows = _events_for(db, action=ACTION_REGISTER_CONFIRMED, since=cutoff)
    assert any(r.actor_id == created_user_id for r in rows)

    db.query(User).filter(User.id == created_user_id).delete()
    db.commit()


def test_forgot_password_writes_event_on_known_email(client, existing_user, sent_emails, db):
    cutoff = datetime.now(UTC) - timedelta(seconds=5)
    response = client.post(
        "/api/v1/auth/forgot-password",
        json={"email": existing_user.email},
    )
    assert response.status_code == 204

    rows = _events_for(db, action=ACTION_PASSWORD_RESET_REQUESTED, since=cutoff)
    assert any(r.actor_id == existing_user.id for r in rows)


def test_forgot_password_writes_event_on_unknown_email(client, sent_emails, db):
    before = _null_actor_rows(db, ACTION_PASSWORD_RESET_REQUESTED)
    response = client.post(
        "/api/v1/auth/forgot-password",
        json={"email": f"ghost-{uuid.uuid4().hex}@example.com"},
    )
    assert response.status_code == 204

    assert _null_actor_rows(db, ACTION_PASSWORD_RESET_REQUESTED) == before + 1


def test_resend_confirmation_writes_event_on_matched_pending(client, fresh_invite, sent_emails, db):
    """A resend against a live pending row writes ``register_resent`` with NULL user_id."""
    email_addr = f"reg-{uuid.uuid4().hex}@example.com"
    register_resp = client.post(
        "/api/v1/auth/register",
        json={
            "email": email_addr,
            "username": f"u{uuid.uuid4().hex[:12]}",
            "password": "newpassword12",
            "invite_code": fresh_invite.code,
        },
    )
    assert register_resp.status_code == 202

    before = _null_actor_rows(db, ACTION_REGISTER_RESENT)
    response = client.post(
        "/api/v1/auth/resend-confirmation",
        json={"email": email_addr},
    )
    assert response.status_code == 204

    assert _null_actor_rows(db, ACTION_REGISTER_RESENT) == before + 1

    db.query(PendingRegistration).filter(PendingRegistration.email == email_addr).delete()
    db.commit()


def test_resend_confirmation_writes_event_on_unknown_email(client, sent_emails, db):
    """The no-op branch still writes an audit row, so scripted resends leave a trace."""
    before = _null_actor_rows(db, ACTION_REGISTER_RESENT)
    response = client.post(
        "/api/v1/auth/resend-confirmation",
        json={"email": f"ghost-{uuid.uuid4().hex}@example.com"},
    )
    assert response.status_code == 204

    assert _null_actor_rows(db, ACTION_REGISTER_RESENT) == before + 1


def test_audit_failure_does_not_break_login_python_layer(client, existing_user, monkeypatch):
    """Failure before the row hits the DB (model ``__init__`` raises) is swallowed."""

    class _ExplodingAuditLog:
        def __init__(self, *args, **kwargs):
            raise RuntimeError("simulated python-side failure")

    monkeypatch.setattr("app.services.audit.AuditLog", _ExplodingAuditLog)
    response = client.post(
        "/api/v1/auth/login",
        json={"email": existing_user.email, "password": "originalpassword1"},
    )
    assert response.status_code == 200


def test_audit_failure_does_not_break_login_db_layer(client, existing_user, monkeypatch):
    """A flush-time FK violation rolls back only the audit savepoint; login still returns 200.

    Without ``db.begin_nested()`` the failed flush would poison the connection
    and the caller's next commit would raise ``PendingRollbackError``.
    """
    from app.models.audit_log import AuditLog as RealAuditLog

    bogus_user_id = uuid.uuid4()

    def _bogus_factory(**kwargs):
        kwargs["actor_id"] = bogus_user_id  # not in users table → FK fails on flush
        return RealAuditLog(**kwargs)

    monkeypatch.setattr("app.services.audit.AuditLog", _bogus_factory)
    response = client.post(
        "/api/v1/auth/login",
        json={"email": existing_user.email, "password": "originalpassword1"},
    )
    assert response.status_code == 200


# Mirrors the right-most-XFF rule in `rate_limit_key`; the bucket key must stay unspoofable.


class _FakeRequest:
    def __init__(self, *, headers: dict[str, str], client_host: str | None = None):
        self.headers = Headers(headers)
        self.client = type("c", (), {"host": client_host})() if client_host else None


def test_rate_limit_key_takes_rightmost_xff_not_client_host():
    """slowapi keys must not come from ``request.client.host``.

    uvicorn sets it to the left-most X-Forwarded-For entry, which the client
    controls (the reverse proxy appends). Keying on it would let an attacker mint fresh
    buckets or pin a victim's bucket. ``rate_limit_key`` uses the right-most entry.
    """
    # Attacker prepends 1.2.3.4, the proxy appends the real client IP.
    spoofed = _FakeRequest(
        headers={"x-forwarded-for": "1.2.3.4, 203.0.113.7"},
        client_host="1.2.3.4",
    )
    clean = _FakeRequest(
        headers={"x-forwarded-for": "203.0.113.7"},
        client_host="203.0.113.7",
    )
    # Same bucket: the spoof can neither mint a fresh one nor pin a third party's.
    assert ratelimit.rate_limit_key(spoofed) == ratelimit.rate_limit_key(clean) == "203.0.113.7"


_NO_CLIENT = "rate-limit:no-client"


@pytest.mark.parametrize(
    ("xff", "client_host", "hops", "key"),
    [
        pytest.param("evil-prefix, 203.0.113.7", "10.0.0.1", 1, "203.0.113.7", id="garbage-prefix"),
        pytest.param(None, "198.51.100.5", 1, "198.51.100.5", id="peer-without-xff"),
        pytest.param(None, None, 1, _NO_CLIENT, id="no-source"),
        pytest.param("not-an-ip", None, 1, _NO_CLIENT, id="not-an-ip"),
        pytest.param("127.0.0.1; DROP TABLE audit_log", None, 1, _NO_CLIENT, id="sql"),
        pytest.param("999.999.999.999", None, 1, _NO_CLIENT, id="octets-out-of-range"),
        pytest.param("<script>", None, 1, _NO_CLIENT, id="markup"),
        pytest.param("", None, 1, _NO_CLIENT, id="empty"),
        pytest.param("not-an-ip", "198.51.100.5", 1, "198.51.100.5", id="garbage-xff-keys-on-peer"),
        pytest.param("10.0.0.1, 104.16.0.1", "172.16.0.1", 2, "10.0.0.1", id="two-trusted-hops"),
        pytest.param(
            "1.2.3.4, 198.51.100.9, 104.16.0.1",
            "172.16.0.1",
            2,
            "198.51.100.9",
            id="spoofed-prefix-behind-two-hops",
        ),
        pytest.param("10.0.0.1, 203.0.113.7", "172.16.0.1", 3, "10.0.0.1", id="hops-past-chain"),
        pytest.param(
            "1.2.3.4, 203.0.113.7",
            "198.51.100.5",
            0,
            "198.51.100.5",
            id="zero-hops-ignores-xff",
        ),
        pytest.param("203.0.113.7", None, 0, _NO_CLIENT, id="zero-hops-no-peer"),
    ],
)
def test_rate_limit_key(monkeypatch, xff, client_host, hops, key):
    """The key is a valid IP ``hops`` from the right of X-Forwarded-For (clamped to the chain),
    else the peer (directly when ``hops == 0``), else a stable sentinel; a malformed value never
    becomes a key."""
    from app.config import settings as _settings

    monkeypatch.setattr(_settings, "trusted_proxy_hops", hops)
    monkeypatch.setattr(_settings, "client_ip_header", "")
    headers = {"x-forwarded-for": xff} if xff is not None else {}
    assert ratelimit.rate_limit_key(_FakeRequest(headers=headers, client_host=client_host)) == key


def test_rate_limit_key_prefers_client_ip_header_over_rotating_xff(monkeypatch):
    """A proxy that overwrites XFF with a rotating upstream hop still yields one key per client."""
    from app.config import settings as _settings

    monkeypatch.setattr(_settings, "client_ip_header", "X-Real-IP")
    keys = {
        ratelimit.rate_limit_key(
            _FakeRequest(headers={"x-forwarded-for": hop, "x-real-ip": "2001:db8::7"})
        )
        for hop in ("192.0.2.1", "192.0.2.2", "192.0.2.3")
    }
    assert keys == {"2001:db8::7"}


def test_rate_limit_key_ignores_client_ip_header_when_unset(monkeypatch):
    """With CLIENT_IP_HEADER empty, a client-sent header never picks the bucket."""
    from app.config import settings as _settings

    monkeypatch.setattr(_settings, "client_ip_header", "")
    req = _FakeRequest(headers={"x-forwarded-for": "203.0.113.7", "x-real-ip": "1.2.3.4"})
    assert ratelimit.rate_limit_key(req) == "203.0.113.7"


def test_rate_limit_key_falls_back_when_client_ip_header_is_missing_or_garbage(monkeypatch):
    from app.config import settings as _settings

    monkeypatch.setattr(_settings, "client_ip_header", "X-Real-IP")
    missing = _FakeRequest(headers={"x-forwarded-for": "203.0.113.7"})
    garbage = _FakeRequest(headers={"x-forwarded-for": "203.0.113.7", "x-real-ip": "not-an-ip"})
    assert ratelimit.rate_limit_key(missing) == ratelimit.rate_limit_key(garbage) == "203.0.113.7"

    monkeypatch.setattr(_settings, "trusted_proxy_hops", 0)
    direct = _FakeRequest(
        headers={"x-forwarded-for": "1.2.3.4", "x-real-ip": "not-an-ip"},
        client_host="198.51.100.8",
    )
    assert ratelimit.rate_limit_key(direct) == "198.51.100.8"


def test_hsts_header_on_csrf_rejection(client, existing_user):
    """A CSRFMiddleware short-circuit response still carries HSTS (HSTS is the outermost middleware)."""
    # Mutation-guarded by CSRF: a POST with no token short-circuits.
    response = client.post("/api/v1/events", json={})
    assert response.status_code in (401, 403), "CSRF or auth should reject"
    assert response.headers.get("strict-transport-security") == "max-age=15768000"


def test_password_reset_completed_writes_event(client, existing_user, db, monkeypatch):
    """Reset-password end to end writes the audit row."""
    from app.services import password_reset_tokens

    raw_token = password_reset_tokens.mint(db, user_id=existing_user.id, ttl_minutes=60)
    db.commit()

    cutoff = datetime.now(UTC) - timedelta(seconds=5)
    response = client.post(
        "/api/v1/auth/reset-password",
        json={"token": raw_token, "new_password": "freshpassword99"},
    )
    assert response.status_code == 204

    rows = _events_for(db, action=ACTION_PASSWORD_RESET_COMPLETED, since=cutoff)
    assert any(r.actor_id == existing_user.id for r in rows)

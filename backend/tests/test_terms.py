"""Terms of Service: the document, its acceptance, and what an account without it can do."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.config import Settings
from app.dependencies import TERMS_EXEMPT_ROUTES
from app.main import app
from app.models.audit_log import ACTION_TERMS_ACCEPTED
from app.models.pending_registration import PendingRegistration
from app.models.user import User
from app.services.security import hash_token
from tests._fixtures import audit_row, bearer, error_code, mint_api_token
from tests.conftest import DEFAULT_PASSWORD, login_as

TERMS = "/api/v1/terms"
ACCEPT = f"{TERMS}/acceptance"
TAG = "/api/v1/tags"


def _new_tag() -> dict[str, str]:
    return {"name": f"terms-{uuid.uuid4().hex[:8]}"}


def _registration(invite_code: str, **extra) -> dict[str, str]:
    handle = uuid.uuid4().hex[:10]
    return {
        "username": f"u{handle}",
        "email": f"{handle}@example.com",
        "password": "validpass123",
        "invite_code": invite_code,
        **extra,
    }


def test_an_instance_without_terms_asks_nobody(client, regular_user):
    assert client.get(TERMS).json() is None
    headers = login_as(client, regular_user)
    assert client.get("/api/v1/auth/me").json()["needs_terms_acceptance"] is False
    assert client.post(TAG, json=_new_tag(), headers=headers).status_code == 201


def test_terms_are_public_and_rendered(client, terms_file):
    body = client.get(TERMS).json()
    assert body["version"] == "1.0"
    assert "<h2>Rules</h2>" in body["html"]
    assert "<p>Be kind.</p>" in body["html"]


@pytest.mark.parametrize("content", ["No front matter", '---\nversion: ""\n---\nText', None])
def test_a_broken_terms_file_stops_startup(tmp_path, content):
    path = tmp_path / "terms.md"
    if content is not None:
        path.write_text(content)
    with pytest.raises(ValueError, match="TERMS_FILE"):
        Settings(terms_file=str(path))


def test_an_account_reads_but_does_not_write_until_it_accepts(client, db, regular_user, terms_file):
    headers = login_as(client, regular_user)
    assert client.get("/api/v1/auth/me").json()["needs_terms_acceptance"] is True

    refused = client.post(TAG, json=_new_tag(), headers=headers)
    assert (refused.status_code, error_code(refused)) == (403, "terms_not_accepted")

    accepted = client.post(ACCEPT, json={"version": "1.0"}, headers=headers)
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["needs_terms_acceptance"] is False
    assert client.post(TAG, json=_new_tag(), headers=headers).status_code == 201

    db.refresh(regular_user)
    assert regular_user.terms_version == "1.0"
    assert datetime.now(UTC) - regular_user.terms_accepted_at < timedelta(minutes=1)
    assert audit_row(db, regular_user, ACTION_TERMS_ACCEPTED).target == {"version": "1.0"}


def test_accepting_twice_keeps_the_first_date(client, db, regular_user, terms_file):
    headers = login_as(client, regular_user)
    client.post(ACCEPT, json={"version": "1.0"}, headers=headers)
    db.refresh(regular_user)
    first = regular_user.terms_accepted_at

    assert client.post(ACCEPT, json={"version": "1.0"}, headers=headers).status_code == 200

    db.refresh(regular_user)
    assert regular_user.terms_accepted_at == first
    assert audit_row(db, regular_user, ACTION_TERMS_ACCEPTED) is not None


def test_a_new_version_asks_again(client, regular_user, terms_file):
    headers = login_as(client, regular_user)
    client.post(ACCEPT, json={"version": "1.0"}, headers=headers)

    terms_file("2.0")

    assert error_code(client.post(TAG, json=_new_tag(), headers=headers)) == "terms_not_accepted"
    stale = client.post(ACCEPT, json={"version": "1.0"}, headers=headers)
    assert (stale.status_code, error_code(stale)) == (409, "terms_outdated")


def test_an_account_without_acceptance_can_still_secure_itself(client, regular_user, terms_file):
    headers = login_as(client, regular_user)
    body = {"current_password": DEFAULT_PASSWORD, "new_password": "anotherpass123"}
    response = client.post("/api/v1/auth/change-password", json=body, headers=headers)
    assert response.status_code == 204, response.text


def test_exempt_routes_exist():
    mounted = {(m, r.path) for r in app.routes for m in getattr(r, "methods", None) or ()}
    assert mounted >= TERMS_EXEMPT_ROUTES


def test_an_api_token_only_identifies_its_owner_until_they_accept(
    client, regular_user, monkeypatch, terms_file
):
    monkeypatch.setattr("app.config.settings.terms_file", "")
    token = bearer(mint_api_token(regular_user)["token"])
    terms_file("1.0")

    assert client.get("/api/v1/auth/me", headers=token).json()["needs_terms_acceptance"] is True
    refused = client.get("/api/v1/events", headers=token)
    assert (refused.status_code, error_code(refused)) == (403, "terms_not_accepted")


@pytest.mark.parametrize("extra", [{}, {"terms_version": "0.9"}])
def test_registration_needs_the_version_in_force(client, fresh_invite, terms_file, extra):
    response = client.post("/api/v1/auth/register", json=_registration(fresh_invite.code, **extra))
    assert (response.status_code, error_code(response)) == (409, "terms_outdated")


def test_registration_carries_the_acceptance_to_the_account(
    client, db, fresh_invite, sent_emails, terms_file, user_ids
):
    payload = _registration(fresh_invite.code, terms_version="1.0")
    assert client.post("/api/v1/auth/register", json=payload).status_code == 202
    raw_token = sent_emails[0].text.split("token=")[1].split()[0]
    pending = db.query(PendingRegistration).filter_by(token_hash=hash_token(raw_token)).one()
    accepted_at = pending.terms_accepted_at

    confirmed = client.post("/api/v1/auth/confirm-registration", json={"token": raw_token})

    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["needs_terms_acceptance"] is False
    user = db.query(User).filter(User.email == payload["email"]).one()
    user_ids.append(user.id)
    assert (user.terms_version, user.terms_accepted_at) == ("1.0", accepted_at)
    assert audit_row(db, user, ACTION_TERMS_ACCEPTED).target == {"version": "1.0"}

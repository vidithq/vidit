"""API token allowlist surface audits and HTTP integration tests.

The static route-table audits and non-DB HTTP policy checks run under
``pytest --noconftest``. The integration tests exercise every allowlisted route
and representative denied routes against a real database session.
"""

from __future__ import annotations

import re
import uuid
from pathlib import Path

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.dependencies import API_TOKEN_ALLOWED_ROUTES, API_TOKEN_MANAGEMENT_ROUTES
from app.main import READ_QUOTA_EXCEEDED_CODE, app
from app.models.api_token import ApiToken
from app.models.case import Case
from app.models.event import Event
from app.models.user import User
from app.services import admin as admin_service
from app.services.auth import create_access_token
from app.services.auth_cookies import SESSION_COOKIE
from tests._fixtures import error_code

_API_DOC = Path(__file__).resolve().parents[2] / "docs" / "api.md"
_SURFACE_CLIENT = TestClient(app)

_EXPECTED_ALLOWED_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("GET", "/api/v1/auth/me"),
        ("GET", "/api/v1/events"),
        ("GET", "/api/v1/events/points"),
        ("GET", "/api/v1/events/{event_id}"),
        ("GET", "/api/v1/events/{event_id}/versions"),
        ("GET", "/api/v1/events/{event_id}/versions/{version_no}"),
        ("POST", "/api/v1/events"),
        ("POST", "/api/v1/events/requests"),
        ("PUT", "/api/v1/events/{event_id}/request"),
        ("POST", "/api/v1/events/{event_id}/versions"),
        ("POST", "/api/v1/uploads"),
        ("GET", "/api/v1/cases/{case_id}"),
        ("GET", "/api/v1/cases/{case_id}/events"),
        ("GET", "/api/v1/users/{username}/cases"),
        ("POST", "/api/v1/cases"),
        ("PATCH", "/api/v1/cases/{case_id}"),
        ("POST", "/api/v1/cases/{case_id}/events"),
        ("PUT", "/api/v1/cases/{case_id}/events/{event_id}"),
        ("POST", "/api/v1/cases/{case_id}/sources"),
        ("GET", "/api/v1/sources"),
        ("GET", "/api/v1/sources/{source_id}"),
        ("GET", "/api/v1/users/{username}/sources"),
        ("POST", "/api/v1/sources"),
        ("PATCH", "/api/v1/sources/{source_id}"),
        ("POST", "/api/v1/sources/probe"),
        ("GET", "/api/v1/events/osa"),
        ("GET", "/api/v1/events/{event_id}/osa"),
        ("GET", "/api/v1/cases/{case_id}/osa"),
        ("GET", "/api/v1/sources/{source_id}/osa"),
        ("POST", "/api/v1/osa/import"),
        ("GET", "/api/v1/conflicts"),
        ("GET", "/api/v1/conflicts/suggested"),
        ("GET", "/api/v1/tags"),
        ("GET", "/api/v1/tags/suggested"),
        ("GET", "/api/v1/search"),
        ("GET", "/api/v1/search/sections"),
        ("GET", "/api/v1/search/dates"),
        ("GET", "/api/v1/search/authors"),
    }
)


def _all_app_routes() -> set[tuple[str, str]]:
    return {
        (method, route.path)
        for route in app.routes
        if isinstance(route, APIRoute)
        for method in route.methods
    }


def _fill_path(template: str) -> str:
    def _replace(match: re.Match[str]) -> str:
        param = match.group(0)
        if "version_no" in param:
            return "1"
        if param in ("{username}", "{slug}"):
            return "alice"
        return str(uuid.UUID(int=1))

    return re.sub(r"\{[^}]+\}", _replace, template)


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# ── Static route-table audits (runnable with pytest --noconftest) ────────────


def test_allowlist_has_no_dead_or_stale_routes():
    mounted = _all_app_routes()
    assert mounted >= API_TOKEN_ALLOWED_ROUTES
    assert mounted >= API_TOKEN_MANAGEMENT_ROUTES


def test_allowlist_and_management_routes_are_disjoint():
    assert API_TOKEN_ALLOWED_ROUTES.isdisjoint(API_TOKEN_MANAGEMENT_ROUTES)


def test_allowlist_contains_zero_delete_routes():
    delete_routes = [route for route in API_TOKEN_ALLOWED_ROUTES if route[0] == "DELETE"]
    assert delete_routes == []


def test_allowlist_excludes_sensitive_prefixes_and_destructive_actions():
    forbidden_prefixes = (
        "/api/v1/admin",
        "/api/v1/auth/tokens",
        "/api/v1/reports",
        "/api/v1/notifications",
        "/api/v1/organizations",
        "/api/v1/sites",
        "/api/v1/webhooks",
        "/api/v1/feed",
        "/dev/",
    )
    for _method, path in API_TOKEN_ALLOWED_ROUTES:
        assert not path.startswith(forbidden_prefixes), path

    auth_routes = {
        route for route in API_TOKEN_ALLOWED_ROUTES if route[1].startswith("/api/v1/auth")
    }
    assert auth_routes == {("GET", "/api/v1/auth/me")}

    user_routes = {
        route for route in API_TOKEN_ALLOWED_ROUTES if route[1].startswith("/api/v1/users")
    }
    assert user_routes == {
        ("GET", "/api/v1/users/{username}/cases"),
        ("GET", "/api/v1/users/{username}/sources"),
    }

    source_routes = {
        route for route in API_TOKEN_ALLOWED_ROUTES if route[1].startswith("/api/v1/sources")
    }
    assert source_routes == {
        ("GET", "/api/v1/sources"),
        ("GET", "/api/v1/sources/{source_id}"),
        ("GET", "/api/v1/sources/{source_id}/osa"),
        ("POST", "/api/v1/sources"),
        ("PATCH", "/api/v1/sources/{source_id}"),
        ("POST", "/api/v1/sources/probe"),
    }

    assert ("POST", "/api/v1/events/{event_id}/close") not in API_TOKEN_ALLOWED_ROUTES
    assert ("POST", "/api/v1/tags") not in API_TOKEN_ALLOWED_ROUTES


def test_every_app_route_is_explicitly_classified():
    mounted = _all_app_routes()
    assert API_TOKEN_ALLOWED_ROUTES == _EXPECTED_ALLOWED_ROUTES
    denied = mounted - API_TOKEN_ALLOWED_ROUTES - API_TOKEN_MANAGEMENT_ROUTES
    assert len(API_TOKEN_ALLOWED_ROUTES) + len(API_TOKEN_MANAGEMENT_ROUTES) + len(denied) == len(
        mounted
    )
    assert all(method == "DELETE" for method, _ in denied if method == "DELETE")
    # Every DELETE route mounted anywhere in the app lands outside the allowlist.
    all_deletes = {route for route in mounted if route[0] == "DELETE"}
    assert all_deletes <= (denied | API_TOKEN_MANAGEMENT_ROUTES)


@pytest.mark.skipif(not _API_DOC.is_file(), reason="the docs tree is not checked out")
def test_docs_api_token_allowlist_table_matches_code():
    text = _API_DOC.read_text()
    section = text.split("\n#### Allowed endpoints\n", 1)[1].split("\n---", 1)[0]
    documented: set[tuple[str, str]] = set()
    for line in section.splitlines():
        if not line.startswith("| **"):
            continue
        for token in re.findall(r"`([A-Z]+ /[^`]+)`", line):
            method, path = token.split(" ", 1)
            documented.add((method, f"/api/v1{path}"))
    assert documented == API_TOKEN_ALLOWED_ROUTES


def test_every_non_allowlisted_route_rejects_bearer_with_403():
    headers = _bearer("vdt_" + "a" * 40)
    denied = sorted(_all_app_routes() - API_TOKEN_ALLOWED_ROUTES)
    assert denied
    for method, template in denied:
        expected = (
            "token_cannot_manage_tokens"
            if (method, template) in API_TOKEN_MANAGEMENT_ROUTES
            else "token_not_allowed"
        )
        response = _SURFACE_CLIENT.request(method, _fill_path(template), headers=headers)
        assert response.status_code == 403, f"{method} {template}: {response.status_code}"
        if method != "HEAD":
            assert error_code(response) == expected, f"{method} {template}: {response.text}"


def test_every_allowlisted_route_rejects_malformed_bearer_with_401():
    headers = _bearer("not-a-valid-token")
    for method, template in sorted(API_TOKEN_ALLOWED_ROUTES):
        response = _SURFACE_CLIENT.request(method, _fill_path(template), headers=headers)
        assert response.status_code == 401, f"{method} {template}: {response.status_code}"
        assert error_code(response) == "invalid_token", f"{method} {template}: {response.text}"
        assert response.headers.get("www-authenticate") == "Bearer"


def test_cookie_and_bearer_combo_returns_400_ambiguous_auth():
    headers = {
        **_bearer("vdt_" + "a" * 40),
        "Cookie": f"{SESSION_COOKIE}=dummy-session-jwt",
    }
    for method, path in (
        ("GET", "/api/v1/auth/me"),
        ("POST", "/api/v1/cases"),
        ("DELETE", f"/api/v1/cases/{uuid.UUID(int=1)}"),
        ("GET", "/api/v1/admin/users"),
    ):
        response = _SURFACE_CLIENT.request(method, path, headers=headers)
        assert response.status_code == 400, f"{method} {path}: {response.status_code}"
        assert error_code(response) == "ambiguous_auth"


# ── Full HTTP and DB integration tests ───────────────────────────────────────


def _mint_token(user: User, name: str = "surface-client") -> tuple[uuid.UUID, str]:
    from tests._fixtures import client
    from tests.conftest import login_as

    response = client.post(
        "/api/v1/auth/tokens",
        json={"name": name},
        headers=login_as(client, user),
    )
    assert response.status_code == 201, response.text
    client.cookies.clear()
    body = response.json()
    return uuid.UUID(body["id"]), body["token"]


def _stage_upload_with_bearer(
    headers: dict[str, str], *, purpose: str = "source", filename: str = "img.jpg"
) -> dict:
    from tests._fixtures import TINY_JPEG, client

    response = client.post(
        "/api/v1/uploads",
        headers=headers,
        data={"purpose": purpose},
        files={"file": (filename, TINY_JPEG, "image/jpeg")},
    )
    assert response.status_code == 201, response.text
    [staged] = response.json()
    return staged


def _create_event_with_bearer(
    headers: dict[str, str],
    *,
    title: str,
    lat: float,
    lng: float,
    conflict_id: uuid.UUID,
    tag_id: uuid.UUID,
    source_url: str,
) -> dict:
    from tests._fixtures import client
    from tests.events._helpers import proof_html, source_spec, sources_field

    source_upload = _stage_upload_with_bearer(headers, purpose="source", filename="src.jpg")
    proof_upload = _stage_upload_with_bearer(headers, purpose="proof", filename="proof.jpg")
    response = client.post(
        "/api/v1/events",
        headers=headers,
        json={
            "title": title,
            "lat": lat,
            "lng": lng,
            "occurred_date": "2026-05-01",
            "proof": proof_html(proof_upload["storage_url"]),
            "conflict_ids": [str(conflict_id)],
            "tag_ids": [str(tag_id)],
            "sources": sources_field(source_spec(source_url, upload_id=source_upload["id"])),
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_bearer_end_to_end_identity_events_and_uploads(db, regular_user, conflict, free_tag):
    from tests._fixtures import client
    from tests.events._helpers import WORLD_BBOX, source_spec, sources_field

    token_id, raw_token = _mint_token(regular_user)
    headers = _bearer(raw_token)

    me = client.get("/api/v1/auth/me", headers=headers)
    assert me.status_code == 200, me.text
    assert me.json()["username"] == regular_user.username

    created = _create_event_with_bearer(
        headers,
        title="API bearer event",
        lat=48.5,
        lng=35.1,
        conflict_id=conflict.id,
        tag_id=free_tag.id,
        source_url="https://example.com/api-src",
    )
    event_id = created["id"]

    assert client.get("/api/v1/events", headers=headers).status_code == 200
    assert (
        client.get(f"/api/v1/events/points?bbox={WORLD_BBOX}", headers=headers).status_code == 200
    )

    detail = client.get(f"/api/v1/events/{event_id}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["title"] == "API bearer event"

    src = created["sources"][0]
    edited_resp = client.post(
        f"/api/v1/events/{event_id}/versions",
        headers=headers,
        json={
            "title": "API bearer event updated",
            "lat": 48.51,
            "lng": 35.11,
            "occurred_date": "2026-05-02",
            "proof": created["proof"],
            "conflict_ids": [str(conflict.id)],
            "tag_ids": [str(free_tag.id)],
            "sources": sources_field(
                source_spec(
                    "https://example.com/api-src",
                    id=src["id"],
                    media_id=src["media"]["id"],
                )
            ),
            "version_no": 1,
            "note": "Refined coordinates via API token",
        },
    )
    assert edited_resp.status_code == 200, edited_resp.text
    assert edited_resp.json()["title"] == "API bearer event updated"

    versions = client.get(f"/api/v1/events/{event_id}/versions", headers=headers)
    assert versions.status_code == 200
    assert versions.json()["total"] == 1
    assert client.get(f"/api/v1/events/{event_id}/versions/1", headers=headers).status_code == 200

    req_upload = _stage_upload_with_bearer(headers, purpose="source", filename="req.jpg")
    req_resp = client.post(
        "/api/v1/events/requests",
        headers=headers,
        json={
            "title": "API bearer request",
            "sources": sources_field(
                source_spec("https://example.com/api-req", upload_id=req_upload["id"])
            ),
        },
    )
    assert req_resp.status_code == 201, req_resp.text
    req_body = req_resp.json()
    req_src = req_body["sources"][0]
    req_edit = client.put(
        f"/api/v1/events/{req_body['id']}/request",
        headers=headers,
        json={
            "title": "API bearer request edited",
            "sources": sources_field(
                source_spec(
                    "https://example.com/api-req",
                    id=req_src["id"],
                    media_id=req_src["media"]["id"],
                )
            ),
        },
    )
    assert req_edit.status_code == 200, req_edit.text
    assert req_edit.json()["title"] == "API bearer request edited"

    db.expire_all()
    row = db.get(ApiToken, token_id)
    assert row is not None and row.last_used_at is not None


def test_bearer_end_to_end_cases_osa_and_lookups(db, regular_user, second_user, conflict, free_tag):
    from tests._fixtures import client

    _, raw_token = _mint_token(regular_user)
    headers = _bearer(raw_token)
    _, second_token = _mint_token(second_user, name="importer")
    second_headers = _bearer(second_token)

    created_event = _create_event_with_bearer(
        headers,
        title="Case API event",
        lat=48.6,
        lng=35.2,
        conflict_id=conflict.id,
        tag_id=free_tag.id,
        source_url="https://example.com/case-evt",
    )
    event_id = created_event["id"]

    case_resp = client.post(
        "/api/v1/cases",
        headers=headers,
        json={"title": "API case", "description": "<p>Initial case.</p>"},
    )
    assert case_resp.status_code == 201, case_resp.text
    case_id = case_resp.json()["id"]

    assert client.get(f"/api/v1/cases/{case_id}", headers=headers).status_code == 200

    patched = client.patch(
        f"/api/v1/cases/{case_id}",
        headers=headers,
        json={"title": "API case renamed", "description": "<p>Updated case.</p>"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["title"] == "API case renamed"

    put_evt = client.put(f"/api/v1/cases/{case_id}/events/{event_id}", headers=headers)
    assert put_evt.status_code == 204, put_evt.text

    bulk_evt = client.post(
        f"/api/v1/cases/{case_id}/events",
        headers=headers,
        json={"event_ids": [event_id]},
    )
    assert bulk_evt.status_code == 200, bulk_evt.text

    add_src = client.post(
        f"/api/v1/cases/{case_id}/sources",
        headers=headers,
        json={
            "source": {
                "title": "Collected source",
                "capture_device": "smartphone",
                "links": [{"url": "https://example.com/case-collected"}],
            }
        },
    )
    assert add_src.status_code == 201, add_src.text

    case_events = client.get(f"/api/v1/cases/{case_id}/events", headers=headers)
    assert case_events.status_code == 200
    assert [item["id"] for item in case_events.json()] == [event_id]

    user_cases = client.get(f"/api/v1/users/{regular_user.username}/cases", headers=headers)
    assert user_cases.status_code == 200
    assert any(item["id"] == case_id for item in user_cases.json())

    created_source = client.post(
        "/api/v1/sources",
        headers=headers,
        json={
            "title": "API standalone source",
            "links": [{"url": "https://example.com/api-standalone"}],
        },
    )
    assert created_source.status_code == 201, created_source.text
    standalone_id = created_source.json()["id"]
    assert client.get(f"/api/v1/sources/{standalone_id}", headers=headers).status_code == 200
    assert (
        client.patch(
            f"/api/v1/sources/{standalone_id}",
            headers=headers,
            json={"title": "API standalone source updated"},
        ).status_code
        == 200
    )
    assert client.get("/api/v1/sources?scope=mine", headers=headers).status_code == 200
    assert (
        client.post(
            "/api/v1/sources/probe",
            headers=headers,
            json={"urls": ["https://example.com/api-standalone"]},
        ).status_code
        == 200
    )
    user_sources = client.get(f"/api/v1/users/{regular_user.username}/sources", headers=headers)
    assert user_sources.status_code == 200
    assert any(item["id"] == standalone_id for item in user_sources.json())

    single_osa = client.get(f"/api/v1/events/{event_id}/osa", headers=headers)
    assert single_osa.status_code == 200, single_osa.text
    assert client.get("/api/v1/events/osa", headers=headers).status_code == 200
    assert client.get(f"/api/v1/cases/{case_id}/osa", headers=headers).status_code == 200
    assert (
        client.get(f"/api/v1/sources/{add_src.json()['id']}/osa", headers=headers).status_code
        == 200
    )

    imported = client.post(
        "/api/v1/osa/import",
        headers={**second_headers, "Content-Type": "application/json"},
        content=single_osa.content,
    )
    assert imported.status_code == 200, imported.text
    assert imported.json()["events"] == {"created": 1, "updated": 0, "skipped": 0}

    for path in (
        "/api/v1/conflicts",
        "/api/v1/conflicts/suggested",
        "/api/v1/tags",
        "/api/v1/tags/suggested",
        "/api/v1/search?q=API",
        "/api/v1/search/sections?q=API",
        "/api/v1/search/dates?q=API",
        "/api/v1/search/authors?q=",
    ):
        resp = client.get(path, headers=headers)
        assert resp.status_code == 200, f"GET {path}: {resp.status_code} {resp.text}"


def test_valid_admin_bearer_token_is_denied_on_all_disallowed_surfaces(db, admin_user, second_user):
    from tests._fixtures import client
    from tests.conftest import login_as
    from tests.events._helpers import published_geo

    token_id, raw_token = _mint_token(admin_user, name="admin-client")
    headers = _bearer(raw_token)

    geo = published_geo(db, admin_user)
    case_resp = client.post(
        "/api/v1/cases",
        headers=login_as(client, admin_user),
        json={"title": "Protected case", "description": "<p>Stay alive.</p>"},
    )
    assert case_resp.status_code == 201, case_resp.text
    case_id = case_resp.json()["id"]
    src_resp = client.post(
        f"/api/v1/cases/{case_id}/sources",
        headers=login_as(client, admin_user),
        json={
            "source": {
                "title": "Keep me",
                "capture_device": "smartphone",
                "links": [{"url": "https://example.com/keep-me"}],
            }
        },
    )
    assert src_resp.status_code == 201, src_resp.text
    source_id = src_resp.json()["id"]
    client.cookies.clear()

    disallowed: list[tuple[str, str, dict, str]] = [
        ("DELETE", f"/api/v1/cases/{case_id}", {}, "token_not_allowed"),
        ("DELETE", f"/api/v1/cases/{case_id}/events/{geo.id}", {}, "token_not_allowed"),
        ("DELETE", f"/api/v1/cases/{case_id}/sources/{source_id}", {}, "token_not_allowed"),
        (
            "POST",
            f"/api/v1/events/{geo.id}/close",
            {"json": {"close_reason": "nope"}},
            "token_not_allowed",
        ),
        ("POST", "/api/v1/auth/tokens", {"json": {"name": "nested"}}, "token_cannot_manage_tokens"),
        ("GET", "/api/v1/auth/tokens", {}, "token_cannot_manage_tokens"),
        ("DELETE", f"/api/v1/auth/tokens/{token_id}", {}, "token_cannot_manage_tokens"),
        (
            "POST",
            "/api/v1/auth/change-password",
            {"json": {"current_password": "password123", "new_password": "newpassword456"}},
            "token_not_allowed",
        ),
        ("POST", "/api/v1/auth/logout", {}, "token_not_allowed"),
        ("PATCH", "/api/v1/users/me", {"json": {"bio": "blocked"}}, "token_not_allowed"),
        ("GET", "/api/v1/users/me/preferences", {}, "token_not_allowed"),
        ("GET", "/api/v1/users/me/invite-codes", {}, "token_not_allowed"),
        ("DELETE", "/api/v1/users/me/avatar", {}, "token_not_allowed"),
        ("GET", "/api/v1/admin/users", {}, "token_not_allowed"),
        ("GET", "/api/v1/admin/detection-stats", {}, "token_not_allowed"),
        ("DELETE", f"/api/v1/admin/events/{geo.id}", {}, "token_not_allowed"),
        ("POST", f"/api/v1/users/{second_user.username}/follow", {}, "token_not_allowed"),
        ("DELETE", f"/api/v1/users/{second_user.username}/follow", {}, "token_not_allowed"),
        (
            "POST",
            "/api/v1/reports",
            {"json": {"kind": "event", "target_id": str(geo.id), "reason": "other"}},
            "token_not_allowed",
        ),
        ("GET", "/api/v1/notifications", {}, "token_not_allowed"),
        ("GET", "/api/v1/organizations/any-org", {}, "token_not_allowed"),
        ("POST", "/api/v1/tags", {"json": {"name": "blocked-tag"}}, "token_not_allowed"),
        ("GET", "/api/v1/feed", {}, "token_not_allowed"),
    ]
    for method, path, kwargs, expected_code in disallowed:
        resp = client.request(method, path, headers=headers, **kwargs)
        assert resp.status_code == 403, f"{method} {path}: {resp.status_code} {resp.text}"
        assert error_code(resp) == expected_code

    db.expire_all()
    assert db.get(Event, geo.id) is not None
    assert db.get(Case, uuid.UUID(case_id)) is not None


def test_security_edge_cases_revoked_inactive_deleted_and_read_quota(
    db, make_user, admin_user, live_limiter, low_read_quota
):
    from tests._fixtures import client
    from tests.conftest import login_as

    user = make_user("sec")
    token_id, raw_token = _mint_token(user)
    headers = _bearer(raw_token)

    # Revoking rejects immediately on both private and public allowlisted routes.
    revoked = client.delete(f"/api/v1/auth/tokens/{token_id}", headers=login_as(client, user))
    assert revoked.status_code == 204
    client.cookies.clear()
    for path in ("/api/v1/auth/me", "/api/v1/events", "/api/v1/tags", "/api/v1/conflicts"):
        resp = client.get(path, headers=headers)
        assert resp.status_code == 401
        assert error_code(resp) == "invalid_token"

    # Deactivated account fails on both private and public allowlisted routes.
    deactivated = make_user("off")
    _, off_token = _mint_token(deactivated)
    db.query(User).filter(User.id == deactivated.id).update({User.is_active: False})
    db.commit()
    for path in ("/api/v1/auth/me", "/api/v1/tags"):
        resp = client.get(path, headers=_bearer(off_token))
        assert resp.status_code == 401
        assert error_code(resp) == "invalid_token"

    # Soft-deleted account fails on both private and public allowlisted routes.
    deleted = make_user("del")
    _, del_token = _mint_token(deleted)
    admin_service.soft_delete_user(db, actor_id=admin_user.id, user_id=deleted.id)
    for path in ("/api/v1/auth/me", "/api/v1/tags"):
        resp = client.get(path, headers=_bearer(del_token))
        assert resp.status_code == 401
        assert error_code(resp) == "invalid_token"

    # Cookie + Bearer on an allowlisted write returns 400 ambiguous_auth.
    live = make_user("both")
    _, live_token = _mint_token(live)
    both_headers = {
        **_bearer(live_token),
        "Cookie": f"{SESSION_COOKIE}={create_access_token(live)}",
    }
    amb = client.post(
        "/api/v1/cases",
        json={"title": "Ambiguous", "description": "<p>Nope.</p>"},
        headers=both_headers,
    )
    assert amb.status_code == 400
    assert error_code(amb) == "ambiguous_auth"

    # Authenticated read quota applies to Bearer reads across rotating IPs.
    for i in range(low_read_quota):
        ip = f"198.18.{i // 256}.{i % 256}"
        resp = client.get("/api/v1/tags", headers={**_bearer(live_token), "X-Forwarded-For": ip})
        assert resp.status_code == 200, f"request {i} returned {resp.status_code}"
    over = client.get(
        "/api/v1/conflicts",
        headers={**_bearer(live_token), "X-Forwarded-For": "198.19.1.1"},
    )
    assert over.status_code == 429
    assert error_code(over) == READ_QUOTA_EXCEEDED_CODE

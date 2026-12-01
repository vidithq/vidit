"""API token allowlist surface audits and HTTP integration tests.

The static route-table audits and non-DB HTTP policy checks need no database. The
integration tests exercise every allowlisted route and representative denied routes against a
real database session.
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
from app.models.user import User
from app.services.auth_cookies import SESSION_COOKIE
from tests._fixtures import TINY_JPEG, client, error_code
from tests.conftest import login_as

_API_DOC = Path(__file__).resolve().parents[2] / "docs" / "api.md"
_SURFACE_CLIENT = TestClient(app)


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


# ── Static route-table audits ────────────────────────────────────────────────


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

    assert ("POST", "/api/v1/events/{event_id}/close") not in API_TOKEN_ALLOWED_ROUTES
    assert ("POST", "/api/v1/tags") not in API_TOKEN_ALLOWED_ROUTES


def test_every_app_route_is_explicitly_classified():
    mounted = _all_app_routes()
    denied = mounted - API_TOKEN_ALLOWED_ROUTES - API_TOKEN_MANAGEMENT_ROUTES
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
    assert client.get(f"/api/v1/sources/{standalone_id}/osa", headers=headers).status_code == 200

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


def test_an_admin_bearer_token_gains_no_admin_reach(admin_user):
    """Admin rights do not widen the allowlist: the denial comes before the token is read."""
    _, raw_token = _mint_token(admin_user, name="admin-client")
    headers = _bearer(raw_token)
    for path in (
        f"/api/v1/admin/events/{uuid.UUID(int=1)}",
        f"/api/v1/cases/{uuid.UUID(int=1)}",
    ):
        resp = client.delete(path, headers=headers)
        assert resp.status_code == 403, f"DELETE {path}: {resp.status_code} {resp.text}"
        assert error_code(resp) == "token_not_allowed"


def test_bearer_reads_share_one_quota_across_rotating_ips(make_user, live_limiter, low_read_quota):
    """The authenticated read quota follows the account, not the client address."""
    _, raw_token = _mint_token(make_user("quota"))
    headers = _bearer(raw_token)
    for i in range(low_read_quota):
        ip = f"198.18.{i // 256}.{i % 256}"
        resp = client.get("/api/v1/tags", headers={**headers, "X-Forwarded-For": ip})
        assert resp.status_code == 200, f"request {i} returned {resp.status_code}"
    over = client.get(
        "/api/v1/conflicts",
        headers={**headers, "X-Forwarded-For": "198.19.1.1"},
    )
    assert over.status_code == 429
    assert error_code(over) == READ_QUOTA_EXCEEDED_CODE

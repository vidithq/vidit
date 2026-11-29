"""Organizations: the site admin's create, the public reads, invitations under
mutual follow, roles, removal and leaving, and the last-admin guard."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from app.models.audit_log import AuditLog
from app.models.follow import Follow
from app.models.notification import Notification
from app.models.organization import OrganizationMember
from app.models.user import User
from tests._fixtures import TINY_JPEG, client, error_code
from tests.conftest import login_as

_ADMIN_CREATE = "/api/v1/admin/organizations"


def _org(slug: str) -> str:
    return f"/api/v1/organizations/{slug}"


@pytest.fixture
def site_admin(make_user):
    return make_user(is_admin=True)


@pytest.fixture
def org_manager(make_user):
    return make_user()


@pytest.fixture
def org(site_admin, org_manager):
    slug = f"org-{uuid.uuid4().hex[:8]}"
    headers = login_as(client, site_admin)
    response = client.post(
        _ADMIN_CREATE,
        headers=headers,
        json={
            "name": "Open Source Watch",
            "slug": slug,
            "x_handle": f"@OSW{uuid.uuid4().hex[:6]}",
            "bio": "We geolocate.",
            "external_links": {"website": "https://example.org"},
            "manager_username": org_manager.username,
        },
    )
    assert response.status_code == 201, response.text
    client.cookies.clear()
    return response.json()


def _follow_both(db, a: User, b: User) -> None:
    db.add_all(
        [Follow(follower_id=a.id, followed_id=b.id), Follow(follower_id=b.id, followed_id=a.id)]
    )
    db.commit()


def _invite(inviter: User, slug: str, invitee: User):
    headers = login_as(client, inviter)
    return client.post(
        f"{_org(slug)}/invites", headers=headers, json={"username": invitee.username}
    )


def _join(db, inviter: User, slug: str, invitee: User) -> None:
    _follow_both(db, inviter, invitee)
    assert _invite(inviter, slug, invitee).status_code == 201
    headers = login_as(client, invitee)
    assert client.post(f"{_org(slug)}/invites/accept", headers=headers).status_code == 204


def test_site_admin_creates_an_organization_with_its_first_manager(
    db, org, site_admin, org_manager
):
    assert org["name"] == "Open Source Watch"
    assert org["x_handle"].startswith("osw")
    assert org["external_links"] == {"website": "https://example.org"}
    assert org["member_count"] == 1
    member = db.query(OrganizationMember).filter_by(organization_id=uuid.UUID(org["id"])).one()
    assert (member.user_id, member.role) == (org_manager.id, "manager")
    audit = db.query(AuditLog).filter_by(actor_id=site_admin.id).one()
    assert audit.action == "organization_created"
    assert audit.target["slug"] == org["slug"]


def test_analysts_and_organizations_share_one_x_handle_namespace(
    db, org, site_admin, org_manager, make_user
):
    headers = login_as(client, site_admin)
    analyst = make_user()
    taken = client.patch(
        f"/api/v1/admin/users/{analyst.id}",
        json={"x_handle": org["x_handle"]},
        headers=headers,
    )
    assert (taken.status_code, error_code(taken)) == (409, "x_handle_conflict")

    handle = f"an{uuid.uuid4().hex[:8]}"
    analyst.x_handle = handle
    db.commit()
    refused = client.post(
        _ADMIN_CREATE,
        headers=headers,
        json={
            "name": "Mirror",
            "slug": f"mirror-{uuid.uuid4().hex[:6]}",
            "x_handle": handle,
            "manager_username": org_manager.username,
        },
    )
    assert (refused.status_code, error_code(refused)) == (409, "x_handle_conflict")


@pytest.mark.parametrize(
    ("constraint", "expected_code"),
    [
        ("organizations_x_handle_key", "x_handle_conflict"),
        ("organizations_slug_key", "slug_taken"),
    ],
)
def test_create_organization_concurrent_collision_maps_constraint(
    db, site_admin, org_manager, monkeypatch, constraint, expected_code
):
    from types import SimpleNamespace

    from sqlalchemy.exc import IntegrityError

    from app.models.organization import Organization
    from app.schemas.organization import OrganizationCreate
    from app.services import organizations as org_service

    real_flush = db.flush

    def race_flush():
        if any(isinstance(obj, Organization) for obj in db.new):
            orig = SimpleNamespace(diag=SimpleNamespace(constraint_name=constraint))
            raise IntegrityError("INSERT INTO organizations ...", {}, orig)
        return real_flush()

    monkeypatch.setattr(db, "flush", race_flush)
    body = OrganizationCreate(
        name="Race Org",
        slug=f"race-{uuid.uuid4().hex[:6]}",
        x_handle=f"race_{uuid.uuid4().hex[:6]}",
        manager_username=org_manager.username,
    )
    with pytest.raises(org_service.CodedError) as excinfo:
        org_service.create_organization(db, actor=site_admin, body=body)
    assert excinfo.value.code == expected_code


def test_create_is_site_admin_only(make_user, org_manager):
    headers = login_as(client, make_user())
    response = client.post(
        _ADMIN_CREATE,
        headers=headers,
        json={"name": "X", "slug": "nope", "manager_username": org_manager.username},
    )
    assert response.status_code == 403


@pytest.mark.parametrize("slug", ["A", "-lead", "trail-", "has space", "x" * 51])
def test_create_rejects_a_malformed_slug(site_admin, org_manager, slug):
    headers = login_as(client, site_admin)
    response = client.post(
        _ADMIN_CREATE,
        headers=headers,
        json={"name": "X", "slug": slug, "manager_username": org_manager.username},
    )
    assert response.status_code == 422


def test_create_refuses_a_taken_slug_and_an_unknown_admin(org, site_admin, org_manager):
    headers = login_as(client, site_admin)
    taken = client.post(
        _ADMIN_CREATE,
        headers=headers,
        json={"name": "Copy", "slug": org["slug"], "manager_username": org_manager.username},
    )
    assert taken.status_code == 409
    assert error_code(taken) == "slug_taken"
    unknown = client.post(
        _ADMIN_CREATE,
        headers=headers,
        json={"name": "Copy", "slug": f"c-{uuid.uuid4().hex[:6]}", "manager_username": "nobody-x"},
    )
    assert unknown.status_code == 404


# Public reads


def test_public_page_and_viewer_fields(org, org_manager, make_user):
    anonymous = client.get(_org(org["slug"])).json()
    assert anonymous["viewer_role"] is None
    assert anonymous["viewer_can_manage"] is False

    login_as(client, org_manager)
    own = client.get(_org(org["slug"])).json()
    assert own["viewer_role"] == "manager"
    assert own["viewer_can_manage"] is True

    assert client.get(_org("no-such-org")).status_code == 404


def test_members_list_and_profile_memberships(db, org, org_manager, make_user):
    member = make_user()
    _join(db, org_manager, org["slug"], member)
    client.cookies.clear()

    members = client.get(f"{_org(org['slug'])}/members").json()
    assert [(m["user"]["username"], m["role"]) for m in members] == [
        (org_manager.username, "manager"),
        (member.username, "member"),
    ]

    memberships = client.get(f"/api/v1/users/{member.username}/organizations").json()
    assert [(m["organization"]["slug"], m["role"]) for m in memberships] == [
        (org["slug"], "member")
    ]
    profile = client.get(f"/api/v1/users/{member.username}").json()
    assert profile["organizations"] == memberships


def test_soft_deleted_members_drop_out_of_the_reads(db, org, org_manager, make_user):
    member = make_user()
    _join(db, org_manager, org["slug"], member)
    member.deleted_at = datetime.now(UTC)
    db.merge(member)
    db.commit()
    client.cookies.clear()
    assert len(client.get(f"{_org(org['slug'])}/members").json()) == 1
    assert client.get(_org(org["slug"])).json()["member_count"] == 1


# Invitations


def test_invite_requires_mutual_follow(db, org, org_manager, make_user):
    invitee = make_user()
    refused = _invite(org_manager, org["slug"], invitee)
    assert refused.status_code == 403
    assert error_code(refused) == "not_mutual_follow"

    db.add(Follow(follower_id=org_manager.id, followed_id=invitee.id))
    db.commit()
    assert error_code(_invite(org_manager, org["slug"], invitee)) == "not_mutual_follow"

    db.add(Follow(follower_id=invitee.id, followed_id=org_manager.id))
    db.commit()
    assert _invite(org_manager, org["slug"], invitee).status_code == 201
    again = _invite(org_manager, org["slug"], invitee)
    assert again.status_code == 409
    assert error_code(again) == "already_invited"


def test_only_an_org_manager_invites(db, org, org_manager, make_user):
    member, outsider = make_user(), make_user()
    _join(db, org_manager, org["slug"], member)
    _follow_both(db, member, outsider)
    refused = _invite(member, org["slug"], outsider)
    assert refused.status_code == 403
    assert error_code(refused) == "not_organization_manager"


def test_candidates_are_mutual_follows_not_yet_in_or_invited(db, org, org_manager, make_user):
    mutual, one_way, invited, member = make_user(), make_user(), make_user(), make_user()
    _follow_both(db, org_manager, mutual)
    db.add(Follow(follower_id=org_manager.id, followed_id=one_way.id))
    db.commit()
    _follow_both(db, org_manager, invited)
    assert _invite(org_manager, org["slug"], invited).status_code == 201
    _join(db, org_manager, org["slug"], member)

    login_as(client, org_manager)
    candidates = client.get(f"{_org(org['slug'])}/invite-candidates").json()
    assert [c["username"] for c in candidates] == [mutual.username]

    pending = client.get(f"{_org(org['slug'])}/invites").json()
    assert [p["user"]["username"] for p in pending] == [invited.username]


def test_accept_joins_and_notifies_both_sides(db, org, org_manager, make_user):
    invitee = make_user()
    _follow_both(db, org_manager, invitee)
    assert _invite(org_manager, org["slug"], invitee).status_code == 201

    login_as(client, invitee)
    page = client.get(_org(org["slug"])).json()
    assert page["viewer_invited"] is True
    feed = client.get("/api/v1/notifications").json()
    assert feed[0]["kind"] == "organization_invite"
    assert feed[0]["organization"]["slug"] == org["slug"]
    assert feed[0]["actor"]["username"] == org_manager.username

    headers = login_as(client, invitee)
    assert client.post(f"{_org(org['slug'])}/invites/accept", headers=headers).status_code == 204
    page = client.get(_org(org["slug"])).json()
    assert (page["viewer_role"], page["viewer_invited"]) == ("member", False)
    assert db.get(OrganizationMember, (uuid.UUID(org["id"]), invitee.id)).state == "active"

    accepted = (
        db.query(Notification)
        .filter_by(user_id=org_manager.id, kind="organization_invite_accepted")
        .one()
    )
    assert accepted.actor_id == invitee.id

    again = client.post(f"{_org(org['slug'])}/invites/accept", headers=headers)
    assert again.status_code == 404


def test_decline_drops_the_invite_silently(db, org, org_manager, make_user):
    invitee = make_user()
    _follow_both(db, org_manager, invitee)
    assert _invite(org_manager, org["slug"], invitee).status_code == 201
    headers = login_as(client, invitee)
    assert client.post(f"{_org(org['slug'])}/invites/decline", headers=headers).status_code == 204
    assert db.query(OrganizationMember).filter_by(user_id=invitee.id).count() == 0
    assert db.query(Notification).filter_by(user_id=org_manager.id).count() == 0


def test_org_manager_cancels_an_invite(db, org, org_manager, make_user):
    invitee = make_user()
    _follow_both(db, org_manager, invitee)
    invited = _invite(org_manager, org["slug"], invitee).json()
    assert invited["user"]["username"] == invitee.username and "invited_at" in invited
    headers = login_as(client, org_manager)
    path = f"{_org(org['slug'])}/invites/{invitee.username}"
    assert client.delete(path, headers=headers).status_code == 204
    assert client.delete(path, headers=headers).status_code == 404


def test_an_analyst_joins_several_organizations(db, org, site_admin, org_manager, make_user):
    second_admin, analyst = make_user(), make_user()
    headers = login_as(client, site_admin)
    second = client.post(
        _ADMIN_CREATE,
        headers=headers,
        json={
            "name": "Another collective",
            "slug": f"two-{uuid.uuid4().hex[:6]}",
            "manager_username": second_admin.username,
        },
    ).json()
    _join(db, org_manager, org["slug"], analyst)
    _join(db, second_admin, second["slug"], analyst)
    names = [
        m["organization"]["name"]
        for m in client.get(f"/api/v1/users/{analyst.username}/organizations").json()
    ]
    assert names == ["Another collective", "Open Source Watch"]


# Roles, removal, leaving


def test_last_manager_cannot_leave_or_be_demoted(db, org, org_manager, make_user):
    member = make_user()
    _join(db, org_manager, org["slug"], member)
    listed = {
        row["user"]["username"]: row for row in client.get(f"{_org(org['slug'])}/members").json()
    }
    assert (
        listed[org_manager.username]["can_leave"],
        listed[org_manager.username]["can_demote"],
    ) == (
        False,
        False,
    )
    assert (listed[member.username]["can_leave"], listed[member.username]["can_demote"]) == (
        True,
        False,
    )

    headers = login_as(client, org_manager)
    members = f"{_org(org['slug'])}/members/{org_manager.username}"
    demote = client.patch(members, headers=headers, json={"role": "member"})
    assert demote.status_code == 409
    assert error_code(demote) == "last_manager"
    leave = client.delete(members, headers=headers)
    assert leave.status_code == 409
    assert error_code(leave) == "last_manager"


def test_promote_then_the_former_manager_may_leave(db, org, org_manager, make_user):
    member = make_user()
    _join(db, org_manager, org["slug"], member)
    headers = login_as(client, org_manager)
    promoted = client.patch(
        f"{_org(org['slug'])}/members/{member.username}", headers=headers, json={"role": "manager"}
    )
    assert promoted.status_code == 200
    assert promoted.json()["role"] == "manager"
    assert (promoted.json()["can_leave"], promoted.json()["can_demote"]) == (True, True)
    listed = {
        row["user"]["username"]: row for row in client.get(f"{_org(org['slug'])}/members").json()
    }
    assert (
        listed[org_manager.username]["can_leave"],
        listed[org_manager.username]["can_demote"],
    ) == (
        True,
        True,
    )
    leave = client.delete(f"{_org(org['slug'])}/members/{org_manager.username}", headers=headers)
    assert leave.status_code == 204


def test_member_leaves_but_cannot_remove_others(db, org, org_manager, make_user):
    a, b = make_user(), make_user()
    _join(db, org_manager, org["slug"], a)
    _join(db, org_manager, org["slug"], b)
    headers = login_as(client, a)
    refused = client.delete(f"{_org(org['slug'])}/members/{b.username}", headers=headers)
    assert refused.status_code == 403
    role = client.patch(
        f"{_org(org['slug'])}/members/{a.username}", headers=headers, json={"role": "manager"}
    )
    assert role.status_code == 403
    assert (
        client.delete(f"{_org(org['slug'])}/members/{a.username}", headers=headers).status_code
        == 204
    )


def test_org_manager_removes_a_member(db, org, org_manager, make_user):
    member = make_user()
    _join(db, org_manager, org["slug"], member)
    headers = login_as(client, org_manager)
    path = f"{_org(org['slug'])}/members/{member.username}"
    assert client.delete(path, headers=headers).status_code == 204
    assert client.delete(path, headers=headers).status_code == 404


def test_site_admin_manages_any_organization_without_the_viewer_flag(
    db, org, site_admin, make_user, org_manager
):
    member = make_user()
    _join(db, org_manager, org["slug"], member)
    headers = login_as(client, site_admin)
    read = client.get(_org(org["slug"])).json()
    assert (read["viewer_role"], read["viewer_can_manage"]) == (None, False)
    assert read["approval_request_audience"] is None
    promoted = client.patch(
        f"{_org(org['slug'])}/members/{member.username}", headers=headers, json={"role": "manager"}
    )
    assert promoted.status_code == 200


# Profile edit


def test_org_manager_edits_bio_links_and_picture(db, org, org_manager, make_user):
    headers = login_as(client, org_manager)
    response = client.patch(
        _org(org["slug"]),
        headers=headers,
        json={"bio": "  New framing  ", "external_links": {"x": "@osw", "website": None}},
    )
    assert response.status_code == 200, response.text
    assert response.json()["bio"] == "New framing"
    assert response.json()["external_links"] == {"x": "osw"}

    picture = client.put(
        f"{_org(org['slug'])}/avatar",
        headers=headers,
        files={"file": ("a.jpg", TINY_JPEG, "image/jpeg")},
    )
    assert picture.status_code == 200, picture.text
    assert f"avatars/{org['id']}/" in picture.json()["avatar_url"]
    cleared = client.delete(f"{_org(org['slug'])}/avatar", headers=headers)
    assert cleared.json()["avatar_url"] is None

    other = make_user()
    refused = client.patch(
        _org(org["slug"]), headers=login_as(client, other), json={"bio": "taken over"}
    )
    assert refused.status_code == 403
    assert (
        client.patch(_org(org["slug"]), headers=headers, json={"name": "Renamed"}).status_code
        == 422
    )


# Erasure of the last org manager


@pytest.mark.parametrize("hard", [True, False])
def test_erasing_the_last_manager_promotes_the_earliest_member(
    db, org, site_admin, org_manager, make_user, hard
):
    first, second = make_user(), make_user()
    _join(db, org_manager, org["slug"], first)
    _join(db, org_manager, org["slug"], second)

    headers = login_as(client, site_admin)
    suffix = "?hard=true" if hard else ""
    response = client.delete(f"/api/v1/admin/users/{org_manager.id}{suffix}", headers=headers)
    assert response.status_code == 200, response.text

    db.expire_all()
    roles = {
        m.user_id: m.role
        for m in db.query(OrganizationMember).filter_by(organization_id=uuid.UUID(org["id"]))
    }
    assert (roles[first.id], roles[second.id]) == ("manager", "member")
    inherited = db.query(Notification).filter_by(kind="organization_manager_inherited").all()
    assert [(n.user_id, n.actor_id, str(n.organization_id)) for n in inherited] == [
        (first.id, None, org["id"])
    ]


def test_no_handover_while_another_manager_is_live(db, org, site_admin, org_manager, make_user):
    co_manager, member = make_user(), make_user()
    _join(db, org_manager, org["slug"], co_manager)
    _join(db, org_manager, org["slug"], member)
    headers = login_as(client, org_manager)
    client.patch(
        f"{_org(org['slug'])}/members/{co_manager.username}",
        headers=headers,
        json={"role": "manager"},
    )

    headers = login_as(client, site_admin)
    erased = client.delete(f"/api/v1/admin/users/{org_manager.id}?hard=true", headers=headers)
    assert erased.status_code == 200
    db.expire_all()
    assert db.query(OrganizationMember).filter_by(user_id=member.id).one().role == "member"
    assert db.query(Notification).filter_by(kind="organization_manager_inherited").count() == 0


def test_an_organization_left_without_admin_is_flagged(db, org, site_admin, org_manager):
    headers = login_as(client, site_admin)
    erased = client.delete(f"/api/v1/admin/users/{org_manager.id}?hard=true", headers=headers)
    assert erased.status_code == 200

    rows = client.get(_ADMIN_CREATE, headers=headers).json()
    flagged = next(r for r in rows if r["slug"] == org["slug"])
    assert (flagged["member_count"], flagged["manager_count"]) == (0, 0)
    assert rows[0]["manager_count"] == 0


def test_a_site_admin_names_an_org_manager_for_an_organization_left_without_one(
    db, org, site_admin, org_manager, make_user
):
    headers = login_as(client, site_admin)
    assert (
        client.delete(
            f"/api/v1/admin/users/{org_manager.id}?hard=true", headers=headers
        ).status_code
        == 200
    )
    heir = make_user()
    path = f"{_ADMIN_CREATE}/{org['slug']}/managers"

    assert client.post(path, json={"username": "nobody-at-all"}, headers=headers).status_code == 404
    response = client.post(path, json={"username": heir.username}, headers=headers)
    assert response.status_code == 201, response.text
    assert (response.json()["user"]["username"], response.json()["role"]) == (
        heir.username,
        "manager",
    )
    rows = client.get(_ADMIN_CREATE, headers=headers).json()
    assert next(r for r in rows if r["slug"] == org["slug"])["manager_count"] == 1
    audit = db.query(AuditLog).filter_by(action="organization_manager_appointed").all()
    assert [a.target["user_id"] for a in audit] == [str(heir.id)]

    headers = login_as(client, heir)
    forbidden = client.post(path, json={"username": heir.username}, headers=headers)
    assert forbidden.status_code == 403
    assert forbidden.json()["detail"] == {
        "code": "admin_required",
        "message": "Admin access required",
    }


def test_the_approval_request_audience_shows_to_managers_only(org, org_manager, make_user):
    client.cookies.clear()
    assert client.get(_org(org["slug"])).json()["approval_request_audience"] is None
    login_as(client, make_user())
    assert client.get(_org(org["slug"])).json()["approval_request_audience"] is None
    login_as(client, org_manager)
    assert client.get(_org(org["slug"])).json()["approval_request_audience"] == "following"


def test_deactivated_members_and_managers_are_excluded_from_liveness_and_handover(
    db, org, site_admin, org_manager, make_user
):
    from app.models.organization import Organization
    from app.services import organizations as org_service
    from app.services import users as users_service

    deactivated_mgr = make_user()
    deactivated_member = make_user()
    live_member = make_user()
    deactivated_candidate = make_user()
    deactivated_invited = make_user()

    _join(db, org_manager, org["slug"], deactivated_mgr)
    _join(db, org_manager, org["slug"], deactivated_member)
    _join(db, org_manager, org["slug"], live_member)
    _follow_both(db, org_manager, deactivated_candidate)
    _follow_both(db, org_manager, deactivated_invited)
    assert _invite(org_manager, org["slug"], deactivated_invited).status_code == 201

    headers = login_as(client, org_manager)
    assert (
        client.patch(
            f"{_org(org['slug'])}/members/{deactivated_mgr.username}",
            headers=headers,
            json={"role": "manager"},
        ).status_code
        == 200
    )

    deactivated_mgr.is_active = False
    deactivated_member.is_active = False
    deactivated_candidate.is_active = False
    deactivated_invited.is_active = False
    db.commit()

    # Deactivated users disappear from member lists, invite lists, and candidates.
    client.cookies.clear()
    members = client.get(f"{_org(org['slug'])}/members").json()
    assert [m["user"]["username"] for m in members] == [
        org_manager.username,
        live_member.username,
    ]
    assert members[0]["can_leave"] is False
    assert members[0]["can_demote"] is False
    assert client.get(_org(org["slug"])).json()["member_count"] == 2

    login_as(client, org_manager)
    assert client.get(f"{_org(org['slug'])}/invite-candidates").json() == []
    assert client.get(f"{_org(org['slug'])}/invites").json() == []

    # A deactivated manager does not satisfy _guard_last_manager.
    demote = client.patch(
        f"{_org(org['slug'])}/members/{org_manager.username}",
        headers=headers,
        json={"role": "member"},
    )
    assert demote.status_code == 409
    assert error_code(demote) == "last_manager"
    leave = client.delete(f"{_org(org['slug'])}/members/{org_manager.username}", headers=headers)
    assert leave.status_code == 409
    assert error_code(leave) == "last_manager"

    # When the sole live manager leaves, handover ignores deactivated managers and promotes
    # the earliest live member instead of deactivated_member.
    erased = client.delete(
        f"/api/v1/admin/users/{org_manager.id}", headers=login_as(client, site_admin)
    )
    assert erased.status_code == 200, erased.text
    db.expire_all()
    org_id = uuid.UUID(org["id"])
    assert db.get(OrganizationMember, (org_id, live_member.id)).role == "manager"
    assert db.get(OrganizationMember, (org_id, deactivated_member.id)).role == "member"
    assert org_service.live_member_ids(org_id) is not None
    org_row = db.get(Organization, org_id)
    assert users_service is not None and org_row is not None


def test_concurrent_org_avatar_updates_leave_zero_orphaned_objects(db, org, make_user, monkeypatch):
    import threading

    from app.database import SessionLocal
    from app.models.organization import Organization
    from app.services import users as users_service
    from tests._fixtures import storage_key, stored_keys

    org_id = uuid.UUID(org["id"])
    # Seed initial avatar.
    s0 = SessionLocal()
    try:
        o0 = s0.get(Organization, org_id)
        users_service.set_avatar(s0, owner=o0, data=TINY_JPEG, content_type="image/jpeg")
    finally:
        s0.close()

    barrier = threading.Barrier(2)
    errors: list[BaseException] = []

    def worker():
        s = SessionLocal()
        try:
            o = s.get(Organization, org_id)
            barrier.wait(timeout=2)
            users_service.set_avatar(s, owner=o, data=TINY_JPEG, content_type="image/jpeg")
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            s.close()

    t1 = threading.Thread(target=worker)
    t2 = threading.Thread(target=worker)
    t1.start()
    t2.start()
    t1.join(timeout=5)
    t2.join(timeout=5)

    assert errors == []
    db.expire_all()
    refreshed = db.get(Organization, org_id)
    assert refreshed is not None and refreshed.avatar_url is not None
    org_keys = {k for k in stored_keys() if k.startswith(f"avatars/{org_id}/")}
    assert org_keys == {storage_key(refreshed.avatar_url)}

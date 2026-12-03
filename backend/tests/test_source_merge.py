"""Merging the sources of one owner that hold the same content, and a staged upload naming a file
its uploader already stores."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from app.models.approval import EventApproval
from app.models.case import CaseSource
from app.models.content_report import ContentReport
from app.models.event import STATUS_DETECTED, Event, EventVersion
from app.models.media import Media
from app.models.source import EventSource, Source, SourceLink
from app.models.upload import Upload
from app.services.evidence_intake import unreferenced
from app.services.source_merge import (
    SKIP_DIFFERS,
    SKIP_DUPLICATE_OSA_ID,
    SKIP_EARLIER_VERSION,
    SKIP_GRAPHIC,
    SKIP_ORIGINAL_DELETED,
    SKIP_ORIGINAL_PRIVATE,
    SKIP_ORIGINAL_SUPERSEDED,
    SKIP_ORIGINAL_WITHHELD,
    SKIP_PROOF,
    SKIP_REPORTED,
    SKIP_ROLES,
    SKIP_UNCITED,
    SKIP_VERSIONS,
    merge_owner_sources,
)
from app.services.storage import get_storage
from tests._fixtures import (
    client,
    fake_sha256,
    make_case,
    make_event,
    store_bytes,
    stored_path,
)
from tests.conftest import login_as
from tests.events._helpers import stage_file

_START = datetime(2026, 1, 1, tzinfo=UTC)


def _stored_url(data: bytes = b"footage") -> str:
    key = f"detected/{uuid.uuid4()}.jpg"
    store_bytes(data, key)
    return get_storage().public_url(key)


def _row(
    owner,
    *,
    sha: str,
    url: str | None = None,
    minutes: int = 0,
    title: str = "",
    link: str = "https://x.com/a/status/1",
    **columns,
) -> Source:
    """A source as ingestion wrote one per event: its own row and its own stored object."""
    return Source(
        owner_id=owner.id,
        title=title,
        created_at=_START + timedelta(minutes=minutes),
        links=[SourceLink(url=link, posted_at=_START)],
        media=Media(storage_url=url or _stored_url(), kind="image", sha256=sha),
        **columns,
    )


def _cite(db, owner, *sources: Source, role: str = "direct", **kw) -> Event:
    return make_event(
        db,
        author=owner,
        sources=[EventSource(role=role, position=i, source=s) for i, s in enumerate(sources)],
        **kw,
    )


def _links(db, event_id) -> list[tuple[uuid.UUID, str | None, int]]:
    db.expire_all()
    return [
        (link.source_id, link.role, link.position)
        for link in db.query(EventSource)
        .filter(EventSource.event_id == event_id)
        .order_by(EventSource.position)
    ]


def _exists(db, source_id) -> bool:
    db.expire_all()
    return db.get(Source, source_id) is not None


def test_identical_rows_merge_onto_the_oldest(db, make_user):
    owner = make_user()
    sha = fake_sha256()
    first = _row(owner, sha=sha)
    second = _row(owner, sha=sha, minutes=1, is_graphic=True, is_standalone=True)
    one = _cite(db, owner, first)
    other_row = Source(owner_id=owner.id, title="Map", links=[SourceLink(url="https://m.ap/1")])
    two = _cite(db, owner, other_row, second, role="indirect", status=STATUS_DETECTED)

    result = merge_owner_sources(db, owner.id, apply=True)

    assert (result.groups, result.rows_merged, result.citations_moved) == (1, 1, 1)
    assert _links(db, one.id) == [(first.id, "direct", 0)]
    assert _links(db, two.id) == [(other_row.id, "indirect", 0), (first.id, "indirect", 1)]
    assert not _exists(db, second.id)
    survivor = db.get(Source, first.id)
    assert survivor is not None
    assert survivor.is_graphic and survivor.is_standalone


def test_a_published_event_files_no_version(db, make_user):
    owner, reviewer = make_user(), make_user()
    sha = fake_sha256()
    first, second = _row(owner, sha=sha), _row(owner, sha=sha, minutes=1)
    _cite(db, owner, first)
    published = _cite(db, owner, second)
    db.add(EventApproval(event_id=published.id, version_no=1, reviewer_id=reviewer.id))
    db.commit()

    merge_owner_sources(db, owner.id, apply=True)

    db.expire_all()
    event = db.get(Event, published.id)
    assert event is not None and event.version_no == 1
    assert db.query(EventVersion).filter(EventVersion.event_id == published.id).count() == 0
    approvals = db.query(EventApproval).filter(EventApproval.event_id == published.id).all()
    assert [(a.version_no, a.reviewer_id) for a in approvals] == [(1, reviewer.id)]
    assert _links(db, published.id) == [(first.id, "direct", 0)]


def test_case_citations_and_reports_move(db, make_user):
    owner = make_user()
    sha = fake_sha256()
    first, second = _row(owner, sha=sha), _row(owner, sha=sha, minutes=1)
    _cite(db, owner, first, second)
    both, only_second = make_case(db, owner=owner), make_case(db, owner=owner)
    db.add_all(
        [
            CaseSource(case_id=both.id, source_id=first.id, position=1),
            CaseSource(case_id=both.id, source_id=second.id, position=0),
            CaseSource(case_id=only_second.id, source_id=second.id, position=3),
        ]
    )
    report = ContentReport(source_id=second.id, reason="other")
    db.add(report)
    db.commit()

    merge_owner_sources(db, owner.id, apply=True)

    db.expire_all()
    cited = {
        (link.case_id, link.source_id, link.position)
        for link in db.query(CaseSource).filter(CaseSource.case_id.in_([both.id, only_second.id]))
    }
    assert cited == {(both.id, first.id, 0), (only_second.id, first.id, 3)}
    db.refresh(report)
    assert report.source_id == first.id


def test_an_event_citing_two_rows_keeps_one_link(db, make_user):
    owner = make_user()
    sha = fake_sha256()
    first, second = _row(owner, sha=sha), _row(owner, sha=sha, minutes=1)
    geo = _cite(db, owner, second, first)

    result = merge_owner_sources(db, owner.id, apply=True)

    assert _links(db, geo.id) == [(first.id, "direct", 0)]
    assert result.citations_dropped == 1


def test_rows_of_two_owners_stay_apart(db, make_user):
    alice, bob = make_user(), make_user()
    sha = fake_sha256()
    mine, theirs = _row(alice, sha=sha), _row(bob, sha=sha, minutes=1)
    _cite(db, alice, mine)
    _cite(db, bob, theirs)

    assert merge_owner_sources(db, alice.id, apply=True).groups == 0
    assert merge_owner_sources(db, bob.id, apply=True).groups == 0
    assert _exists(db, mine.id) and _exists(db, theirs.id)


def test_rows_that_differ_in_one_field_stay_apart(db, make_user):
    owner = make_user()
    sha = fake_sha256()
    first, retitled = _row(owner, sha=sha), _row(owner, sha=sha, minutes=1, title="Strike")
    _cite(db, owner, first)
    _cite(db, owner, retitled)

    result = merge_owner_sources(db, owner.id, apply=True)

    assert result.groups == 0
    assert (result.apart_by_digest, result.apart_by_url) == (2, 2)
    assert _exists(db, first.id) and _exists(db, retitled.id)


def test_a_group_with_superseded_versions_is_skipped(db, make_user):
    owner = make_user()
    sha = fake_sha256()
    first, second = _row(owner, sha=sha), _row(owner, sha=sha, minutes=1, version_no=2)
    _cite(db, owner, first)
    _cite(db, owner, second)
    old = _row(owner, sha=fake_sha256(), head_id=second.id, title="Before")
    _cite(db, owner, old)

    result = merge_owner_sources(db, owner.id, apply=True)

    assert result.groups == 0
    assert [(s.reason, set(s.source_ids)) for s in result.skipped] == [
        (SKIP_VERSIONS, {first.id, second.id})
    ]
    assert _exists(db, second.id)


def test_the_report_writes_nothing_and_a_second_run_changes_nothing(db, make_user):
    owner = make_user()
    sha = fake_sha256()
    first, second = _row(owner, sha=sha), _row(owner, sha=sha, minutes=1)
    _cite(db, owner, first)
    geo = _cite(db, owner, second)
    second_file = stored_path(get_storage().key_from_url(second.media.storage_url) or "")

    report = merge_owner_sources(db, owner.id, apply=False)

    assert (report.groups, report.rows_merged, report.objects_freed) == (1, 1, 1)
    assert _exists(db, second.id) and second_file.exists()
    assert _links(db, geo.id) == [(second.id, "direct", 0)]

    applied = merge_owner_sources(db, owner.id, apply=True)
    assert (applied.groups, applied.rows_merged, applied.objects_freed) == (1, 1, 1)
    again = merge_owner_sources(db, owner.id, apply=True)
    assert (again.groups, again.rows_merged, again.citations_moved, again.objects_freed) == (
        0,
        0,
        0,
        0,
    )


def test_the_freed_object_is_swept_and_a_shared_one_kept(db, make_user):
    owner = make_user()
    sha = fake_sha256()
    shared = _stored_url()
    first, second, third = (
        _row(owner, sha=sha),
        _row(owner, sha=sha, minutes=1, url=shared),
        _row(owner, sha=sha, minutes=2),
    )
    other = _row(owner, sha=sha, minutes=3, url=shared, title="Other content")
    _cite(db, owner, first)
    _cite(db, owner, second)
    _cite(db, owner, third)
    _cite(db, owner, other)
    paths = {
        name: stored_path(get_storage().key_from_url(row.media.storage_url) or "")
        for name, row in (("first", first), ("shared", second), ("third", third))
    }

    result = merge_owner_sources(db, owner.id, apply=True)

    assert (result.rows_merged, result.objects_freed) == (2, 1)
    assert paths["first"].exists() and paths["shared"].exists()
    assert not paths["third"].exists()


def test_an_upload_of_a_stored_file_names_the_stored_object(db, make_user):
    owner, stranger = make_user(), make_user()

    def create(user) -> dict:
        resp = client.post(
            "/api/v1/sources",
            json={"title": "", "links": [], "upload_id": stage_file(user)},
            headers=login_as(client, user),
        )
        client.cookies.clear()
        assert resp.status_code == 201, resp.text
        return resp.json()

    first = create(owner)
    second_upload = stage_file(owner)
    resp = client.post(
        "/api/v1/sources",
        json={"title": "", "links": [], "upload_id": second_upload},
        headers=login_as(client, owner),
    )
    client.cookies.clear()
    assert resp.status_code == 201, resp.text
    second = resp.json()
    foreign = create(stranger)

    assert second["media"]["storage_url"] == first["media"]["storage_url"]
    assert foreign["media"]["storage_url"] != first["media"]["storage_url"]
    db.expire_all()
    spent = db.get(Upload, uuid.UUID(second_upload))
    assert spent is not None and spent.expires_at <= datetime.now(UTC)
    copy_url = get_storage().public_url(spent.storage_key)
    assert unreferenced(db, [copy_url]) == {copy_url}


def _original(db, owner, link: str, **columns) -> Source:
    """A public source of ``owner``, standalone unless ``columns`` say otherwise."""
    columns.setdefault("is_standalone", True)
    row = _row(owner, sha=fake_sha256(), link=link, title="Clip", **columns)
    db.add(row)
    db.commit()
    return row


def _duplicate(original: Source, owner, *, url: str | None = None, **columns) -> Source:
    """A duplicate ``owner`` holds of ``original``: its content, on the same stored object."""
    assert original.media is not None
    columns.setdefault("title", original.title)
    return Source(
        owner_id=owner.id,
        duplicated_from_source_id=original.id,
        created_at=_START + timedelta(minutes=5),
        links=[SourceLink(url=link.url, posted_at=link.posted_at) for link in original.links],
        media=Media(
            storage_url=url or original.media.storage_url,
            kind=original.media.kind,
            sha256=original.media.sha256,
        ),
        **columns,
    )


def test_an_identical_duplicate_becomes_a_citation_of_its_original(db, make_user):
    alice, bob = make_user(), make_user()
    original = _original(db, alice, "https://x.com/a/status/41")
    duplicate = _duplicate(original, bob, is_standalone=True)
    other = _row(bob, sha=fake_sha256(), link="https://x.com/b/status/2", title="Bob map")
    geo = _cite(db, bob, other, duplicate, role="indirect")
    case = make_case(db, owner=bob)
    db.add(CaseSource(case_id=case.id, source_id=duplicate.id, position=2))
    db.commit()
    duplicate_id, original_id, case_id = duplicate.id, original.id, case.id

    report = merge_owner_sources(db, bob.id, apply=False)

    assert (report.duplicates_cited, report.citations_moved) == (1, 2)
    assert _exists(db, duplicate_id)
    assert _links(db, geo.id) == [(other.id, "indirect", 0), (duplicate_id, "indirect", 1)]

    applied = merge_owner_sources(db, bob.id, apply=True)

    assert (applied.duplicates_cited, applied.duplicates_skipped) == (1, [])
    assert not _exists(db, duplicate_id)
    assert _links(db, geo.id) == [(other.id, "indirect", 0), (original_id, "indirect", 1)]
    [shelved] = db.query(CaseSource).filter(CaseSource.case_id == case_id).all()
    assert (shelved.source_id, shelved.position) == (original_id, 2)
    assert db.query(EventVersion).filter(EventVersion.event_id == geo.id).count() == 0
    assert db.get(Event, geo.id).version_no == 1
    assert _exists(db, original_id)

    again = merge_owner_sources(db, bob.id, apply=True)
    assert (again.duplicates_cited, again.duplicates_skipped, again.citations_moved) == (0, [], 0)


def test_an_event_citing_the_duplicate_and_its_original_keeps_one_link(db, make_user):
    alice, bob = make_user(), make_user()
    original = _original(db, alice, "https://x.com/a/status/42")
    duplicate = _duplicate(original, bob)
    geo = _cite(db, bob, duplicate, original)

    result = merge_owner_sources(db, bob.id, apply=True)

    assert (result.duplicates_cited, result.citations_dropped) == (1, 1)
    assert _links(db, geo.id) == [(original.id, "direct", 0)]


def test_duplicates_the_pass_cannot_turn_into_citations_are_skipped(db, make_user):
    alice, bob = make_user(), make_user()
    cases: dict[str, Source] = {}
    links = iter(f"https://x.com/a/status/{n}" for n in range(500, 600))

    def pair(name: str, original: Source | None = None, **duplicate_columns) -> Source:
        original = original or _original(db, alice, next(links))
        cases[name] = _duplicate(original, bob, **duplicate_columns)
        return original

    pair("uncited")
    pair("differs", title="Bob's reading")
    pair("withheld", _original(db, alice, next(links), hidden_at=_START))
    pair("deleted", _original(db, alice, next(links), deleted_at=_START))
    pair("private", _original(db, alice, next(links), is_standalone=False))
    head = _original(db, alice, next(links), version_no=2)
    superseded = _original(db, alice, next(links), is_standalone=False, head_id=head.id)
    pair("superseded", superseded)
    pair("osa", osa_id=uuid.uuid4())
    pair("graphic", is_graphic=True)
    pair("reported")
    proof_url = _stored_url(b"own copy")
    pair("proof", url=proof_url)
    versioned = pair("earlier")
    earlier = _original(db, alice, next(links), is_standalone=False, head_id=versioned.id)
    roles = pair("roles")
    pair("versions", version_no=2)

    db.add_all(cases.values())
    for name, duplicate in cases.items():
        if name not in ("uncited", "earlier", "roles"):
            _cite(db, bob, duplicate)
    _cite(db, bob, cases["earlier"], earlier)
    make_event(
        db,
        author=bob,
        sources=[
            EventSource(role="direct", position=0, source=cases["roles"]),
            EventSource(role="context", position=1, source=roles),
        ],
    )
    db.add(ContentReport(source_id=cases["reported"].id, reason="other"))
    db.add(_row(bob, sha=fake_sha256(), head_id=cases["versions"].id))
    make_event(db, author=bob, proof=f'<p><img src="{proof_url}"></p>')
    db.commit()

    result = merge_owner_sources(db, bob.id, apply=True)

    reasons = {group.source_ids[0]: group.reason for group in result.duplicates_skipped}
    assert {name: reasons.get(duplicate.id) for name, duplicate in cases.items()} == {
        "uncited": SKIP_UNCITED,
        "differs": SKIP_DIFFERS,
        "withheld": SKIP_ORIGINAL_WITHHELD,
        "deleted": SKIP_ORIGINAL_DELETED,
        "private": SKIP_ORIGINAL_PRIVATE,
        "superseded": SKIP_ORIGINAL_SUPERSEDED,
        "osa": SKIP_DUPLICATE_OSA_ID,
        "graphic": SKIP_GRAPHIC,
        "reported": SKIP_REPORTED,
        "proof": SKIP_PROOF,
        "earlier": SKIP_EARLIER_VERSION,
        "roles": SKIP_ROLES,
        "versions": SKIP_VERSIONS,
    }
    assert result.duplicates_cited == 0
    assert all(_exists(db, duplicate.id) for duplicate in cases.values())

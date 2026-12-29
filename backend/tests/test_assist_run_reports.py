"""Reports and takedowns of assist runs: a reader reports a run, an admin withholds or restores
it, and a withheld run answers 404 to every reader but an admin."""

from __future__ import annotations

import uuid

import pytest

from app.models.assist_run import AssistRun
from app.models.content_report import ContentReport
from tests._fixtures import audit_row, client, error_code
from tests.conftest import login_as
from tests.test_assist import _enable_assist


@pytest.fixture
def run(db, regular_user, monkeypatch) -> AssistRun:
    _enable_assist(monkeypatch)
    row = AssistRun(
        user_id=regular_user.id,
        mode="geolocate",
        status="succeeded",
        outcome="area",
        source_kind="link",
        source_url="https://example.com/post/1",
    )
    db.add(row)
    db.commit()
    return row


def _get(path: str, user=None):
    headers = login_as(client, user) if user is not None else {}
    resp = client.get(f"/api/v1{path}", headers=headers)
    client.cookies.clear()
    return resp


def _report(run: AssistRun, reason: str = "privacy"):
    payload: dict[str, object] = {"kind": "assist_run", "target_id": str(run.id), "reason": reason}
    if reason != "graphic_not_flagged":
        payload.update(
            {
                "details": "This assist run exposes private information.",
                "reporter_name": "Jane Doe",
                "reporter_email": "jane@example.org",
                "good_faith_confirmed": True,
            }
        )
    resp = client.post("/api/v1/reports", json=payload)
    client.cookies.clear()
    return resp


def _resolve(report_id: str, admin, resolution: str):
    resp = client.post(
        f"/api/v1/admin/reports/{report_id}/resolve",
        json={"resolution": resolution},
        headers=login_as(client, admin),
    )
    client.cookies.clear()
    return resp


def _moderate(run: AssistRun, user, *, hidden: bool):
    resp = client.patch(
        f"/api/v1/admin/assist-runs/{run.id}/moderation",
        json={"hidden": hidden},
        headers=login_as(client, user),
    )
    client.cookies.clear()
    return resp


def test_a_reader_reports_a_run_and_the_queue_names_it(run, regular_user, admin_user):
    filed = _report(run)
    assert filed.status_code == 201, filed.text

    queue = _get("/admin/reports", admin_user)
    assert queue.status_code == 200, queue.text
    row = next(item for item in queue.json()["items"] if item["id"] == filed.json()["id"])
    assert row["event"] is None
    assert row["assist_run"] == {
        "id": str(run.id),
        "title": None,
        "mode": "geolocate",
        "source_url": "https://example.com/post/1",
        "author": {
            "id": str(regular_user.id),
            "username": regular_user.username,
            "avatar_url": None,
        },
    }


def test_a_report_of_an_unknown_run_is_refused(run):
    missing = client.post(
        "/api/v1/reports",
        json={
            "kind": "assist_run",
            "target_id": str(uuid.uuid4()),
            "reason": "other",
            "details": "Reporting an assist run that does not exist.",
            "reporter_name": "Jane Doe",
            "reporter_email": "jane@example.org",
            "good_faith_confirmed": True,
        },
    )
    assert missing.status_code == 404
    assert error_code(missing) == "assist_run_not_found"


def test_the_hidden_verdict_withholds_the_run_from_every_reader_but_an_admin(
    db, run, regular_user, second_user, admin_user
):
    report_id = _report(run).json()["id"]
    resolved = _resolve(report_id, admin_user, "hidden")
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["resolution"] == "hidden"
    assert audit_row(db, admin_user, "assist_run_hidden").target == {"assist_run_id": str(run.id)}

    for reader in (None, regular_user, second_user):
        read = _get(f"/assist/runs/{run.id}", reader)
        assert read.status_code == 404
        assert error_code(read) == "assist_run_not_found"
        listed = _get(f"/assist/runs?author={regular_user.username}", reader)
        assert listed.json() == []
        assert _get(f"/assist/runs/{run.id}/osa", reader).status_code == 404

    as_admin = _get(f"/assist/runs/{run.id}", admin_user)
    assert as_admin.status_code == 200
    assert as_admin.json()["hidden_at"] is not None
    assert [item["id"] for item in _get("/assist/runs", admin_user).json()] == [str(run.id)]

    # The author neither retries a withheld run nor creates its draft.
    headers = login_as(client, regular_user)
    retry = client.post(
        "/api/v1/assist/runs",
        json={"mode": "geolocate", "retry_from_run_id": str(run.id)},
        headers=headers,
    )
    assert retry.status_code == 422
    assert error_code(retry) == "assist_invalid_input"
    draft = client.post(f"/api/v1/assist/runs/{run.id}/draft", headers=headers)
    assert draft.status_code == 404
    client.cookies.clear()

    # A withheld run takes no new report.
    assert _report(run).status_code == 404


def test_an_admin_withholds_and_restores_a_run(db, run, second_user, admin_user):
    assert _moderate(run, second_user, hidden=True).status_code == 403

    withheld = _moderate(run, admin_user, hidden=True)
    assert withheld.status_code == 200, withheld.text
    assert withheld.json()["assist_run_id"] == str(run.id)
    assert withheld.json()["hidden_at"] is not None
    assert _get(f"/assist/runs/{run.id}").status_code == 404

    restored = _moderate(run, admin_user, hidden=False)
    assert restored.status_code == 200
    assert restored.json()["hidden_at"] is None
    assert audit_row(db, admin_user, "assist_run_restored") is not None
    read = _get(f"/assist/runs/{run.id}")
    assert read.status_code == 200
    assert read.json()["hidden_at"] is None

    missing = client.patch(
        f"/api/v1/admin/assist-runs/{uuid.uuid4()}/moderation",
        json={"hidden": True},
        headers=login_as(client, admin_user),
    )
    assert missing.status_code == 404
    assert error_code(missing) == "assist_run_not_found"


def test_a_run_report_takes_no_graphic_verdict_and_can_be_dismissed(db, run, admin_user):
    report_id = _report(run).json()["id"]

    refused = _resolve(report_id, admin_user, "marked_graphic")
    assert refused.status_code == 409
    assert error_code(refused) == "report_verdict_not_applicable"

    dismissed = _resolve(report_id, admin_user, "dismissed")
    assert dismissed.status_code == 200
    assert _get(f"/assist/runs/{run.id}").status_code == 200


def test_a_report_outlives_its_run(db, run, admin_user):
    report_id = _report(run).json()["id"]
    db.delete(run)
    db.commit()

    report = db.get(ContentReport, uuid.UUID(report_id))
    assert report.assist_run_id is None
    gone = _resolve(report_id, admin_user, "hidden")
    assert gone.status_code == 409
    assert error_code(gone) == "report_target_gone"
    assert _resolve(report_id, admin_user, "dismissed").status_code == 200

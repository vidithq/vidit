"""``services.invite_codes.invite_code_status``: which invite codes are usable.

The gate ``POST /auth/register`` and ``POST /auth/confirm-registration`` run on an invite code.
"""

import uuid
from datetime import UTC, datetime, timedelta

from app.models.invite_code import InviteCode
from app.services.invite_codes import invite_code_status


def test_fresh_code_is_active(fresh_invite):
    assert invite_code_status(fresh_invite) == "active"


def test_exhausted_code_status(db, fresh_invite, make_user):
    user = make_user()
    # Exhaustion is governed by ``used_at``, not by ``used_by_id``: the FK is
    # nulled when the redeemer's account is erased, the stamp is not.
    fresh_invite.used_by_id = user.id
    fresh_invite.used_at = datetime.now(UTC)
    db.commit()

    assert invite_code_status(fresh_invite) == "exhausted"


def test_revoked_code_status(db, fresh_invite):
    fresh_invite.revoked_at = datetime.now(UTC)
    db.commit()
    assert invite_code_status(fresh_invite) == "revoked"


def test_code_whose_redeemer_was_erased_stays_exhausted(db):
    """``used_by_id`` is nulled when the account is erased; the code stays spent."""
    code = f"test-erased-{uuid.uuid4().hex}"
    invite = InviteCode(code=code, used_by_id=None, used_at=datetime.now(UTC))
    db.add(invite)
    db.commit()
    try:
        assert invite_code_status(invite) == "exhausted"
    finally:
        db.delete(invite)
        db.commit()


def test_expired_code_status(db):
    code = f"test-expired-{uuid.uuid4().hex}"
    invite = InviteCode(code=code, expires_at=datetime.now(UTC) - timedelta(days=1))
    db.add(invite)
    db.commit()
    try:
        assert invite_code_status(invite) == "expired"
    finally:
        db.delete(invite)
        db.commit()

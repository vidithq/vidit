"""Authorization checks shared across routers.

Lives here, not in ``dependencies.py``: callers resolve the row themselves
(``SELECT ... FOR UPDATE``, joinedload sets), so the check only asserts on
already-resolved values.
"""

from __future__ import annotations

import uuid
from typing import Protocol

from app.errors import NotAuthorizedError
from app.models.user import User


class _HasOwnerId(Protocol):
    """Anything carrying a ``UUID | None`` ``owner_id``, duck-typed.

    Read-only property so both ``UUID`` and ``UUID | None`` satisfy it covariantly while
    still rejecting passing ``user.id`` as ``row``.
    """

    @property
    def owner_id(self) -> uuid.UUID | None: ...


def ensure_owner(row: _HasOwnerId, user: User) -> None:
    """Raise 403 if ``user`` does not own ``row``; no-op on a match.

    Soft-delete and 404 handling belong to the caller that fetched the row.
    """
    if row.owner_id != user.id:
        raise NotAuthorizedError("Not authorized")

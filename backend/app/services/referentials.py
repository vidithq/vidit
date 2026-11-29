"""Shared referential-picker queries and truncation logging for tags and conflicts."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy import Subquery, func
from sqlalchemy.orm import Session

from app.core.constants import REFERENTIAL_MAX_ROWS


def warn_if_truncated[T](rows: list[T], *, label: str, logger: logging.Logger) -> list[T]:
    """Log when a referential response lands on ``REFERENTIAL_MAX_ROWS``."""
    if len(rows) == REFERENTIAL_MAX_ROWS:
        logger.warning(
            "%s hit the %d-row referential ceiling; "
            "the response is truncated and the picker is missing options",
            label,
            REFERENTIAL_MAX_ROWS,
        )
    return rows


def own_then_platform_suggestions[T: Any](
    db: Session,
    *,
    model: type[T],
    uses: Subquery,
    fk_col: Any,
    user_id: uuid.UUID,
    limit: int,
) -> list[T]:
    """Return up to ``limit`` rows ranked by user's uses first, then platform-wide uses."""

    def most_used(row_limit: int, owner_id: uuid.UUID | None) -> list[T]:
        query = db.query(model).join(uses, fk_col == model.id)
        if owner_id is not None:
            query = query.filter(uses.c.owner_id == owner_id)
        return (
            query.group_by(model.id)
            .order_by(func.count().desc(), model.name)
            .limit(row_limit)
            .all()
        )

    own = most_used(limit, user_id)
    if len(own) >= limit:
        return own[:limit]
    taken = {row.id for row in own}
    platform = most_used(limit + len(own), None)
    fill = [row for row in platform if row.id not in taken]
    return own + fill[: limit - len(own)]

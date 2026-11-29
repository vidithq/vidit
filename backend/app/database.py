from datetime import UTC, datetime
from typing import Annotated, Any, get_args

from sqlalchemy import CheckConstraint, DateTime, create_engine, event
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, mapped_column, sessionmaker

from app.config import settings

# How long an API statement waits on another transaction's lock before Postgres
# cancels it (applied by ``bound_lock_waits``).
LOCK_TIMEOUT_MS = 5000

engine = create_engine(
    settings.database_url,
    pool_size=20,
    max_overflow=30,
    pool_pre_ping=True,
    pool_recycle=3600,
    # Errors omit bound parameters (hashes, emails) so they stay out of logs and Sentry.
    hide_parameters=True,
)
SessionLocal = sessionmaker(bind=engine)


class Base(DeclarativeBase):
    type_annotation_map = {datetime: DateTime(timezone=True)}


def _utcnow() -> datetime:
    return datetime.now(UTC)


CreatedAt = Annotated[datetime, mapped_column(default=_utcnow)]
UpdatedAt = Annotated[datetime, mapped_column(default=_utcnow, onupdate=_utcnow)]


def literal_in(column: str, values: Any) -> str:
    members = ", ".join(f"'{v}'" for v in get_args(values))
    return f"{column} IN ({members})"


def literal_check(
    column: str, values: Any, name: str, *, nullable: bool = False
) -> CheckConstraint:
    """A CHECK pinning ``column`` to the members of the ``Literal`` ``values``, so the model's
    constraint follows the type. ``nullable`` also admits NULL. The migration that creates the
    constraint still changes by hand with the type."""
    allowed = literal_in(column, values)
    return CheckConstraint(f"{column} IS NULL OR {allowed}" if nullable else allowed, name=name)


def bound_lock_waits() -> None:
    """Start every connection ``engine`` opens with ``lock_timeout`` at ``LOCK_TIMEOUT_MS``.

    Only the API calls it (``main.py``, at import): a request queued on a lock
    holds a threadpool worker. Scheduler services share the engine and wait.
    The setting rides in the startup ``options`` because a ``SET`` in a
    ``connect`` listener would be undone by psycopg2's implicit transaction and
    the pool's reset rollback. Earlier pooled connections are dropped.
    """
    event.listen(engine, "do_connect", _add_lock_timeout)
    engine.dispose()


def _add_lock_timeout(_dialect: Any, _conn_rec: Any, _cargs: Any, cparams: dict[str, Any]) -> None:
    options = cparams.get("options", "")
    cparams["options"] = f"{options} -c lock_timeout={LOCK_TIMEOUT_MS}".strip()


def integrity_error_constraint(exc: IntegrityError, candidates: tuple[str, ...] = ()) -> str | None:
    """Best-effort violated constraint name, or ``None`` if unknown.

    Reads psycopg's ``diag.constraint_name``, else scans the driver text
    only, never ``str(exc)`` (which embeds the INSERT SQL and can match another
    column's name).
    """
    orig = getattr(exc, "orig", None)
    diag = getattr(orig, "diag", None)
    name = getattr(diag, "constraint_name", None)
    if name:
        return str(name)
    driver_text = str(orig) if orig is not None else ""
    for candidate in candidates:
        if candidate in driver_text:
            return candidate
    return None

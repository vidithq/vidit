"""The Terms of Service of the instance and their acceptance (docs/api.md, Terms of Service)."""

from __future__ import annotations

from datetime import UTC, datetime
from functools import lru_cache

from sqlalchemy.orm import Session

from app.config import settings
from app.core.terms import TermsDocument
from app.errors import CodedError
from app.models.audit_log import ACTION_TERMS_ACCEPTED
from app.models.user import User
from app.services import audit
from app.services.osa.markdown import osa_markdown_to_html


class TermsOutdatedError(CodedError):
    code = "terms_outdated"
    status_code = 409


@lru_cache(maxsize=1)
def _html(document: TermsDocument) -> str:
    return osa_markdown_to_html(document.markdown)


def current_terms() -> tuple[str, str] | None:
    """The version and HTML in force, or ``None`` on an instance without terms."""
    document = settings.terms
    return None if document is None else (document.version, _html(document))


def check_version(version: str | None) -> None:
    """Refuse an acceptance of anything but the version in force."""
    document = settings.terms
    if document is not None and version != document.version:
        raise TermsOutdatedError("Read and accept the current Terms of Service.")


def record_acceptance(db: Session, user: User, *, version: str, accepted_at: datetime) -> None:
    """Stamp the account and keep one audit row per accepted version. Caller commits."""
    user.terms_version = version
    user.terms_accepted_at = accepted_at
    audit.log_event(db, action=ACTION_TERMS_ACCEPTED, actor_id=user.id, target={"version": version})


def accept(db: Session, user: User, *, version: str) -> User:
    check_version(version)
    if user.needs_terms_acceptance:
        record_acceptance(db, user, version=version, accepted_at=datetime.now(UTC))
        db.commit()
        db.refresh(user)
    return user

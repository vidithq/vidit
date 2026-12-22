from fastapi import APIRouter, Request

from app.dependencies import DB, CurrentUser
from app.models.user import User
from app.ratelimit import limiter, session_or_ip_key
from app.schemas.terms import TermsAcceptanceCreate, TermsRead
from app.schemas.user import UserRead
from app.services import terms

router = APIRouter()


@router.get("", response_model=TermsRead | None)
@limiter.limit("60/minute")
def get_terms(request: Request) -> TermsRead | None:
    """The Terms of Service in force, or `null` on an instance without terms."""
    current = terms.current_terms()
    return None if current is None else TermsRead(version=current[0], html=current[1])


@router.post("/acceptance", response_model=UserRead)
@limiter.limit("30/hour", key_func=session_or_ip_key)
def accept_terms(
    request: Request, body: TermsAcceptanceCreate, db: DB, current_user: CurrentUser
) -> User:
    """Accept the version of the Terms of Service in force."""
    return terms.accept(db, current_user, version=body.version)

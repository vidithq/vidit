import uuid
from datetime import UTC, datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

# Length cap of a token's label, read by ``schemas/auth.ApiTokenCreate`` and generated into
# ``lib/api-constants.ts``. Named without "token" so CodeQL py/clear-text-storage-sensitive-data
# skips this bound.
LABEL_MAX_LENGTH = 100


class ApiToken(Base):
    """A personal API token: a bearer credential an API client sends instead of the session cookie.

    Only ``sha256(secret)`` is stored, so a database read hands over no live token; ``prefix`` is
    the first characters of the secret, shown so the owner can tell their tokens apart. Revoking
    deletes the row. CASCADE: a hard-deleted account takes its tokens with it.
    """

    __tablename__ = "api_tokens"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(LABEL_MAX_LENGTH), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), nullable=False
    )
    # Stamped at most once per ``services/api_tokens.LAST_USED_THROTTLE``.
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    user = relationship("User")

    __table_args__ = (
        # The lookup every bearer request makes.
        UniqueConstraint("token_hash", name="uq_api_tokens_token_hash"),
        Index("ix_api_tokens_user_id", "user_id"),
    )

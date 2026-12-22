from pydantic import BaseModel, ConfigDict, Field

from app.core.terms import VERSION_MAX_LENGTH


class TermsRead(BaseModel):
    version: str
    html: str


class TermsAcceptanceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str = Field(min_length=1, max_length=VERSION_MAX_LENGTH)

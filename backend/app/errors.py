"""The base of every business error the API answers with a typed ``{code, message}`` body."""

from typing import ClassVar


class CodedError(Exception):
    """A business error with a stable ``code`` and the HTTP status the API answers it with.

    ``main.coded_error_handler`` turns an uncaught one into the response. The attribute is
    ``status_code``, as on ``HTTPException``, so Sentry still captures a 5xx one. A class that
    sets ``code`` per raise lists every value it sets in ``instance_codes``.
    """

    code: str
    status_code: int
    instance_codes: ClassVar[tuple[str, ...]] = ()


def declared_codes(base: type[Exception]) -> set[str]:
    """Every code ``base`` and its subclasses declare, as a class ``code`` or in
    ``instance_codes``. Complete once every module that defines a subclass is imported."""
    codes: set[str] = set()
    pending = [base]
    while pending:
        cls = pending.pop()
        pending.extend(cls.__subclasses__())
        code = cls.__dict__.get("code")
        if isinstance(code, str):
            codes.add(code)
        if issubclass(cls, CodedError):
            codes.update(cls.instance_codes)
    return codes


class EvidenceIntakeError(CodedError):
    """A service's own domain errors subclass it, so a caller catches one base."""

    code: str = "evidence_intake_error"
    status_code = 400


class EventError(EvidenceIntakeError):
    code: str = "event_error"


class EventNotFoundError(EventError):
    """The targeted row is gone (hard- or soft-deleted)."""

    code = "event_not_found"
    status_code = 404


class NotAuthenticatedError(CodedError):
    code = "not_authenticated"
    status_code = 401


class NotAuthorizedError(CodedError):
    code = "not_authorized"
    status_code = 403


class OrganizationNotFoundError(CodedError):
    code = "organization_not_found"
    status_code = 404


class VersionNotFoundError(CodedError):
    code = "version_not_found"
    status_code = 404


class AssistNotConfiguredError(CodedError):
    code = "assist_not_configured"
    status_code = 503


class AssistAccessDeniedError(CodedError):
    code = "assist_access_denied"
    status_code = 403


class AssistQuotaExceededError(CodedError):
    code = "assist_quota_exceeded"
    status_code = 429


class AssistActiveRunExistsError(CodedError):
    code = "assist_active_run_exists"
    status_code = 409


class AssistRunNotFoundError(CodedError):
    code = "assist_run_not_found"
    status_code = 404


class AssistInvalidInputError(CodedError):
    code = "assist_invalid_input"
    status_code = 422


class AssistProviderError(CodedError):
    code = "assist_provider_error"
    status_code = 502


class AssistResultUnavailableError(CodedError):
    code = "assist_result_unavailable"
    status_code = 409

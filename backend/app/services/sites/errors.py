"""Domain errors for sites, contours, sources, and site links."""

from __future__ import annotations

from app.errors import CodedError


class SiteNotFoundError(CodedError):
    code = "site_not_found"
    status_code = 404


class NotSiteOwnerError(CodedError):
    code = "not_site_owner"
    status_code = 403


class NotSourceAuthorError(CodedError):
    code = "not_source_author"
    status_code = 403


class SourceCarriesContourError(CodedError):
    code = "source_carries_contour"
    status_code = 409


class SiteContourRequiredError(CodedError):
    code = "site_contour_required"
    status_code = 409


class SiteVersionNotFoundError(CodedError):
    code = "site_version_not_found"
    status_code = 404


class NotEventOwnerError(CodedError):
    code = "not_event_owner"
    status_code = 403


class InvalidZoneError(CodedError):
    """A vertex is out of range, or the polygon is not valid (self-crossing, no area)."""

    code = "invalid_zone"
    status_code = 400


class ZoneTooLargeError(CodedError):
    code = "zone_too_large"
    status_code = 400


class ZoneTooWideError(CodedError):
    code = "zone_too_wide"
    status_code = 400


class EventNotLinkableError(CodedError):
    code = "event_not_linkable"
    status_code = 409


class SiteSourceNotFoundError(CodedError):
    code = "site_source_not_found"
    status_code = 404


class ImageryNotReopenableError(CodedError):
    code = "imagery_not_reopenable"
    status_code = 400

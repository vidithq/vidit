"""Pure URL and host normalisation helpers shared across layers."""

from __future__ import annotations

from urllib.parse import urlparse

# The hosts of one platform, canonical first. Bare hosts: ``normalised_host`` folds ``www.``.
PLATFORM_HOSTS: dict[str, tuple[str, ...]] = {
    "x": ("x.com", "twitter.com", "mobile.twitter.com"),
    "bluesky": ("bsky.app",),
    "youtube": ("youtube.com", "m.youtube.com", "youtu.be"),
    "telegram": ("t.me", "telegram.me"),
    "tiktok": ("tiktok.com", "m.tiktok.com", "vm.tiktok.com", "vt.tiktok.com"),
    "github": ("github.com",),
}

_CANONICAL_HOST = {alias: hosts[0] for hosts in PLATFORM_HOSTS.values() for alias in hosts}


def host_matches(host: str, base: str) -> bool:
    """Whether ``host`` is ``base`` or a subdomain of it (dot-boundary, not substring)."""
    return host == base or host.endswith("." + base)


def safe_link_href(value: str) -> str | None:
    """The value if it is an ``http(s)://`` URL with a host, else ``None``.

    Mirrored by ``isSafeLinkHref`` (`lib/proofHtml.ts`).
    """
    try:
        parsed = urlparse(value)
    except ValueError:
        return None
    if parsed.scheme.lower() not in {"http", "https"}:
        return None
    if not parsed.hostname:
        return None
    return value


def normalised_host(value: str) -> str | None:
    """The comparable host of a stored link: lower case, no leading ``www.``."""
    try:
        parsed = urlparse(value)
    except ValueError:
        return None
    return (parsed.hostname or "").lower().removeprefix("www.") or None


def platform_host(value: str) -> str | None:
    """:func:`normalised_host`, with an alias in :data:`PLATFORM_HOSTS` folded onto
    its platform's canonical host."""
    host = normalised_host(value)
    return _CANONICAL_HOST.get(host, host) if host else None

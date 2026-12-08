"""Application rate limiter and client/account bucket key extractors."""

from __future__ import annotations

import hashlib
import ipaddress

from fastapi import Request
from slowapi import Limiter

from app.config import settings
from app.services import api_tokens
from app.services.auth_cookies import SESSION_COOKIE, TOKEN_USER_ID_ATTR, extract_bearer_token
from app.services.security import decode_session_token


def _client_ip(request: Request) -> str | None:
    """Pick the most accurate client IP available, validated.

    When ``CLIENT_IP_HEADER`` is set, read that header first (for an edge proxy that overwrites
    ``X-Forwarded-For`` instead of appending to it). Name only a header the proxy overwrites on
    every request, or the client can pick its own bucket.

    Next, when ``TRUSTED_PROXY_HOPS`` is positive, take the entry ``TRUSTED_PROXY_HOPS`` from the
    right of ``X-Forwarded-For``: trusted proxies append the observed peer IP, while the client
    controls everything to the left. When ``TRUSTED_PROXY_HOPS`` is 0 (no reverse proxy in front),
    skip ``X-Forwarded-For`` and read ``request.client.host`` directly.

    Validated via ``ipaddress.ip_address`` so a hostile non-IP header value falls through to the
    next candidate instead of minting attacker-chosen bucket keys.
    """
    candidates: list[str] = []
    header_name = settings.client_ip_header.strip()
    if header_name:
        direct = request.headers.get(header_name)
        if direct:
            candidates.append(direct.strip())
    if settings.trusted_proxy_hops > 0:
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            entries = [e.strip() for e in forwarded.split(",") if e.strip()]
            if entries:
                index = max(-len(entries), -settings.trusted_proxy_hops)
                candidates.append(entries[index])
    client = getattr(request, "client", None)
    host = getattr(client, "host", None) if client else None
    if host:
        candidates.append(host)

    for candidate in candidates:
        try:
            return str(ipaddress.ip_address(candidate))
        except (ValueError, TypeError):
            continue
    return None


def rate_limit_key(request: Request) -> str:
    """Per-IP rate-limit key for ``slowapi.Limiter``."""
    ip = _client_ip(request)
    return ip if ip is not None else "rate-limit:no-client"


def session_or_ip_key(request: Request) -> str:
    """Key on the hashed session (never the raw JWT) so analysts behind one NAT don't collide."""
    cookie = request.cookies.get(SESSION_COOKIE)
    if cookie:
        return f"session:{hashlib.sha256(cookie.encode('utf-8')).hexdigest()[:16]}"
    return rate_limit_key(request)


# One limiter for the app: each `@limiter.limit(...)` keys its bucket by
# (endpoint, client IP), and `enabled` governs every limit from one place. No
# `SlowAPIMiddleware`: limits come only from the decorators, caught by the
# `RateLimitExceeded` handler in `main`.
limiter = Limiter(key_func=rate_limit_key, enabled=settings.rate_limit_enabled)


# ── Per-user read quota ────────────────────────────────────────────────────
# The per-IP limits don't bound one account: a scraper rotating IPs gets a
# fresh bucket per address. This limit is one bucket per `User.id` shared by
# the whole read surface, stacked on the per-endpoint IP limits (which keep
# governing anonymous traffic).
AUTHENTICATED_READ_LIMIT = "1000/hour"

# slowapi keys a bucket by (scope, key) and scopes by request path by default,
# giving every URL its own allowance. A named scope pools them into one budget.
# Public because the 429 handler in `main` reads it to tell this hour-long
# lockout from a per-minute throttle.
AUTHENTICATED_READ_SCOPE = "authenticated-read"

# Bucket for requests with no valid session. It never accrues (see
# ``_authenticated_read_cost``); it is a non-empty constant because slowapi
# skips (and logs an error for) an empty key.
_ANONYMOUS_READ_KEY = "authenticated-read:anonymous"

# Request-scoped memo of the decoded id.
_CACHE_ATTR = "_read_quota_user_id"


def _session_user_id(request: Request) -> str | None:
    """The ``User.id`` the session cookie or the API token claims, or ``None``.

    A cookie is signature-verified and answered from the JWT alone; an allowlisted API token reuses
    ``request.state._api_token_user_id`` populated by ``enforce_api_token_allowlist`` when present,
    avoiding a second digest lookup, and falls back to looking up the token by digest otherwise.
    Cached on ``request.state`` for the key and cost functions.
    """
    if not hasattr(request.state, _CACHE_ATTR):
        token_user_id = getattr(request.state, TOKEN_USER_ID_ATTR, None)
        claimed: object = None
        if token_user_id is not None:
            claimed = str(token_user_id)
        else:
            cookie = request.cookies.get(SESSION_COOKIE)
            if cookie:
                payload = decode_session_token(cookie)
                claimed = payload.get("sub") if payload else None
            elif token := extract_bearer_token(request.headers.get("Authorization")):
                claimed = api_tokens.user_id_of(token)
        setattr(request.state, _CACHE_ATTR, claimed if isinstance(claimed, str) else None)
    user_id: str | None = getattr(request.state, _CACHE_ATTR)
    return user_id


def authenticated_read_key(request: Request) -> str:
    """Bucket key for the per-user read quota: the account, never the IP."""
    user_id = _session_user_id(request)
    return f"user:{user_id}" if user_id is not None else _ANONYMOUS_READ_KEY


def _authenticated_read_cost(request: Request) -> int:
    """1 for an authenticated caller, 0 for an anonymous one.

    slowapi calls ``exempt_when`` with no request, so ``cost`` is the
    request-aware hook: a cost-0 hit leaves the bucket untouched, excusing
    anonymous traffic from the quota while keeping its per-IP limits.
    """
    return 1 if _session_user_id(request) is not None else 0


# Stack this ABOVE the endpoint's own `@limiter.limit(...)`, never below.
# slowapi evaluates limits in registration order (bottom decorator first) and
# stops at the first failure. With the quota underneath, a request the per-IP
# limit is about to reject has already charged the account's hourly budget;
# above, per-endpoint rejections cost the account nothing.
authenticated_read_quota = limiter.shared_limit(
    AUTHENTICATED_READ_LIMIT,
    scope=AUTHENTICATED_READ_SCOPE,
    key_func=authenticated_read_key,
    cost=_authenticated_read_cost,
)

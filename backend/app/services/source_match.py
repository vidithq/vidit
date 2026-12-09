"""Shared same-owner source matching and canonical URL prefiltering.

Used by X ingestion (``services/detection.py``) and OSA import (``services/osa/importing.py``)
so both paths reuse an analyst's live, unhidden, non-site source heads instead of creating
duplicates. Also provides the canonical URL SQL predicate shared with ``POST /sources/probe``
and duplicate-source ingestion warnings.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Sequence
from typing import Any

from sqlalchemy import ColumnElement, and_, case, or_
from sqlalchemy.orm import Session, selectinload

from app.models.media import Media
from app.models.source import Source, SourceLink
from app.services.source_archive import _normalised_target

# Cap the number of URL predicates folded into a single SQL OR clause.
_MAX_URL_PREDICATES = 20


def normalised_urls(urls: Sequence[str]) -> list[tuple[str, str, str]]:
    """Deduplicated ``(host, path, query)`` tuples for ``urls`` in input order."""
    seen: set[tuple[str, str, str]] = set()
    result: list[tuple[str, str, str]] = []
    for raw in urls:
        norm = _normalised_target(raw.strip())
        if norm is not None and norm not in seen:
            seen.add(norm)
            result.append(norm)
    return result


def url_candidate_predicate(norm: tuple[str, str, str]) -> ColumnElement[bool]:
    """SQL prefilter for ``SourceLink.url`` matching ``norm`` from ``_normalised_target``.

    Every link whose ``_normalised_target`` equals ``norm`` satisfies this predicate, because
    ``_normalised_target`` lowercases the host without changing the path or query substrings.
    Callers still verify exact ``_normalised_target`` equality in Python.
    """
    host, path, query = norm
    clauses: list[ColumnElement[bool]] = [SourceLink.url.icontains(host, autoescape=True)]
    if path:
        clauses.append(SourceLink.url.contains(path, autoescape=True))
    if query:
        clauses.append(SourceLink.url.contains(query, autoescape=True))
    return and_(*clauses)


def _has_distinct_media(sources: Sequence[Source]) -> bool:
    """True when at least two media-bearing heads hold disjoint file digests."""
    seen_groups: list[set[str]] = []
    for src in sources:
        if src.media is None:
            continue
        digests = {src.media.sha256.lower()}
        if src.media.original_sha256:
            digests.add(src.media.original_sha256.lower())
        if seen_groups and all(not (digests & group) for group in seen_groups):
            return True
        seen_groups.append(digests)
    return False


def match_owner_source(
    db: Session,
    *,
    owner_id: uuid.UUID,
    sha256s: Sequence[str] = (),
    urls: Sequence[str] = (),
    has_media: bool = False,
    exclude_ids: Collection[uuid.UUID] = (),
    load_relations: Sequence[Any] = (),
) -> Source | None:
    """Find the best live, unhidden, non-site head ``owner_id`` owns for an ingested candidate.

    Ranking prefers ``v1+`` heads (``version_no >= 1``) over ``v0`` drafts, then oldest
    (``created_at ASC, id ASC``).

    When the candidate carries media (``sha256s`` non-empty or ``has_media=True``), matches
    exclusively on ``Media.sha256`` or ``Media.original_sha256`` and never falls back to URL
    matching. When the candidate carries no media, matches on normalized canonical URL
    (``source_archive._normalised_target``) unless multiple owner heads share that URL with
    distinct media files, in which case the match is ambiguous and returns ``None``.
    """
    clean_hashes = list(dict.fromkeys(h.strip().lower() for h in sha256s if h and h.strip()))
    owner_scope: list[ColumnElement[bool]] = [
        Source.owner_id == owner_id,
        Source.site_id.is_(None),
        Source.head_id.is_(None),
        Source.deleted_at.is_(None),
        Source.hidden_at.is_(None),
    ]
    rank_order = (
        case((Source.version_no >= 1, 0), else_=1).asc(),
        Source.created_at.asc(),
        Source.id.asc(),
    )

    if clean_hashes or has_media:
        if not clean_hashes:
            return None
        criteria = [
            *owner_scope,
            or_(
                Media.sha256.in_(clean_hashes),
                Media.original_sha256.in_(clean_hashes),
            ),
        ]
        if exclude_ids:
            criteria.append(Source.id.not_in(list(exclude_ids)))
        query = db.query(Source).join(Media, Media.source_id == Source.id).filter(*criteria)
        if load_relations:
            query = query.options(*load_relations)
        else:
            query = query.options(selectinload(Source.links), selectinload(Source.media))
        return query.order_by(*rank_order).first()

    norms = normalised_urls(urls)
    if not norms:
        return None
    target_set = set(norms)
    predicates = [url_candidate_predicate(norm) for norm in norms[:_MAX_URL_PREDICATES]]
    options = load_relations or (selectinload(Source.links), selectinload(Source.media))
    candidates = (
        db.query(Source)
        .options(*options)
        .filter(*owner_scope, Source.links.any(or_(*predicates)))
        .order_by(*rank_order)
        .all()
    )
    exact = [
        src
        for src in candidates
        if any(_normalised_target(link.url) in target_set for link in src.links)
    ]
    if not exact or _has_distinct_media(exact):
        return None
    excluded = set(exclude_ids)
    return next((src for src in exact if src.id not in excluded), None)

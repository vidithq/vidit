"""One-shot historical seed of the conflicts referential from Wikidata.

Pulls every armed conflict started in or after ``SINCE_YEAR`` (types in
``TYPE_ALLOWLIST``; battles, military operations and coup attempts are excluded
as sub-conflict noise) and inserts the missing ones as ``origin='seed'``,
``is_ongoing=false`` rows. Idempotent and non-destructive: rows match by
``wikidata_id`` and existing rows are never modified.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

import httpx
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models.conflict import CONFLICT_NAME_MAX_LENGTH, Conflict

SPARQL_URL = "https://query.wikidata.org/sparql"
_HTTP_TIMEOUT_S = 120.0
_USER_AGENT = "vidit-conflict-seed/1.0 (https://vidit.app)"

SINCE_YEAR = 1914

# Wikidata P31 classes accepted as product-level conflicts. On the post-1914
# population this keeps ~700 to 850 items and drops the dominant noise classes
# (attempted coups, border incidents, protests, mutinies, war phases / theaters).
TYPE_ALLOWLIST = {
    "Q198": "war",
    "Q8465": "civil war",
    "Q350604": "armed conflict",
    "Q124734": "rebellion",
    "Q3119647": "insurgency",
    "Q103495": "world war",
    "Q864113": "proxy war",
    "Q1006311": "war of national liberation",
    "Q766875": "ethnic conflict",
    "Q2334719": "border conflict",
}

_QUERY_TEMPLATE = """
SELECT ?item ?label ?start ?end WHERE {{
  VALUES ?type {{ {types} }}
  ?item wdt:P31 ?type .
  ?item wdt:P580 ?start .
  FILTER(YEAR(?start) >= {since})
  OPTIONAL {{ ?item wdt:P582 ?end }}
  ?item rdfs:label ?label . FILTER(LANG(?label) = "en")
}}
"""


@dataclass(frozen=True)
class ConflictSeedResult:
    fetched: int
    to_insert: list[dict[str, Any]]
    already_present: int
    skipped: list[str]
    inserted: int


def fetch_rows(client: httpx.Client | None = None) -> list[dict[str, Any]]:
    """Query Wikidata and fold the bindings into one row per QID."""
    query = _QUERY_TEMPLATE.format(
        types=" ".join(f"wd:{qid}" for qid in TYPE_ALLOWLIST),
        since=SINCE_YEAR,
    )

    def year(value: str | None) -> int | None:
        # A Wikidata "unknown value" is a blank-node URI, not a date; anything
        # not starting with a 4-digit year is treated as absent.
        if value is None or not value[:4].isdigit():
            return None
        return int(value[:4])

    def run(c: httpx.Client) -> list[dict[str, Any]]:
        resp = c.get(SPARQL_URL, params={"query": query, "format": "json"})
        resp.raise_for_status()
        bindings = resp.json()["results"]["bindings"]
        by_qid: dict[str, dict[str, Any]] = {}
        for b in bindings:
            qid = b["item"]["value"].rsplit("/", 1)[1]
            start_year = year(b["start"]["value"])
            if start_year is None:
                continue
            row: dict[str, Any] = {
                "wikidata_id": qid,
                "name": b["label"]["value"].strip(),
                "start_year": start_year,
                "end_year": year(b.get("end", {}).get("value")),
            }
            # Keep the earliest start and latest end so duplicate bindings collapse stably.
            prev = by_qid.get(qid)
            if prev is not None:
                row["start_year"] = min(row["start_year"], prev["start_year"])
                if row["end_year"] is not None and prev["end_year"] is not None:
                    row["end_year"] = max(row["end_year"], prev["end_year"])
                elif prev["end_year"] is None:
                    row["end_year"] = None
                row["name"] = prev["name"]
            by_qid[qid] = row
        return sorted(by_qid.values(), key=lambda r: (r["start_year"], r["name"]))

    if client is None:
        with httpx.Client(timeout=_HTTP_TIMEOUT_S, headers={"User-Agent": _USER_AGENT}) as own:
            return run(own)
    return run(client)


def seed_conflicts(
    db: Session, *, dry_run: bool = False, client: httpx.Client | None = None
) -> ConflictSeedResult:
    """Fetch Wikidata conflicts since ``SINCE_YEAR`` and insert missing rows."""
    rows = fetch_rows(client=client)
    existing_qids = {
        q for (q,) in db.query(Conflict.wikidata_id).filter(Conflict.wikidata_id.isnot(None))
    }
    taken_names = {n for (n,) in db.query(Conflict.name)}

    to_insert: list[dict[str, Any]] = []
    skipped: list[str] = []
    for row in rows:
        if row["wikidata_id"] in existing_qids:
            continue
        name = str(row["name"])[:CONFLICT_NAME_MAX_LENGTH]
        if name in taken_names:
            suffix = f" ({row['start_year']})"
            name = f"{name[: CONFLICT_NAME_MAX_LENGTH - len(suffix)]}{suffix}"
        if name in taken_names:
            skipped.append(f"{row['wikidata_id']} {row['name']!r}: name collision")
            continue
        taken_names.add(name)
        # ``conflicts.id`` has no server default, so the Core insert passes it.
        to_insert.append(
            {**row, "id": uuid.uuid4(), "name": name, "is_ongoing": False, "origin": "seed"}
        )

    inserted = 0
    if not dry_run and to_insert:
        db.execute(
            pg_insert(Conflict)
            .values(to_insert)
            .on_conflict_do_nothing(index_elements=["wikidata_id"])
        )
        db.commit()
        inserted = len(to_insert)

    return ConflictSeedResult(
        fetched=len(rows),
        to_insert=to_insert,
        already_present=len(existing_qids),
        skipped=skipped,
        inserted=inserted,
    )

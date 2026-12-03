"""Merge the identical sources of each owner (the sources that hold the same content) onto one
row, and turn each duplicate that holds the content of its original into a citation of it.

Reports by default and writes nothing; ``--apply`` writes. Each owner runs in one transaction
(``services/source_merge``), so a second run finds nothing to merge and no duplicate to turn.
    uv run python scripts/merge_duplicate_sources.py
    uv run python scripts/merge_duplicate_sources.py --apply
"""

import argparse
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).parent.parent))

from app.database import SessionLocal, engine
from app.observability import configure_logging
from app.schema_gate import wait_for_schema_head
from app.services.source_merge import merge_owner_sources, owners_with_candidates


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="write; without it, only report")
    args = parser.parse_args()
    configure_logging()
    wait_for_schema_head(engine)

    db = SessionLocal()
    results = []
    failed: list[str] = []
    try:
        for owner_id in owners_with_candidates(db):
            # One owner's failure rolls back that owner alone; the run goes on and reports it.
            try:
                results.append(merge_owner_sources(db, owner_id, apply=args.apply))
            except Exception as exc:
                failed.append(f"  failed, owner {owner_id}: {exc!r}")
    finally:
        db.close()

    skipped: dict[str, int] = {}
    skipped_duplicates: dict[str, int] = {}
    for result in results:
        for group in result.skipped:
            skipped[group.reason] = skipped.get(group.reason, 0) + 1
            print(f"  skipped, owner {result.owner_id}: {group.reason}: {group.source_ids}")
        for pair in result.duplicates_skipped:
            skipped_duplicates[pair.reason] = skipped_duplicates.get(pair.reason, 0) + 1
            print(f"  duplicate kept, owner {result.owner_id}: {pair.reason}: {pair.source_ids}")
        if result.apart_by_digest or result.apart_by_url:
            print(
                f"  left apart, owner {result.owner_id}: {result.apart_by_digest} sharing a "
                f"file, {result.apart_by_url} sharing a URL"
            )
    print(
        f"{'Merged' if args.apply else 'Would merge'}: "
        f"{sum(r.groups for r in results)} groups, "
        f"{sum(r.rows_merged for r in results)} rows merged, "
        f"{sum(r.citations_moved for r in results)} citations moved, "
        f"{sum(r.citations_dropped for r in results)} repeated citations dropped, "
        f"{sum(r.reports_moved for r in results)} reports moved, "
        f"{sum(r.duplicates_repointed for r in results)} duplicates repointed, "
        f"{sum(r.duplicates_cited for r in results)} duplicates turned into citations, "
        f"{sum(r.objects_freed for r in results)} objects freed."
    )
    for reason, count in sorted(skipped.items()):
        print(f"Skipped: {count} groups, {reason}.")
    for reason, count in sorted(skipped_duplicates.items()):
        print(f"Duplicates kept: {count}, {reason}.")
    if failed:
        print("\n".join(failed))
        sys.exit(f"Failed: {len(failed)} owners, left as they were.")


if __name__ == "__main__":
    main()

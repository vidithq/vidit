"""One-shot historical seed of the conflicts referential from Wikidata (``services/conflict_seed``)."""

import sys
from pathlib import Path

sys.path.append(str(Path(__file__).parent.parent))

from app.database import SessionLocal  # noqa: E402
from app.services.conflict_seed import SINCE_YEAR, seed_conflicts  # noqa: E402


def main() -> None:
    dry_run = "--dry-run" in sys.argv
    db = SessionLocal()
    try:
        result = seed_conflicts(db, dry_run=dry_run)
    finally:
        db.close()

    print(f"Wikidata returned {result.fetched} conflicts since {SINCE_YEAR}.")
    if dry_run:
        for row in result.to_insert:
            end = row["end_year"] or "is_ongoing"
            print(f"  + {row['wikidata_id']:<12} {row['start_year']}-{end}  {row['name']}")
    verb = "Would insert" if dry_run else "Inserted"
    print(f"{verb} {len(result.to_insert)} rows ({result.already_present} QIDs already present).")
    for reason in result.skipped:
        print(f"  skipped: {reason}")


if __name__ == "__main__":
    main()

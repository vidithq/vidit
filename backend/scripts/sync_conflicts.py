"""Run one pass of the Wikipedia ongoing-conflicts sync.

For a daily scheduler or by hand. Exits non-zero when the
page could not be fetched or no longer matches the expected structure, writing
nothing (``services/conflict_sync``).
    uv run python scripts/sync_conflicts.py
"""

import logging
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).parent.parent))

from app.database import SessionLocal, engine
from app.observability import configure_logging
from app.schema_gate import wait_for_schema_head
from app.services.conflict_sync import ConflictSyncError, sync_conflicts

logger = logging.getLogger(__name__)


def main() -> None:
    configure_logging()
    wait_for_schema_head(engine)

    db = SessionLocal()
    try:
        result = sync_conflicts(db)
    except ConflictSyncError as exc:
        logger.exception("Conflict sync aborted, nothing written")
        raise SystemExit(f"conflict sync aborted, nothing written: {exc}") from exc
    finally:
        db.close()

    print(
        f"Sync OK: {result.seen} on page, {result.created} created, "
        f"{result.renamed} renamed, {result.adopted} adopted, "
        f"{result.reactivated} reactivated, {result.deactivated} deactivated."
    )
    for reason in result.skipped:
        print(f"  skipped: {reason}")


if __name__ == "__main__":
    main()

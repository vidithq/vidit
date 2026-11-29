"""The import worker: drain the job queues, forever (``docs/engineering.md``, Scheduler services)."""

import os
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).parent.parent))

from app.database import engine  # noqa: E402
from app.observability import configure_logging, init_sentry  # noqa: E402
from app.schema_gate import wait_for_schema_head  # noqa: E402
from app.services.worker import run_worker  # noqa: E402


def main() -> None:
    configure_logging()
    init_sentry()
    wait_for_schema_head(engine)

    if os.environ.get("IMPORT_WORKER_ONCE"):
        handled = run_worker(once=True)
        print(
            f"Import worker pass OK: {handled} job(s) / mention(s) / notification email(s) handled."
        )
        return

    print("Import worker up; polling the queue.")
    run_worker(once=False)


if __name__ == "__main__":
    main()

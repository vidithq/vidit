"""rename collections to cases

Revision ID: a1c3e5f7b9d1
Revises: f8b0d2e4a6c8
Create Date: 2026-11-28 20:00:00.000000

Renames the ``collections`` and ``collection_events`` tables, their columns,
indexes and constraints, ``content_reports.collection_id``, and stored
``audit_log`` action names and target keys to ``case`` / ``cases``.
"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a1c3e5f7b9d1"
down_revision: str | None = "f8b0d2e4a6c8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_AUDIT_ACTIONS = {
    "collection_hidden": "case_hidden",
    "collection_restored": "case_restored",
    "collection_erased": "case_erased",
}
_AUDIT_KEY_ACTIONS = ("case_hidden", "case_restored", "case_erased", "report_resolved")


def _rename_action(old: str, new: str) -> None:
    op.execute(f"UPDATE audit_log SET action = '{new}' WHERE action = '{old}'")


def _rename_key(old: str, new: str, actions: tuple[str, ...]) -> None:
    action_list = ", ".join(f"'{action}'" for action in actions)
    op.execute(
        f"""
        UPDATE audit_log
        SET target = ((target::jsonb - '{old}')
            || jsonb_build_object('{new}', target::jsonb -> '{old}'))::json
        WHERE target IS NOT NULL
          AND json_typeof(target) = 'object'
          AND target::jsonb ? '{old}'
          AND action IN ({action_list})
        """
    )


def upgrade() -> None:
    op.rename_table("collections", "cases")
    op.rename_table("collection_events", "case_events")

    op.alter_column("case_events", "collection_id", new_column_name="case_id")
    op.alter_column("content_reports", "collection_id", new_column_name="case_id")

    op.execute("ALTER INDEX ix_collections_owner_created_at RENAME TO ix_cases_owner_created_at")
    op.execute("ALTER INDEX ix_collections_search_fts RENAME TO ix_cases_search_fts")
    op.execute("ALTER INDEX ix_collection_events_event_id RENAME TO ix_case_events_event_id")
    op.execute("ALTER INDEX ix_content_reports_collection_id RENAME TO ix_content_reports_case_id")

    op.execute("ALTER TABLE cases RENAME CONSTRAINT collections_pkey TO cases_pkey")
    op.execute(
        "ALTER TABLE cases RENAME CONSTRAINT collections_owner_id_fkey TO cases_owner_id_fkey"
    )
    op.execute(
        "ALTER TABLE case_events RENAME CONSTRAINT collection_events_pkey TO case_events_pkey"
    )
    op.execute(
        "ALTER TABLE case_events"
        " RENAME CONSTRAINT collection_events_collection_id_fkey TO case_events_case_id_fkey"
    )
    op.execute(
        "ALTER TABLE case_events"
        " RENAME CONSTRAINT collection_events_event_id_fkey TO case_events_event_id_fkey"
    )
    op.execute(
        "ALTER TABLE content_reports"
        " RENAME CONSTRAINT fk_content_reports_collection_id TO fk_content_reports_case_id"
    )

    op.drop_constraint("ck_content_reports_one_target", "content_reports", type_="check")
    op.create_check_constraint(
        "ck_content_reports_one_target",
        "content_reports",
        "num_nonnulls(event_id, case_id, site_id) <= 1",
    )

    for old, new in _AUDIT_ACTIONS.items():
        _rename_action(old, new)
    _rename_key("collection_id", "case_id", _AUDIT_KEY_ACTIONS)


def downgrade() -> None:
    _rename_key("case_id", "collection_id", _AUDIT_KEY_ACTIONS)
    for old, new in _AUDIT_ACTIONS.items():
        _rename_action(new, old)

    op.drop_constraint("ck_content_reports_one_target", "content_reports", type_="check")

    op.execute(
        "ALTER TABLE content_reports"
        " RENAME CONSTRAINT fk_content_reports_case_id TO fk_content_reports_collection_id"
    )
    op.execute(
        "ALTER TABLE case_events"
        " RENAME CONSTRAINT case_events_event_id_fkey TO collection_events_event_id_fkey"
    )
    op.execute(
        "ALTER TABLE case_events"
        " RENAME CONSTRAINT case_events_case_id_fkey TO collection_events_collection_id_fkey"
    )
    op.execute(
        "ALTER TABLE case_events RENAME CONSTRAINT case_events_pkey TO collection_events_pkey"
    )
    op.execute(
        "ALTER TABLE cases RENAME CONSTRAINT cases_owner_id_fkey TO collections_owner_id_fkey"
    )
    op.execute("ALTER TABLE cases RENAME CONSTRAINT cases_pkey TO collections_pkey")

    op.execute("ALTER INDEX ix_content_reports_case_id RENAME TO ix_content_reports_collection_id")
    op.execute("ALTER INDEX ix_case_events_event_id RENAME TO ix_collection_events_event_id")
    op.execute("ALTER INDEX ix_cases_search_fts RENAME TO ix_collections_search_fts")
    op.execute("ALTER INDEX ix_cases_owner_created_at RENAME TO ix_collections_owner_created_at")

    op.alter_column("content_reports", "case_id", new_column_name="collection_id")
    op.alter_column("case_events", "case_id", new_column_name="collection_id")

    op.create_check_constraint(
        "ck_content_reports_one_target",
        "content_reports",
        "num_nonnulls(event_id, collection_id, site_id) <= 1",
    )

    op.rename_table("case_events", "collection_events")
    op.rename_table("cases", "collections")

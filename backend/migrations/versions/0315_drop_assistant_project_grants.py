"""Drop the unused second sign-in design for AI assistants (0307).

0307 made six ``assistant_*`` tables for a separate, project-bound OAuth design.
Nothing in the application was ever connected to it: no route, worker or MCP
server wrote a row. Assistants sign in through the tables of 0288 (``oauth_*``),
which this migration does not touch.

0307 also put triggers on tables that ARE in use (``users``, ``projects``,
``project_members``, ``sso_configurations``, ``federated_identities``,
``settings_audit_log`` and ``auth_token_revocations``), so every change to a
role, a membership or a sign-in setting ran a function that looked for grants
nobody could have. Those go too. Audit rows are not touched.

**The upgrade looks before it drops.** If one of the six tables holds a row, it
stops with the table's name and the number of rows, and changes nothing. Only a
test installation that ran the design's own lab can get there.

Each table is let go in a short transaction of its own, because dropping a
trigger or a foreign key locks the live table it is on, and holding one while
waiting for the next could deadlock with a running application. Every step can
run again after an interruption.

The downgrade runs 0307's own upgrade, so it brings back exactly those objects,
empty.

Revision ID: 0315
Revises: 0314
"""
import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision = "0315"
down_revision = "0314"
branch_labels = None
depends_on = None

#: 0307's triggers on tables that stay: (table, trigger).
LIVE_TRIGGERS = (
    ("users", "retire_assistant_authority"),
    ("projects", "retire_assistant_authority"),
    ("project_members", "retire_assistant_authority"),
    ("project_members", "retire_assistant_delete"),
    ("settings_audit_log", "retire_assistant_reset"),
    ("auth_token_revocations", "retire_assistant_cutoff"),
    ("sso_configurations", "assistant_federation_change"),
    ("sso_configurations", "assistant_federation_delete"),
    ("federated_identities", "assistant_federation_change"),
    ("federated_identities", "assistant_federation_delete"),
)

#: A table before the ones it refers to. Its own triggers and indexes go with it.
TABLES = (
    "assistant_protocol_receipt",
    "assistant_disconnect",
    "assistant_oauth_grant",
    "assistant_consent",
    "assistant_consent_replay",
    "assistant_identity_link",
)

#: Only the triggers above and the tables' own used these.
FUNCTIONS = (
    "assistant_claim_transaction",
    "assistant_spend_once",
    "assistant_disconnect_event",
    "assistant_disconnect_transition",
    "assistant_binding_guard",
    "assistant_record_change",
    "assistant_retire_federation",
    "assistant_retire_authority",
)

SEQUENCE = "assistant_audit_fault"


def upgrade() -> None:
    if not op.get_context().as_sql:  # a generated script has no database to look at
        _refuse_if_used(op.get_bind())
    with op.get_context().autocommit_block():
        for table, trigger in LIVE_TRIGGERS:
            op.execute(f"DROP TRIGGER IF EXISTS {trigger} ON {table}")
        for table in TABLES:
            op.execute(f"DROP TABLE IF EXISTS {table}")
        for function in FUNCTIONS:
            op.execute(f"DROP FUNCTION IF EXISTS {function}()")
        op.execute(f"DROP SEQUENCE IF EXISTS {SEQUENCE}")


def _refuse_if_used(bind) -> None:
    used = []
    for table in TABLES:
        if bind.execute(sa.text("SELECT to_regclass(:name) IS NOT NULL"), {"name": table}).scalar():
            rows = bind.execute(sa.select(sa.func.count()).select_from(sa.table(table))).scalar()
            if rows:
                used.append(f"{table} ({rows})")
    if used:
        raise RuntimeError(
            f"0315 stopped, and nothing was dropped: these tables hold rows: {', '.join(used)}. "
            "TestLookup itself never writes to them. Copy what you want to keep, drop the tables "
            "yourself (DROP TABLE ... CASCADE), then upgrade again."
        )


def downgrade() -> None:
    path = Path(__file__).with_name("0307_assistant_project_grants.py")
    spec = importlib.util.spec_from_file_location("assistant_project_grants_0307", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.op = op
    module.upgrade()

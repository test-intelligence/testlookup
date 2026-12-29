"""The database can refuse a change to an audit record.

The audit tables and the saved versions are append-only in the application, but
the database itself accepted any UPDATE or DELETE: a repair done by hand, or a
fault in the application, could rewrite history without an error.

This adds one trigger function, ``audit_protection_check``, and two triggers on
each table of ``TABLES``. **All of them are created switched off**, so an upgrade
changes nothing. An administrator switches them on under Settings > Audit, or
with ``scripts/audit_protection.py`` (``services/audit_protection.py``).

Switched on, a table refuses TRUNCATE, every DELETE and every UPDATE, except:

* a DELETE by one of the application's own removals (the retention purge, a full
  project reset, the deletion of a test plan without results). Each names itself
  for its own transaction in the setting ``testlookup.audit_change``, and a table
  accepts only the ones in the first argument of its trigger;
* the database's own ``ON DELETE SET NULL``: an id may be emptied once the row it
  pointed to is gone. The names beside it stay;
* the label of a saved test case version, which is given once and never changed;
* migrations, which name themselves the same way (``migrations/env.py``).

The setting is a name and not a password: this stops mistakes and faults, not a
person who has the database's own credentials and means to get past it. Signed
checkpoints (0274) are what shows such a change afterwards.

Each table gets its triggers in a short transaction of its own, which waits for
open writes on that table; no row is read or rewritten.

Revision ID: 0314
Revises: 0313
"""
from alembic import op

revision = "0314"
down_revision = "0313"
branch_labels = None
depends_on = None

FUNCTION = "audit_protection_check"
ROW_TRIGGER = "audit_protection_row"
TRUNCATE_TRIGGER = "audit_protection_truncate"

#: (table, the removals it accepts, its rules for an UPDATE). A rule is
#: ``column>parent table`` for an id that ON DELETE SET NULL empties, or
#: ``column`` for one that is written once after the row was.
TABLES = (
    ("settings_audit_log", "", ("actor_id>users",)),
    ("access_audit_logs", "retention", ("actor_user_id>users", "target_user_id>users", "project_id>projects")),
    ("test_case_audit_logs", "retention", ("actor_id>users", "project_id>projects")),
    ("identity_events", "retention", ("user_id>users", "actor_id>users", "sso_config_id>sso_configurations")),
    ("test_signatures", "retention", ("signer_id>users", "project_id>projects")),
    ("audit_checkpoints", "", ()),
    ("audit_prunings", "", ()),
    ("test_case_versions", "project_reset", ("changed_by_id>users", "assignee_id>users", "label")),
    ("test_plan_versions", "project_reset,plan_deleted", ("changed_by_id>users", "assigned_to_id>users")),
    ("test_strategy_versions", "project_reset", ("changed_by_id>users",)),
)

CHECK = f"""
CREATE OR REPLACE FUNCTION {FUNCTION}() RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    purpose text := coalesce(current_setting('testlookup.audit_change', true), '');
    kept record;
    rule text;
    field text;
    parent text;
    was text;
    becomes text;
    accepted boolean;
BEGIN
    IF purpose = 'migration' THEN
        IF TG_OP = 'UPDATE' THEN RETURN NEW; END IF;
        IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
        RETURN NULL;
    END IF;

    IF TG_OP = 'DELETE' AND purpose <> '' AND purpose = ANY (string_to_array(TG_ARGV[0], ',')) THEN
        RETURN OLD;
    END IF;

    IF TG_OP = 'UPDATE' THEN
        -- Put back every change that is accepted; the row must then be the old one.
        kept := NEW;
        FOR i IN 1 .. TG_NARGS - 1 LOOP
            rule := TG_ARGV[i];
            field := split_part(rule, '>', 1);
            parent := split_part(rule, '>', 2);
            EXECUTE format('SELECT ($1).%I::text, ($2).%I::text', field, field) INTO was, becomes USING OLD, NEW;
            CONTINUE WHEN was IS NOT DISTINCT FROM becomes;
            IF parent = '' THEN
                accepted := was IS NULL;
            ELSIF becomes IS NULL THEN
                EXECUTE format('SELECT NOT EXISTS (SELECT FROM %I.%I WHERE id = $1::uuid)', TG_TABLE_SCHEMA, parent)
                    INTO accepted USING was;
            ELSE
                accepted := false;
            END IF;
            IF accepted THEN
                kept := jsonb_populate_record(kept, jsonb_build_object(field, was));
            END IF;
        END LOOP;
        -- *<> compares the stored rows, so it also works for a json column.
        IF NOT (kept *<> OLD) THEN RETURN NEW; END IF;
    END IF;

    RAISE EXCEPTION USING
        ERRCODE = 'insufficient_privilege',
        MESSAGE = format('%s on %I refused: TestLookup protects its audit records and saved versions', TG_OP, TG_TABLE_NAME),
        HINT = 'An administrator can turn the protection off under Settings > Audit. The change is recorded.';
END $$
"""


def _arguments(removals: str, rules: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in (removals, *rules))


def upgrade() -> None:
    # One short transaction per table. Holding the lock on one while waiting for
    # the next could deadlock with a running application, which writes several of
    # them in one transaction. Each step can run again after an interruption.
    with op.get_context().autocommit_block():
        op.execute(CHECK)
        for table, removals, rules in TABLES:
            op.execute(f"""
                DO $$ BEGIN
                    IF NOT EXISTS (
                        SELECT FROM pg_trigger WHERE tgrelid = '{table}'::regclass AND tgname = '{ROW_TRIGGER}'
                    ) THEN
                        CREATE TRIGGER {ROW_TRIGGER} BEFORE UPDATE OR DELETE ON {table}
                            FOR EACH ROW EXECUTE FUNCTION {FUNCTION}({_arguments(removals, rules)});
                        CREATE TRIGGER {TRUNCATE_TRIGGER} BEFORE TRUNCATE ON {table}
                            FOR EACH STATEMENT EXECUTE FUNCTION {FUNCTION}('');
                        ALTER TABLE {table} DISABLE TRIGGER {ROW_TRIGGER}, DISABLE TRIGGER {TRUNCATE_TRIGGER};
                    END IF;
                END $$
            """)


def downgrade() -> None:
    with op.get_context().autocommit_block():
        for table, _removals, _rules in TABLES:
            op.execute(f"""
                DO $$ BEGIN
                    DROP TRIGGER IF EXISTS {TRUNCATE_TRIGGER} ON {table};
                    DROP TRIGGER IF EXISTS {ROW_TRIGGER} ON {table};
                END $$
            """)
        op.execute(f"DROP FUNCTION IF EXISTS {FUNCTION}()")
    op.execute("DELETE FROM app_settings WHERE key = 'audit_protection'")

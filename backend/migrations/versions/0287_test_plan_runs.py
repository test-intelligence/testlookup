"""Test plan runs: a plan can be run many times and every result is kept, and their flag.

A plan item held one result. Recording another overwrote it: who ran the case
before, with what outcome and against which version, was left in the audit
trail alone, and a second round of the same plan had nowhere to go.

* ``test_plan_runs``: one row per run of a plan. Its number in the plan, its
  name, whether it is open or closed, the release and build it is for.
* ``test_plan_run_items``: one row per case in a run, at the version the run
  was started with. ``test_case_id`` is a plain column, not a foreign key: a
  finished run must not lose a member when a case row goes. ``status``,
  ``executed_by_id`` and ``executed_at`` are those of the item's newest result.
* ``test_plan_run_results``: one row per recorded result, numbered per item and
  never updated. ``audit_log_id`` names the audit row written with it (no
  foreign key: the audit trail is purged on its own clock), so the import of
  older results never brings one in twice.
* ``test_plan_run_step_results``: the outcome of single steps of a result.
* ``data_backfills``: one row per run of a data backfill or parity check, with
  its cursor and its report. A backfill that was stopped goes on from there.
* The flag ``test_plan_runs`` (scope: project): ON for a new install, OFF for
  an upgraded one (the fresh-install condition of 0201 / 0229). Off, the run
  routes answer 404 and the screens stay as they were. Results are written to
  both structures whatever the flag says.

Additive: five new tables and one flag row. No existing table changes. The
results recorded before this revision are brought in by the task
``backfill_test_plan_runs`` (UPGRADING.md), not here.

The downgrade drops the tables with the runs in them. The current result of
each plan item stays: ``test_plan_items`` keeps being written.

Revision ID: 0287
Revises: 0286
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0287"
down_revision = "0286"
branch_labels = None
depends_on = None

#: (key, description). Named ``_FLAGS`` so the feature-flag catalogue guard reads the key.
_FLAGS = (
    (
        "test_plan_runs",
        "Test plan runs: run a plan many times, keep every result, and record results step by step.",
    ),
)

# The fresh-install condition of 0201 / 0229: no user and no project exists.
FRESH_INSTALL = (
    "NOT EXISTS (SELECT 1 FROM users) AND NOT EXISTS (SELECT 1 FROM projects)"
)

INSERT_SQL = (
    "INSERT INTO feature_flags "
    "(id, key, description, enabled_global, rollout_percent, created_at, updated_at) "
    "SELECT gen_random_uuid(), :key, :description, (" + FRESH_INSTALL + "), "
    "100, now(), now() "
    "ON CONFLICT (key) DO NOTHING"
)

DELETE_SQL = (
    "DELETE FROM feature_flags WHERE key = :key AND description = :description "
    "AND created_at = updated_at AND enabled_projects IS NULL AND enabled_roles IS NULL "
    "AND rollout_percent = 100"
)

RESULTS = "('passed', 'failed', 'blocked', 'skipped')"
STATUSES = "('not_run', 'passed', 'failed', 'blocked', 'skipped')"


def _uuid() -> postgresql.UUID:
    return postgresql.UUID(as_uuid=True)


def _user(name: str) -> sa.Column:
    return sa.Column(name, _uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


def upgrade() -> None:
    op.create_table(
        "test_plan_runs",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column("project_id", _uuid(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("plan_id", _uuid(), sa.ForeignKey("test_plans.id", ondelete="CASCADE"), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("state", sa.String(16), nullable=False, server_default=sa.text("'open'")),
        # person: someone started it; result: the first result of a plan opened it; import: older results
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("plan_version", sa.Integer(), nullable=True),
        # the release it is for; the name stays when the release is deleted
        sa.Column("release_id", _uuid(), sa.ForeignKey("releases.id", ondelete="SET NULL"), nullable=True),
        sa.Column("release_name", sa.String(255), nullable=True),
        sa.Column("build", sa.String(200), nullable=True),
        _user("created_by_id"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        _user("closed_by_id"),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("plan_id", "number", name="uq_test_plan_runs_plan_number"),
        sa.CheckConstraint("state IN ('open', 'closed')", name="ck_test_plan_runs_state"),
        sa.CheckConstraint("source IN ('person', 'result', 'import')", name="ck_test_plan_runs_source"),
        sa.CheckConstraint("(state = 'closed') = (closed_at IS NOT NULL)", name="ck_test_plan_runs_closed_at"),
        sa.CheckConstraint("number >= 1", name="ck_test_plan_runs_number"),
    )
    # Every index below is on a table created in this revision (empty): plain builds are instant.
    op.create_index("ix_test_plan_runs_project_created", "test_plan_runs", ["project_id", "created_at"])
    op.create_table(
        "test_plan_run_items",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column("run_id", _uuid(), sa.ForeignKey("test_plan_runs.id", ondelete="CASCADE"), nullable=False),
        # NULL: the case was taken out of the plan since
        sa.Column("plan_item_id", _uuid(), sa.ForeignKey("test_plan_items.id", ondelete="SET NULL"), nullable=True),
        # deliberately no foreign key: see the module docstring
        sa.Column("test_case_id", _uuid(), nullable=False),
        sa.Column("case_version", sa.Integer(), nullable=False),
        # as that version read
        sa.Column("case_title", sa.String(500), nullable=False),
        sa.Column("suite_name", sa.String(500), nullable=True),
        sa.Column("order_index", sa.Integer(), nullable=False, server_default=sa.text("0")),
        # of the newest result
        sa.Column("status", sa.String(16), nullable=False, server_default=sa.text("'not_run'")),
        _user("executed_by_id"),
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("result_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.UniqueConstraint("run_id", "test_case_id", name="uq_test_plan_run_items_run_case"),
        sa.CheckConstraint("case_version >= 1", name="ck_test_plan_run_items_version"),
        sa.CheckConstraint(f"status IN {STATUSES}", name="ck_test_plan_run_items_status"),
        sa.CheckConstraint("(status = 'not_run') = (result_count = 0)", name="ck_test_plan_run_items_results"),
    )
    op.create_index("ix_test_plan_run_items_plan_item", "test_plan_run_items", ["plan_item_id"])
    op.create_index("ix_test_plan_run_items_case", "test_plan_run_items", ["test_case_id"])
    op.create_table(
        "test_plan_run_results",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column("run_item_id", _uuid(),
                  sa.ForeignKey("test_plan_run_items.id", ondelete="CASCADE"), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("duration_minutes", sa.Integer(), nullable=True),
        # the version it ran against; NULL: an imported result that did not record one
        sa.Column("case_version", sa.Integer(), nullable=True),
        _user("recorded_by_id"),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        # person: recorded here; import: brought in from before runs existed
        sa.Column("source", sa.String(16), nullable=False),
        # deliberately no foreign key: see the module docstring
        sa.Column("audit_log_id", _uuid(), nullable=True),
        sa.UniqueConstraint("run_item_id", "number", name="uq_test_plan_run_results_item_number"),
        sa.UniqueConstraint("audit_log_id", name="uq_test_plan_run_results_audit_log"),
        sa.CheckConstraint(f"status IN {RESULTS}", name="ck_test_plan_run_results_status"),
        sa.CheckConstraint("source IN ('person', 'import')", name="ck_test_plan_run_results_source"),
    )
    op.create_table(
        "test_plan_run_step_results",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column("result_id", _uuid(),
                  sa.ForeignKey("test_plan_run_results.id", ondelete="CASCADE"), nullable=False),
        sa.Column("step_number", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.UniqueConstraint("result_id", "step_number", name="uq_test_plan_run_step_results_step"),
        sa.CheckConstraint("step_number >= 1", name="ck_test_plan_run_step_results_number"),
        sa.CheckConstraint(f"status IN {RESULTS}", name="ck_test_plan_run_step_results_status"),
    )
    op.create_table(
        "data_backfills",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        # the last key it finished; the next run goes on after it
        sa.Column("cursor", sa.String(64), nullable=True),
        sa.Column("report", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("state IN ('running', 'finished', 'failed')", name="ck_data_backfills_state"),
    )
    op.create_index("ix_data_backfills_name_started", "data_backfills", ["name", "started_at"])
    for key, description in _FLAGS:
        op.execute(sa.text(INSERT_SQL).bindparams(key=key, description=description))


def downgrade() -> None:
    for key, description in _FLAGS:
        op.execute(sa.text(DELETE_SQL).bindparams(key=key, description=description))
    op.drop_index("ix_data_backfills_name_started", table_name="data_backfills")
    op.drop_table("data_backfills")
    op.drop_table("test_plan_run_step_results")
    op.drop_table("test_plan_run_results")
    op.drop_index("ix_test_plan_run_items_case", table_name="test_plan_run_items")
    op.drop_index("ix_test_plan_run_items_plan_item", table_name="test_plan_run_items")
    op.drop_table("test_plan_run_items")
    op.drop_index("ix_test_plan_runs_project_created", table_name="test_plan_runs")
    op.drop_table("test_plan_runs")

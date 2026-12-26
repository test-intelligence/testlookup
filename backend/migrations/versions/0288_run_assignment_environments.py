"""Test plan runs: who runs which case, and on which environment (TM-5 X5, X6).

* ``test_environments``: the environments a project runs its plans on, by name
  and type. A name is used once per project, whatever its capitals.
* ``test_plan_runs.environment_id`` / ``environment_name``: the one a run is
  for. The name stays on the run when the environment is deleted.
* ``test_plan_runs.matrix_id``: the same value on runs that were started
  together, one per environment. NULL for a run started alone.
* ``test_plan_run_items.assigned_to_id`` / ``assigned_by_id`` / ``assigned_at``:
  who is to run the case, who said so and when.

Additive: one new table and nullable columns, which read as "no environment"
and "nobody" on every existing run. Nothing is backfilled. The flag is 0287's
``test_plan_runs``.

The downgrade drops the environments and the assignments. Runs, results and
the audit trail of who was assigned stay.

Revision ID: 0288
Revises: 0287
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0288"
down_revision = "0287"
branch_labels = None
depends_on = None

ENVIRONMENTS = "test_environments"
RUNS = "test_plan_runs"
ITEMS = "test_plan_run_items"

#: (index, table, columns, condition). These tables exist since 0287, so the indexes are built concurrently.
INDEXES = (
    ("ix_test_plan_runs_environment", RUNS, ["environment_id"], "environment_id IS NOT NULL"),
    ("ix_test_plan_runs_matrix", RUNS, ["matrix_id"], "matrix_id IS NOT NULL"),
    ("ix_test_plan_run_items_assigned", ITEMS, ["assigned_to_id", "status"], "assigned_to_id IS NOT NULL"),
)


def _uuid() -> postgresql.UUID:
    return postgresql.UUID(as_uuid=True)


def _user(name: str) -> sa.Column:
    return sa.Column(name, _uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


def upgrade() -> None:
    op.create_table(
        ENVIRONMENTS,
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column("project_id", _uuid(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        # test_environment_vocab.TYPES
        sa.Column("type", sa.String(20), nullable=False),
        _user("created_by_id"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "type IN ('development', 'test', 'staging', 'production', 'browser', 'device', 'other')",
            name="ck_test_environments_type",
        ),
    )
    # A table created in this revision (empty): a plain build is instant.
    op.create_index(
        "uq_test_environments_project_name", ENVIRONMENTS, ["project_id", sa.text("lower(name)")], unique=True,
    )
    op.add_column(RUNS, sa.Column(
        "environment_id", _uuid(), sa.ForeignKey("test_environments.id", ondelete="SET NULL"), nullable=True,
    ))
    op.add_column(RUNS, sa.Column("environment_name", sa.String(100), nullable=True))
    op.add_column(RUNS, sa.Column("matrix_id", _uuid(), nullable=True))
    op.add_column(ITEMS, _user("assigned_to_id"))
    op.add_column(ITEMS, _user("assigned_by_id"))
    op.add_column(ITEMS, sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=True))
    with op.get_context().autocommit_block():
        for name, table, columns, condition in INDEXES:
            op.create_index(
                name, table, columns, postgresql_where=sa.text(condition),
                postgresql_concurrently=True, if_not_exists=True,
            )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        for name, table, _columns, _condition in reversed(INDEXES):
            op.drop_index(name, table_name=table, postgresql_concurrently=True, if_exists=True)
    for column in ("assigned_at", "assigned_by_id", "assigned_to_id"):
        op.drop_column(ITEMS, column)
    for column in ("matrix_id", "environment_name", "environment_id"):
        op.drop_column(RUNS, column)
    op.drop_index("uq_test_environments_project_name", table_name=ENVIRONMENTS)
    op.drop_table(ENVIRONMENTS)

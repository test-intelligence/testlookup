"""Keep selected accepted PR tests private from coding agents."""

from alembic import op
import sqlalchemy as sa

from migrations.pr_draft_indexes import stale_index

revision = "0304"
down_revision = "0303"
branch_labels = None
depends_on = None

INDEX = "ix_mtc_hidden_project"
DEFINITION = "(project_id) WHERE hidden_from_agents"


def upgrade() -> None:
    op.add_column(
        "managed_test_cases",
        sa.Column(
            "hidden_from_agents",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        if_not_exists=True,
    )
    op.add_column(
        "managed_test_cases",
        sa.Column(
            "pr_delivery_started",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        if_not_exists=True,
    )
    stale = stale_index("managed_test_cases", INDEX, DEFINITION)
    with op.get_context().autocommit_block():
        if stale:
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {stale}")
        op.execute(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {INDEX} ON managed_test_cases {DEFINITION}")
    op.create_check_constraint(
        "ck_mtc_hidden_delivery",
        "managed_test_cases",
        "NOT (hidden_from_agents AND pr_delivery_started)",
    )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX}")
    op.drop_constraint("ck_mtc_hidden_delivery", "managed_test_cases", type_="check")
    op.drop_column("managed_test_cases", "pr_delivery_started")
    op.drop_column("managed_test_cases", "hidden_from_agents")

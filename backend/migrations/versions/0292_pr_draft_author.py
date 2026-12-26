"""Bind keyless PR draft authors to their original project and sponsor."""

from alembic import op
import sqlalchemy as sa

from migrations.pr_draft_indexes import stale_index

revision = "0292"
down_revision = "0291"
branch_labels = None
depends_on = None

INDEX = "uq_users_pr_draft_sponsor"
DEFINITION = "(pr_draft_project_id, sponsor_user_id) WHERE (pr_draft_project_id IS NOT NULL)"


def upgrade() -> None:
    op.add_column("users", sa.Column("pr_draft_project_id", sa.Uuid()), if_not_exists=True)
    stale = stale_index("users", INDEX, DEFINITION, unique=True)
    with op.get_context().autocommit_block():
        if stale:
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {stale}")
        op.execute(f"CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS {INDEX} ON users {DEFINITION}")
    # Keep the check in the transaction that records the revision.
    op.create_check_constraint(
        "ck_users_pr_draft_agent",
        "users",
        "pr_draft_project_id IS NULL OR (principal_type = 'agent' AND is_synthetic AND NOT has_local_password)",
    )


def downgrade() -> None:
    # An older server sees ordinary agents. Leave these identities revoked.
    op.execute(
        "UPDATE users SET is_active = false WHERE pr_draft_project_id IS NOT NULL"
    )
    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX}")
    op.drop_constraint("ck_users_pr_draft_agent", "users", type_="check")
    op.drop_column("users", "pr_draft_project_id")

"""Recover interrupted pull request generation without replaying a paid call."""
from alembic import op
import sqlalchemy as sa

from migrations.pr_draft_indexes import stale_index

revision = "0294"
down_revision = "0293"
branch_labels = None
depends_on = None

INDEX = "ix_snapshot_generation_deadline"
DEFINITION = "(generation_deadline) WHERE (generation_deadline IS NOT NULL)"


def upgrade() -> None:
    op.add_column(
        "change_snapshots", sa.Column("generation_deadline", sa.DateTime(timezone=True)), if_not_exists=True
    )
    stale = stale_index("change_snapshots", INDEX, DEFINITION)
    with op.get_context().autocommit_block():
        if stale:
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {stale}")
        op.execute(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {INDEX} ON change_snapshots {DEFINITION}")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX}")
    op.drop_column("change_snapshots", "generation_deadline")

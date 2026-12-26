"""Track per-project GitHub polling progress and successful completion."""

from alembic import op
import sqlalchemy as sa

from migrations.pr_draft_indexes import stale_index

revision = "0291"
down_revision = "0290"
branch_labels = None
depends_on = None

TABLE = "change_request_settings"
INDEX = "ix_change_settings_poll_due"
DEFINITION = "(poll_due_at) WHERE enabled"


def upgrade() -> None:
    # The autocommit block commits these columns even if the index build fails.
    for column in (
        sa.Column("last_poll_at", sa.DateTime(timezone=True)),
        sa.Column("poll_through", sa.DateTime(timezone=True)),
        sa.Column("poll_started_at", sa.DateTime(timezone=True)),
        sa.Column("poll_due_at", sa.DateTime(timezone=True)),
        sa.Column("poll_page", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("poll_failures", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("poll_error", sa.String(160)),
    ):
        op.add_column(TABLE, column, if_not_exists=True)
    stale = stale_index(TABLE, INDEX, DEFINITION)
    with op.get_context().autocommit_block():
        if stale:
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {stale}")
        op.execute(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {INDEX} ON {TABLE} {DEFINITION}")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX}")
    for key in (
        "poll_error",
        "poll_failures",
        "poll_page",
        "poll_due_at",
        "poll_started_at",
        "poll_through",
        "last_poll_at",
    ):
        op.drop_column(TABLE, key)

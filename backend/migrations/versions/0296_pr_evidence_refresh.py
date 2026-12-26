"""Keep the merge commit and the last compared digest apart from original evidence."""
from alembic import op
import sqlalchemy as sa

revision = "0296"
down_revision = "0295"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("change_requests", sa.Column("merge_sha", sa.String(64)))
    op.add_column("generation_change_evidence", sa.Column("last_observed_hash", sa.String(64)))


def downgrade() -> None:
    op.drop_column("generation_change_evidence", "last_observed_hash")
    op.drop_column("change_requests", "merge_sha")

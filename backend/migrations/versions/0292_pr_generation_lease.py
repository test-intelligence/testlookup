"""Recover interrupted pull request generation without replaying a paid call."""
from alembic import op
import sqlalchemy as sa

revision = "0292"
down_revision = "0291"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("change_snapshots", sa.Column("generation_deadline", sa.DateTime(timezone=True)))
    op.create_index(
        "ix_snapshot_generation_deadline", "change_snapshots", ["generation_deadline"],
        postgresql_where=sa.text("generation_deadline IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_snapshot_generation_deadline", table_name="change_snapshots")
    op.drop_column("change_snapshots", "generation_deadline")

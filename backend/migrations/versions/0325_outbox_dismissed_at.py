"""A failed row of post-ingestion work can be marked as dismissed.

An instance admin dismisses a failed row whose work should not run again. The
row stays, still ``failed``, and leaves the failed-work metric and the requeue.
Who dismissed it and why is in ``access_audit_logs``. No row is rewritten.

Revision ID: 0325
Revises: 0324
"""
import sqlalchemy as sa
from alembic import op

revision = "0325"
down_revision = "0324"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("run_downstream_outbox", sa.Column("dismissed_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("run_downstream_outbox", "dismissed_at")

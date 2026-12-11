"""Before and after values on the settings audit log.

A settings change recorded who changed which fields, not what they were
changed from or to, so "the SMTP host was changed" could not be told from
"it was pointed at another server". ``before_value`` and ``after_value`` hold
the changed fields' values. A secret is never stored: a field kept in
``secret_refs``, or one whose name reads as a credential, is recorded as
``[set]`` or ``[not set]``.

Both columns are nullable and are NULL on every existing row. Adding a
nullable column without a default is metadata-only on PostgreSQL.

Revision ID: 0275
Revises: 0274
"""
from alembic import op
import sqlalchemy as sa

revision = "0275"
down_revision = "0274"
branch_labels = None
depends_on = None

TABLE = "settings_audit_log"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("before_value", sa.JSON(), nullable=True))
    op.add_column(TABLE, sa.Column("after_value", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column(TABLE, "after_value")
    op.drop_column(TABLE, "before_value")

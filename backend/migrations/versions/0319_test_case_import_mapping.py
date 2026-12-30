"""An import of test cases keeps the column mapping it was started with.

``test_case_imports.mapping``: what the file's own column names, priorities and
types are read as. A background import needs it twice, when it checks the file
and when it imports it. Empty on every import there is, and no row is rewritten.

Revision ID: 0319
Revises: 0318
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0319"
down_revision = "0318"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("test_case_imports", sa.Column("mapping", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("test_case_imports", "mapping")

"""The audit trail of test management can be exported in the background.

``test_case_export_jobs`` held exports of test cases and of their version
history. It now also holds exports of the audit trail (kind ``audit``), with
the manifest of the file: how many entries it has, their digest and the newest
signed checkpoint. The new column is empty for every other export.

The table holds one short-lived row per export, so replacing its CHECK reads
next to nothing.

Downgrade removes the audit exports' rows: the older application does not know
their kind. Their files stay in the storage until they are deleted there.

Revision ID: 0316
Revises: 0315
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0316"
down_revision = "0315"
branch_labels = None
depends_on = None

TABLE = "test_case_export_jobs"


def upgrade() -> None:
    op.drop_constraint("ck_tcej_kind", TABLE, type_="check")
    op.create_check_constraint("ck_tcej_kind", TABLE, "kind IN ('cases', 'history', 'audit')")
    op.add_column(TABLE, sa.Column("manifest", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.execute(f"DELETE FROM {TABLE} WHERE kind = 'audit'")
    op.drop_column(TABLE, "manifest")
    op.drop_constraint("ck_tcej_kind", TABLE, type_="check")
    op.create_check_constraint("ck_tcej_kind", TABLE, "kind IN ('cases', 'history')")

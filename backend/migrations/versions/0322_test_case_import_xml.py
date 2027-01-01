"""An import of test cases can be the XML export of another tool.

``test_case_imports.format`` also takes ``xml`` (a TestRail export). The table
holds one row per import, so replacing its CHECK reads next to nothing.

Downgrade keeps those imports, so that they can still be listed and undone, and
calls their format ``csv``: the older application knows no other text file.

Revision ID: 0322
Revises: 0321
"""
from alembic import op

revision = "0322"
down_revision = "0321"
branch_labels = None
depends_on = None

TABLE = "test_case_imports"


def upgrade() -> None:
    op.drop_constraint("ck_tci_format", TABLE, type_="check")
    op.create_check_constraint("ck_tci_format", TABLE, "format IN ('csv', 'xlsx', 'gherkin', 'xml')")


def downgrade() -> None:
    op.execute(f"UPDATE {TABLE} SET format = 'csv' WHERE format = 'xml'")
    op.drop_constraint("ck_tci_format", TABLE, type_="check")
    op.create_check_constraint("ck_tci_format", TABLE, "format IN ('csv', 'xlsx', 'gherkin')")

"""An import of test cases can be a Gherkin feature file.

``test_case_imports.format`` also takes ``gherkin``. The table holds one row
per import, so replacing its CHECK reads next to nothing.

Downgrade keeps those imports, so that they can still be listed and undone, and
calls their format ``csv``: the older application knows no other text file.

Revision ID: 0320
Revises: 0319
"""
from alembic import op

revision = "0320"
down_revision = "0319"
branch_labels = None
depends_on = None

TABLE = "test_case_imports"


def upgrade() -> None:
    op.drop_constraint("ck_tci_format", TABLE, type_="check")
    op.create_check_constraint("ck_tci_format", TABLE, "format IN ('csv', 'xlsx', 'gherkin')")


def downgrade() -> None:
    op.execute(f"UPDATE {TABLE} SET format = 'csv' WHERE format = 'gherkin'")
    op.drop_constraint("ck_tci_format", TABLE, type_="check")
    op.create_check_constraint("ck_tci_format", TABLE, "format IN ('csv', 'xlsx')")

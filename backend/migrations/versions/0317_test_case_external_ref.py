"""What a test case is called in another system: ``external_ref`` on cases and saved versions.

One text, ``<system>:<id>`` (``testrail:C1234``), so a library that came from
another tool keeps the numbers people know, an import can tell a case it
already has, and a link back can be looked up.

* ``managed_test_cases.external_ref``: empty on every case there is. Unique in
  its project when set: ``uq_mtc_external_ref``, built concurrently, so an
  upgrade of a large library does not block edits. The index covers no row yet.
* ``test_case_versions.external_ref``: what the case had when the version was
  saved. Empty on every version there is, and no row is rewritten.

Revision ID: 0317
Revises: 0316
"""
import sqlalchemy as sa
from alembic import op

revision = "0317"
down_revision = "0316"
branch_labels = None
depends_on = None

CASES = "managed_test_cases"
VERSIONS = "test_case_versions"
INDEX = "uq_mtc_external_ref"


def upgrade() -> None:
    op.add_column(CASES, sa.Column("external_ref", sa.String(255), nullable=True))
    op.add_column(VERSIONS, sa.Column("external_ref", sa.String(255), nullable=True))
    # The table holds rows: its new index is built concurrently.
    with op.get_context().autocommit_block():
        # A build that was interrupted leaves an index that is never used: start again.
        op.drop_index(INDEX, table_name=CASES, postgresql_concurrently=True, if_exists=True)
        op.create_index(
            INDEX, CASES, ["project_id", "external_ref"], unique=True,
            postgresql_where=sa.text("external_ref IS NOT NULL"), postgresql_concurrently=True,
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.drop_index(INDEX, table_name=CASES, postgresql_concurrently=True, if_exists=True)
    op.drop_column(VERSIONS, "external_ref")
    op.drop_column(CASES, "external_ref")

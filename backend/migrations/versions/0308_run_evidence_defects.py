"""Test plan runs: files on a result, and the defects raised from it (TM-5 X4, X7).

* ``test_plan_run_evidence``: the files attached to a recorded result. The row
  names the file, its size, type and SHA-256, who attached it and whether a
  malware scanner looked at it. The bytes are in the object store under
  ``storage_key``.
* ``test_plan_run_result_defects``: which defects a result led to. A defect
  can be on several results, for example when the same test case fails again in
  the next run.

Additive: two new tables, empty. Nothing is backfilled. The flag is 0287's
``test_plan_runs``.

The downgrade drops both tables. The defects themselves stay. The attached
files stay in the object store under ``test-evidence/``; delete that folder by
hand after a downgrade that is meant to last.

Revision ID: 0308
Revises: 0307
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0308"
down_revision = "0307"
branch_labels = None
depends_on = None

EVIDENCE = "test_plan_run_evidence"
DEFECTS = "test_plan_run_result_defects"


def _uuid() -> postgresql.UUID:
    return postgresql.UUID(as_uuid=True)


def _ref(name: str, target: str, *, ondelete: str = "CASCADE", nullable: bool = False) -> sa.Column:
    return sa.Column(name, _uuid(), sa.ForeignKey(target, ondelete=ondelete), nullable=nullable)


def upgrade() -> None:
    op.create_table(
        EVIDENCE,
        sa.Column("id", _uuid(), primary_key=True),
        _ref("project_id", "projects.id"),
        _ref("result_id", "test_plan_run_results.id"),
        sa.Column("file_name", sa.String(255), nullable=False),
        sa.Column("media_type", sa.String(100), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("storage_key", sa.String(300), nullable=False),
        # malware_scan.STATUSES
        sa.Column("scan_status", sa.String(16), nullable=False),
        _ref("uploaded_by_id", "users.id", ondelete="SET NULL", nullable=True),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("storage_key", name="uq_test_plan_run_evidence_storage_key"),
        sa.CheckConstraint("size_bytes > 0", name="ck_test_plan_run_evidence_size"),
        sa.CheckConstraint("scan_status IN ('clean', 'not_scanned')", name="ck_test_plan_run_evidence_scan"),
    )
    op.create_table(
        DEFECTS,
        _ref("result_id", "test_plan_run_results.id"),
        _ref("defect_id", "defects.id"),
        _ref("linked_by_id", "users.id", ondelete="SET NULL", nullable=True),
        sa.Column("linked_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("result_id", "defect_id", name="pk_test_plan_run_result_defects"),
    )
    # Tables created in this revision (empty): a plain build is instant.
    op.create_index("ix_test_plan_run_evidence_result", EVIDENCE, ["result_id"])
    op.create_index("ix_test_plan_run_evidence_project", EVIDENCE, ["project_id"])
    op.create_index("ix_test_plan_run_result_defects_defect", DEFECTS, ["defect_id"])


def downgrade() -> None:
    op.drop_table(DEFECTS)
    op.drop_table(EVIDENCE)

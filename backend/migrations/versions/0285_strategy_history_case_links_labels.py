"""Test strategy history, and requirement links and labels on case versions.

A strategy's only version was the text somebody typed in ``version_label``: an
edit overwrote the strategy, and ``approved_by_id`` / ``approved_at`` had no
writer. A test-case version did not say which requirements the case was linked
to when it was saved, and a version had no name of its own.

* ``test_strategy_versions``: one immutable row per change to a strategy,
  holding the whole document.
* ``test_strategies.version``: the number of the strategy's current version.
  Existing strategies read 1; their first history row is written by the
  backfill task or at their next change, whichever comes first.
* ``test_strategies.approved_version``: the version the last approval was of.
* ``test_case_versions.requirement_links``: the case's requirement links when
  the version was saved. NULL means not recorded (every version from before
  this migration); an empty list means the case linked none.
* ``test_case_versions.label``: an optional short name, set once.

Additive. Every new column on an existing table is nullable or has a server
default, so pods of the previous release keep reading and writing these tables
during a rolling update.

Revision ID: 0285
Revises: 0284
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0285"
down_revision = "0284"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("test_strategies", sa.Column("version", sa.Integer(), nullable=False, server_default="1"))
    op.add_column("test_strategies", sa.Column("approved_version", sa.Integer(), nullable=True))
    op.add_column("test_case_versions", sa.Column("requirement_links", postgresql.JSONB(), nullable=True))
    op.add_column("test_case_versions", sa.Column("label", sa.String(60), nullable=True))
    op.create_table(
        "test_strategy_versions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("strategy_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("test_strategies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        # the strategy's document at this version
        sa.Column("name", sa.String(500), nullable=False),
        sa.Column("version_label", sa.String(50), nullable=True),
        sa.Column("status", sa.String(30), nullable=True),
        sa.Column("objective", sa.Text(), nullable=True),
        sa.Column("scope", sa.Text(), nullable=True),
        sa.Column("out_of_scope", sa.Text(), nullable=True),
        sa.Column("test_approach", sa.Text(), nullable=True),
        sa.Column("risk_assessment", postgresql.JSONB(), nullable=True),
        sa.Column("test_types", postgresql.JSONB(), nullable=True),
        sa.Column("entry_criteria", postgresql.JSONB(), nullable=True),
        sa.Column("exit_criteria", postgresql.JSONB(), nullable=True),
        sa.Column("environments", postgresql.JSONB(), nullable=True),
        sa.Column("automation_approach", sa.Text(), nullable=True),
        sa.Column("defect_management", sa.Text(), nullable=True),
        # what this version changed against the one before it
        sa.Column("change_type", sa.String(30), nullable=False),
        sa.Column("change_summary", sa.String(500), nullable=True),
        sa.Column("changed_fields", postgresql.JSONB(), nullable=True),
        sa.Column("changed_by_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("source", sa.String(16), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("strategy_id", "version", name="uq_test_strategy_versions_strategy_version"),
        sa.CheckConstraint(
            "change_type IN ('created', 'updated', 'status_changed', 'approved', 'restored', 'baseline')",
            name="ck_tsv_change_type",
        ),
        sa.CheckConstraint("source IS NULL OR source IN ('person', 'ai', 'api', 'system')", name="ck_tsv_source"),
    )


def downgrade() -> None:
    op.drop_table("test_strategy_versions")
    op.drop_column("test_case_versions", "label")
    op.drop_column("test_case_versions", "requirement_links")
    op.drop_column("test_strategies", "approved_version")
    op.drop_column("test_strategies", "version")

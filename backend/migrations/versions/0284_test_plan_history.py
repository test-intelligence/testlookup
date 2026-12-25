"""Test plan history and version pinning.

A plan had no history: an edit, an added case or a removed case left only an
audit row, and a plan item always followed the live case, so a case edited
after planning changed what the plan tested.

* ``test_plan_versions``: one immutable row per change to a plan's definition,
  holding the plan's fields and its item list (case, pinned version, order).
* ``test_plans.version``: the number of the plan's current version. Existing
  plans read 1; their first history row is written by the backfill task or at
  their next change, whichever comes first.
* ``test_plan_items.pinned_case_version``: the case version the item was
  planned with. NULL means the item follows the live case, which is what every
  existing item keeps doing.

Additive. Both new columns are nullable or have a server default, so pods of
the previous release keep reading and writing these tables during a rolling
update.

Revision ID: 0284
Revises: 0283
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0284"
down_revision = "0283"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("test_plans", sa.Column("version", sa.Integer(), nullable=False, server_default="1"))
    op.add_column("test_plan_items", sa.Column("pinned_case_version", sa.Integer(), nullable=True))
    op.create_table(
        "test_plan_versions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("plan_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("test_plans.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        # the plan's fields at this version
        sa.Column("name", sa.String(500), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("objective", sa.Text(), nullable=True),
        sa.Column("status", sa.String(30), nullable=True),
        sa.Column("planned_start_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column("planned_end_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column("actual_start_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column("actual_end_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column("assigned_to_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("tags", postgresql.JSONB(), nullable=True),
        # its items at this version: [{test_case_id, pinned_case_version, order_index, priority_override}]
        sa.Column("items", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("item_count", sa.Integer(), nullable=False, server_default="0"),
        # what this version changed against the one before it
        sa.Column("change_type", sa.String(30), nullable=False),
        sa.Column("change_summary", sa.String(500), nullable=True),
        sa.Column("changed_fields", postgresql.JSONB(), nullable=True),
        sa.Column("item_changes", postgresql.JSONB(), nullable=True),
        sa.Column("changed_by_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("source", sa.String(16), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("plan_id", "version", name="uq_test_plan_versions_plan_version"),
        sa.CheckConstraint(
            "change_type IN ('created', 'updated', 'items_added', 'items_removed', 'repinned', "
            "'restored', 'baseline')",
            name="ck_tpv_change_type",
        ),
        sa.CheckConstraint("source IS NULL OR source IN ('person', 'ai', 'api', 'system')", name="ck_tpv_source"),
    )


def downgrade() -> None:
    op.drop_table("test_plan_versions")
    op.drop_column("test_plan_items", "pinned_case_version")
    op.drop_column("test_plans", "version")

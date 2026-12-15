"""Requests to override a release decision, and the approvals they collect.

An override of a run's release decision took effect in the request that made
it. Where a deployment or a gate policy requires approvals, the override is
now requested first and applied when enough other people have approved it.
These two tables hold the request and each person's answer. With no approvals
required (the default) nothing is written to them.

Revision ID: 0282
Revises: 0281
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0282"
down_revision = "0281"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "release_override_requests",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("test_run_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("test_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("from_recommendation", sa.String(20), nullable=True),
        sa.Column("to_recommendation", sa.String(20), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("requested_by_user_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("required_approvals", sa.Integer(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "status IN ('pending', 'applied', 'rejected', 'withdrawn', 'expired')",
            name="ck_release_override_request_status",
        ),
        sa.CheckConstraint(
            "to_recommendation IN ('GO', 'NO_GO', 'CONDITIONAL_GO')",
            name="ck_release_override_request_recommendation",
        ),
        sa.CheckConstraint("required_approvals BETWEEN 1 AND 5", name="ck_release_override_request_required"),
    )
    op.create_index("ix_release_override_request_run", "release_override_requests", ["test_run_id", "created_at"])
    op.create_index("ix_release_override_request_expiry", "release_override_requests", ["status", "expires_at"])
    op.create_index(
        "uq_release_override_request_one_pending", "release_override_requests", ["test_run_id"],
        unique=True, postgresql_where=sa.text("status = 'pending'"),
    )
    op.create_table(
        "release_override_approvals",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("request_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("release_override_requests.id", ondelete="CASCADE"), nullable=False),
        sa.Column("approver_user_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("decision", sa.String(20), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("request_id", "approver_user_id", name="uq_release_override_approval_once"),
        sa.CheckConstraint("decision IN ('approved', 'rejected')", name="ck_release_override_approval_decision"),
    )
    op.create_index("ix_release_override_approvals_request_id", "release_override_approvals", ["request_id"])


def downgrade() -> None:
    op.drop_index("ix_release_override_approvals_request_id", table_name="release_override_approvals")
    op.drop_table("release_override_approvals")
    op.drop_index("uq_release_override_request_one_pending", table_name="release_override_requests")
    op.drop_index("ix_release_override_request_expiry", table_name="release_override_requests")
    op.drop_index("ix_release_override_request_run", table_name="release_override_requests")
    op.drop_table("release_override_requests")

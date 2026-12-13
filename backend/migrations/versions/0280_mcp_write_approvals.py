"""Single-use, browser-approved receipts for sensitive MCP writes.

Revision ID: 0280
Revises: 0279
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0280"
down_revision = "0279"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "mcp_write_approvals",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("action", sa.String(80), nullable=False),
        sa.Column("arguments", postgresql.JSONB(), nullable=False),
        sa.Column("argument_digest", sa.String(64), nullable=False),
        sa.Column("state_digest", sa.String(64), nullable=False),
        sa.Column("proposed_by_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("proposer_credential_kind", sa.String(20), nullable=False),
        sa.Column("proposer_credential_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("proposer_scope_digest", sa.String(64), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("approved_by_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("approved_scope_digest", sa.String(64), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("backend_request_id", sa.String(128), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'consumed', 'executed', 'failed')",
            name="ck_mcp_write_approval_status",
        ),
        sa.CheckConstraint(
            "argument_digest ~ '^[0-9a-f]{64}$' AND state_digest ~ '^[0-9a-f]{64}$' "
            "AND proposer_scope_digest ~ '^[0-9a-f]{64}$' "
            "AND (approved_scope_digest IS NULL OR approved_scope_digest ~ '^[0-9a-f]{64}$')",
            name="ck_mcp_write_approval_digests",
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["proposed_by_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["approved_by_id"], ["users.id"], ondelete="SET NULL"),
    )
    op.create_index(
        "ix_mcp_write_approval_project_created", "mcp_write_approvals", ["project_id", "created_at"]
    )
    op.create_index(
        "ix_mcp_write_approval_expiry", "mcp_write_approvals", ["status", "expires_at"]
    )


def downgrade() -> None:
    op.drop_table("mcp_write_approvals")

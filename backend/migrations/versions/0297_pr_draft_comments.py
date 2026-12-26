"""Queue a single updating GitHub draft comment per project pull request."""

import sqlalchemy as sa
from alembic import op

revision = "0297"
down_revision = "0296"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "draft_comment_deliveries",
        sa.Column(
            "request_id",
            sa.Uuid(),
            sa.ForeignKey("change_requests.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("target_hash", sa.String(64), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("failures", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("due_at", sa.DateTime(timezone=True)),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("last_error", sa.String(80)),
        sa.CheckConstraint(
            "revision > 0 AND failures >= 0", name="ck_draft_comment_counters"
        ),
    )
    op.create_index(
        "ix_draft_comment_due",
        "draft_comment_deliveries",
        ["due_at"],
        postgresql_where=sa.text("due_at IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_table("draft_comment_deliveries")

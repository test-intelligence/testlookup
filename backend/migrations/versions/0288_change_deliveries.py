"""Durable GitHub delivery deduplication and refresh work."""

from alembic import op
import sqlalchemy as sa

revision = "0288"
down_revision = "0287"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "change_deliveries",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("project_id", sa.UUID(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("target_hash", sa.String(64), nullable=False),
        sa.Column("delivery_hash", sa.String(64), nullable=False),
        sa.Column("body_hash", sa.String(64), nullable=False),
        sa.Column("number", sa.BigInteger(), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column(
            "next_attempt_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reason", sa.String(160), nullable=True),
        sa.UniqueConstraint("project_id", "target_hash", "delivery_hash", name="uq_change_delivery"),
        sa.UniqueConstraint("project_id", "target_hash", "body_hash", name="uq_change_delivery_body"),
        sa.CheckConstraint("number > 0", name="ck_change_delivery_number"),
    )
    op.create_index(
        "ix_change_delivery_due",
        "change_deliveries",
        ["next_attempt_at"],
        postgresql_where=sa.text("finished_at IS NULL"),
    )
    op.create_index("ix_change_delivery_pr", "change_deliveries", ["project_id", "number", "received_at"])
    op.create_index("ix_change_delivery_expiry", "change_deliveries", ["finished_at"])


def downgrade() -> None:
    op.drop_table("change_deliveries")

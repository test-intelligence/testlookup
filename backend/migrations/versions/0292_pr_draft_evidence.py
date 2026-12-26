"""Bind each pull request batch to one attempt. Retain accepted excerpts with cases."""

from alembic import op
import sqlalchemy as sa

revision = "0292"
down_revision = "0291"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "generation_batches",
        sa.Column(
            "change_snapshot_id",
            sa.Uuid(),
            sa.ForeignKey("change_snapshots.id", ondelete="SET NULL"),
        ),
    )
    op.add_column("generation_batches", sa.Column("change_attempt", sa.Integer()))
    op.create_unique_constraint(
        "uq_gb_change_attempt",
        "generation_batches",
        ["change_snapshot_id", "change_attempt"],
    )
    op.create_check_constraint(
        "ck_gb_change_attempt",
        "generation_batches",
        "change_snapshot_id IS NULL OR (generation_mode = 'pull_request' AND "
        "change_attempt IS NOT NULL AND change_attempt > 0)",
    )
    op.create_table(
        "generation_change_evidence",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "case_id",
            sa.Uuid(),
            sa.ForeignKey("managed_test_cases.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "snapshot_id",
            sa.Uuid(),
            sa.ForeignKey("change_snapshots.id", ondelete="CASCADE"),
        ),
        sa.Column("scope", sa.String(12), nullable=False),
        sa.Column("evidence_id", sa.String(4), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("first_line", sa.Integer(), nullable=False),
        sa.Column("last_line", sa.Integer(), nullable=False),
        sa.Column("side", sa.String(4)),
        sa.Column("commit_sha", sa.String(64), nullable=False),
        sa.Column("excerpt", sa.String(1000), nullable=False),
        sa.Column("excerpt_hash", sa.String(64)),
        sa.UniqueConstraint(
            "case_id",
            "scope",
            "evidence_id",
            "first_line",
            "last_line",
            name="uq_gce_citation",
        ),
        sa.CheckConstraint(
            "first_line > 0 AND last_line >= first_line", name="ck_gce_range"
        ),
        sa.CheckConstraint("scope IN ('case', 'behaviour')", name="ck_gce_scope"),
        sa.CheckConstraint("side IN ('head', 'base')", name="ck_gce_side"),
    )
    op.create_index("ix_gce_snapshot", "generation_change_evidence", ["snapshot_id"])


def downgrade() -> None:
    op.drop_table("generation_change_evidence")
    op.drop_constraint("ck_gb_change_attempt", "generation_batches", type_="check")
    op.drop_constraint("uq_gb_change_attempt", "generation_batches", type_="unique")
    op.drop_column("generation_batches", "change_attempt")
    op.drop_column("generation_batches", "change_snapshot_id")

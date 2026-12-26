"""Queue human-initiated pytest generation and rechecks."""

import sqlalchemy as sa
from alembic import op

revision = "0301"
down_revision = "0300"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "generated_test_jobs",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column(
            "project_id",
            sa.Uuid,
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "case_id",
            sa.Uuid,
            sa.ForeignKey("managed_test_cases.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column(
            "snapshot_id",
            sa.Uuid,
            sa.ForeignKey("change_snapshots.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            sa.Uuid,
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "file_id",
            sa.Uuid,
            sa.ForeignKey("generated_test_files.id", ondelete="CASCADE"),
        ),
        sa.Column("revision", sa.Integer),
        sa.Column("binding", sa.String(64), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "state IN ('queued','running','ready','filtered','failed','expired','possible_bug')",
            name="ck_gtj_state",
        ),
        sa.CheckConstraint(
            "(file_id IS NULL AND revision IS NULL) OR (file_id IS NOT NULL AND revision IS NOT NULL AND revision > 0)",
            name="ck_gtj_target",
        ),
    )
    op.create_index("ix_gtj_claim", "generated_test_jobs", ["state", "updated_at"])
    op.create_index("ix_gtj_snapshot", "generated_test_jobs", ["snapshot_id"])


def downgrade() -> None:
    op.drop_table("generated_test_jobs")

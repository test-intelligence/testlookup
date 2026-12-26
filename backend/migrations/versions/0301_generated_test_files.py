"""Link reviewable pytest proposals and their check results to authored cases."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0301"
down_revision = "0300"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "generated_test_files",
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
        ),
        sa.Column("case_version", sa.Integer, nullable=False),
        sa.Column(
            "review_visible", sa.Boolean, nullable=False, server_default=sa.false()
        ),
        sa.Column(
            "snapshot_id",
            sa.Uuid,
            sa.ForeignKey("change_snapshots.id", ondelete="CASCADE"),
        ),
        sa.Column("attempt", sa.Integer, nullable=False),
        sa.Column("head_sha", sa.String(64), nullable=False),
        sa.Column("base_sha", sa.String(64), nullable=False),
        sa.Column("path", sa.String(512)),
        sa.Column("content", sa.Text),
        sa.Column("language", sa.String(16), server_default="python", nullable=False),
        sa.Column("framework", sa.String(16), server_default="pytest", nullable=False),
        sa.Column("digest", sa.String(64)),
        sa.Column("checked_digest", sa.String(64)),
        sa.Column("test_fingerprint", sa.String(64)),
        sa.Column("checks", JSONB, server_default=sa.text("'{}'"), nullable=False),
        sa.Column("state", sa.String(16), server_default="pending", nullable=False),
        sa.Column("revision", sa.Integer, server_default="1", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "state IN ('pending','failed','ready','possible_bug','accepted','rejected','erased')",
            name="ck_gtf_state",
        ),
        sa.CheckConstraint(
            "language = 'python' AND framework = 'pytest'", name="ck_gtf_language"
        ),
        sa.CheckConstraint(
            "revision > 0 AND case_version > 0 AND attempt > 0", name="ck_gtf_revision"
        ),
        sa.CheckConstraint(
            "(state = 'erased' AND content IS NULL AND path IS NULL AND digest IS NULL) OR (state <> 'erased' AND path IS NOT NULL AND content IS NOT NULL AND digest IS NOT NULL AND length(content) BETWEEN 1 AND 65536)",
            name="ck_gtf_content",
        ),
        sa.CheckConstraint(
            "state = 'erased' OR (state = 'accepted' AND snapshot_id IS NULL) OR (state <> 'accepted' AND snapshot_id IS NOT NULL)",
            name="ck_gtf_expiry",
        ),
        sa.CheckConstraint(
            "state NOT IN ('ready','accepted') OR (checked_digest IS NOT NULL AND checked_digest = digest AND test_fingerprint IS NOT NULL)",
            name="ck_gtf_acceptance",
        ),
    )
    op.create_index("ix_gtf_snapshot", "generated_test_files", ["snapshot_id"])
    op.create_index("ix_gtf_case", "generated_test_files", ["case_id"])
    for label, column in (("path", "path"), ("test", "test_fingerprint")):
        op.create_index(
            f"uq_gtf_accepted_{label}",
            "generated_test_files",
            ["project_id", column],
            unique=True,
            postgresql_where=sa.text("state = 'accepted'"),
        )


def downgrade() -> None:
    op.drop_table("generated_test_files")

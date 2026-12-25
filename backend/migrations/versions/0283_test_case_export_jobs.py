"""Background exports of test cases and their version history.

A direct export of a project's test cases is built inside the request. Above a
row limit the export now runs in a worker and is downloaded when it is ready.
This table holds one row per such export: who asked, for which project, what
was asked (kind, format, the list's filters), how far it got, and where the
file is kept until it expires. A new table; nothing existing changes.

Revision ID: 0283
Revises: 0282
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0283"
down_revision = "0282"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "test_case_export_jobs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("requested_by_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("format", sa.String(10), nullable=False),
        sa.Column("filters", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("status", sa.String(12), nullable=False, server_default="queued"),
        sa.Column("row_count", sa.Integer(), nullable=True),
        sa.Column("bytes", sa.BigInteger(), nullable=True),
        sa.Column("storage_key", sa.Text(), nullable=True),
        sa.Column("error_code", sa.String(40), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("kind IN ('cases', 'history')", name="ck_tcej_kind"),
        sa.CheckConstraint("format IN ('xlsx-v2', 'csv', 'json', 'xlsx')", name="ck_tcej_format"),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed', 'expired')", name="ck_tcej_status",
        ),
    )
    # A new table: these builds lock nothing a reader or a writer is waiting on.
    op.create_index(
        "uq_tcej_one_live", "test_case_export_jobs", ["requested_by_id", "project_id"],
        unique=True, postgresql_where=sa.text("status IN ('queued', 'running')"),
    )
    op.create_index(
        "ix_tcej_requester", "test_case_export_jobs",
        ["requested_by_id", "project_id", sa.text("requested_at DESC")],
    )
    op.create_index("ix_tcej_status_requested", "test_case_export_jobs", ["status", "requested_at"])


def downgrade() -> None:
    op.drop_index("ix_tcej_status_requested", table_name="test_case_export_jobs")
    op.drop_index("ix_tcej_requester", table_name="test_case_export_jobs")
    op.drop_index("uq_tcej_one_live", table_name="test_case_export_jobs")
    op.drop_table("test_case_export_jobs")

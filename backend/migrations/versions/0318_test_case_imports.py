"""Imports of test cases are recorded, can run in the background and can be undone.

``test_case_imports`` holds one row per import: who, which file, what was asked,
how far it got and what came of it. A file above the direct import's limits is
imported by a worker, which reads its job from this row and keeps its place in
it. ``test_case_import_rows`` holds one row per row of the file: what became of
it, and for a case that was created or changed the versions before and after,
which is what an undo needs. Two new tables; nothing existing changes, and
imports made before this migration are not in the list.

Revision ID: 0318
Revises: 0317
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0318"
down_revision = "0317"
branch_labels = None
depends_on = None


def _uuid(name: str, *args: object, **kwargs: object) -> sa.Column:
    return sa.Column(name, postgresql.UUID(as_uuid=True), *args, **kwargs)


def _json(name: str) -> sa.Column:
    return sa.Column(name, postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb"))


def _count(name: str) -> sa.Column:
    return sa.Column(name, sa.Integer(), nullable=False, server_default="0")


def _moment(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=True)


def _flag(name: str) -> sa.Column:
    return sa.Column(name, sa.Boolean(), nullable=False, server_default=sa.text("false"))


def upgrade() -> None:
    op.create_table(
        "test_case_imports",
        _uuid("id", primary_key=True),
        _uuid("project_id", sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        _uuid("requested_by_id", sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("kind", sa.String(10), nullable=False),
        _flag("background"),
        _uuid("undoes_id", sa.ForeignKey("test_case_imports.id", ondelete="CASCADE"), nullable=True),
        sa.Column("status", sa.String(12), nullable=False, server_default="queued"),
        sa.Column("file_name", sa.String(200), nullable=False),
        sa.Column("format", sa.String(10), nullable=False),
        sa.Column("mode", sa.String(10), nullable=False, server_default="create"),
        _flag("apply_status"),
        sa.Column("total_rows", sa.Integer(), nullable=True),
        _count("done_rows"),
        _count("last_row"),
        _json("counts"),
        _json("report"),
        sa.Column("storage_key", sa.Text(), nullable=True),
        sa.Column("file_bytes", sa.BigInteger(), nullable=True),
        sa.Column("error_code", sa.String(40), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        _count("attempts"),
        _uuid("run_token", nullable=True),
        _moment("heartbeat_at"),
        _moment("cancel_requested_at"),
        sa.Column("credential_kind", sa.String(20), nullable=True),
        _uuid("credential_id", nullable=True),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        _moment("queued_at"),
        _moment("started_at"),
        _moment("finished_at"),
        sa.CheckConstraint("kind IN ('check', 'import', 'undo')", name="ck_tci_kind"),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'checked', 'succeeded', 'cancelled', 'failed')",
            name="ck_tci_status",
        ),
        sa.CheckConstraint("format IN ('csv', 'xlsx')", name="ck_tci_format"),
        sa.CheckConstraint("mode IN ('create', 'upsert')", name="ck_tci_mode"),
        sa.CheckConstraint("(kind = 'undo') = (undoes_id IS NOT NULL)", name="ck_tci_undoes"),
    )
    op.create_table(
        "test_case_import_rows",
        _uuid("import_id", sa.ForeignKey("test_case_imports.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("row_number", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("outcome", sa.String(12), nullable=False),
        sa.Column("title", sa.String(500), nullable=True),
        # No foreign key: the report still names a case that was deleted since.
        _uuid("case_id", nullable=True),
        _json("details"),
        sa.Column("version_before", sa.Integer(), nullable=True),
        sa.Column("version_after", sa.Integer(), nullable=True),
        _json("facts"),
        sa.Column("undo_outcome", sa.String(12), nullable=True),
        sa.Column("undo_note", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "outcome IN ('create', 'duplicate', 'invalid', 'created', 'update', 'unchanged', 'conflict', "
            "'updated', 'skipped')",
            name="ck_tcir_outcome",
        ),
        sa.CheckConstraint("undo_outcome IN ('deprecated', 'restored', 'skipped')", name="ck_tcir_undo_outcome"),
    )
    # New tables: these builds lock nothing a reader or a writer is waiting on.
    op.create_index(
        "uq_tci_one_live", "test_case_imports", ["project_id"], unique=True,
        postgresql_where=sa.text("status IN ('queued', 'running')"),
    )
    op.create_index("ix_tci_project_requested", "test_case_imports", ["project_id", sa.text("requested_at DESC")])
    op.create_index("ix_tci_status_requested", "test_case_imports", ["status", "requested_at"])
    op.create_index("ix_tci_undoes", "test_case_imports", ["undoes_id"], postgresql_where=sa.text("undoes_id IS NOT NULL"))
    op.create_index("ix_tcir_outcome", "test_case_import_rows", ["import_id", "outcome", "row_number"])


def downgrade() -> None:
    op.drop_table("test_case_import_rows")
    op.drop_table("test_case_imports")

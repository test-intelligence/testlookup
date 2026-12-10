"""Signed checkpoints over the audit tables.

The audit tables are append-only in the application, but nothing showed
whether a row had been changed or removed by someone with database access.
``audit_checkpoints`` holds one chain per audit table: each row is a signed
digest of the audit rows written in one stretch of time, linked to the row
before it. ``audit_prunings`` records what the retention purge removed from a
stretch already sealed, so a purge that was meant to happen does not read as
tampering.

``audit_stream_cursors`` holds how far each audit table has been sent to an
outside collector (``AUDIT_STREAM_URL``).

The three tables are new and start empty; nothing is sealed until
``AUDIT_SEAL_ENABLED`` is turned on, and nothing is sent until a collector is
configured.

Revision ID: 0274
Revises: 0273
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0274"
down_revision = "0273"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "audit_checkpoints",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("table_name", sa.String(40), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("window_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("rows_sum", sa.Text(), nullable=False),
        sa.Column("prev_hash", sa.String(64), nullable=True),
        sa.Column("hash", sa.String(64), nullable=False),
        sa.Column("key_id", sa.String(64), nullable=False),
        sa.Column("signature", sa.Text(), nullable=False),
        sa.Column("sealed_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("table_name", "seq", name="uq_audit_checkpoints_table_seq"),
    )
    op.create_table(
        "audit_prunings",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("table_name", sa.String(40), nullable=False),
        sa.Column("checkpoint_seq", sa.Integer(), nullable=False),
        sa.Column("removed_count", sa.Integer(), nullable=False),
        sa.Column("removed_sum", sa.Text(), nullable=False),
        sa.Column("key_id", sa.String(64), nullable=True),
        sa.Column("signature", sa.Text(), nullable=True),
        sa.Column("recorded_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    # A new, empty table: the index build has nothing to lock out.
    op.create_index("ix_audit_prunings_table_seq", "audit_prunings", ["table_name", "checkpoint_seq"])
    op.create_table(
        "audit_stream_cursors",
        sa.Column("table_name", sa.String(40), primary_key=True),
        sa.Column("last_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("audit_stream_cursors")
    op.drop_index("ix_audit_prunings_table_seq", table_name="audit_prunings")
    op.drop_table("audit_prunings")
    op.drop_table("audit_checkpoints")

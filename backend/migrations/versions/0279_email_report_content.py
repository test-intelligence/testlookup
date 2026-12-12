"""Project role policies and personal email report section selections.

Revision ID: 0279
Revises: 0278
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0279"
down_revision = "0278"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The account email is unique byte-for-byte. Detect legacy case-insensitive
    # collisions at delivery using an indexed lookup that also sees disabled accounts.
    invalid = not op.get_context().as_sql and op.get_bind().execute(sa.text(
        "SELECT 1 FROM pg_index WHERE indexrelid = to_regclass('ix_users_email_lower') AND NOT indisvalid"
    )).first()
    with op.get_context().autocommit_block():
        if invalid:
            op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_users_email_lower")
        op.execute("CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_users_email_lower ON users (lower(email))")
    op.create_table(
        "email_report_preferences",
        sa.Column("project_id", UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("user_id", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("sections", JSONB(), nullable=False),
    )
    op.create_index("ix_email_report_preferences_user_id", "email_report_preferences", ["user_id"])
    op.create_table(
        "email_report_role_policies",
        sa.Column("project_id", UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("role", sa.String(20), primary_key=True),
        sa.Column("sections", JSONB(), nullable=False),
    )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_users_email_lower")
    op.drop_table("email_report_role_policies")
    op.drop_table("email_report_preferences")

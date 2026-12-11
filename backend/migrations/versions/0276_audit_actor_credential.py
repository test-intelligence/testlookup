"""Which credential wrote an audit row.

An audit row named the person who acted, not whether they acted in a
signed-in session or through an API key, or through which key. After a key
leaks, "everything this key did" could not be read from the audit log.

``actor_credential_kind`` (``session`` or ``api_key``) and
``actor_credential_id`` (the key's id) are added to the four audit tables.
Both are nullable and NULL on every existing row; a row written by the worker
keeps them NULL. No index: the tables are read by time and by actor, and a
search by key is an investigation, not a page.

Adding a nullable column without a default is metadata-only on PostgreSQL.

Revision ID: 0276
Revises: 0275
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0276"
down_revision = "0275"
branch_labels = None
depends_on = None

TABLES = ("settings_audit_log", "access_audit_logs", "test_case_audit_logs", "identity_events")


def upgrade() -> None:
    for table in TABLES:
        op.add_column(table, sa.Column("actor_credential_kind", sa.String(20), nullable=True))
        op.add_column(table, sa.Column("actor_credential_id", postgresql.UUID(as_uuid=True), nullable=True))


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_column(table, "actor_credential_id")
        op.drop_column(table, "actor_credential_kind")

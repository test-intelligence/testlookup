"""Electronic signatures on test management decisions (TM-4 A5).

* ``projects.require_electronic_signatures``: a per-project setting, ``NOT
  NULL DEFAULT false``, so every existing project works as before. With it on,
  approving or rejecting a test case, approving a strategy, creating a baseline
  and closing a test plan run need the person to sign in again and to say what
  the signature means.
* ``test_signatures``: one row per signature. It names who signed, when, what
  the signature means, how the person proved who they are, and the SHA-256 of
  the content that was signed. Rows are only ever added. ``entity_id`` has no
  foreign key: a signature stays when the baseline it is on is deleted.

Additive: one column with a constant default (metadata-only on PostgreSQL 11+)
and one empty table. Nothing is backfilled: a decision made before this has no
signature.

The downgrade drops both, and the signatures with them.

Revision ID: 0309
Revises: 0308
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0309"
down_revision = "0308"
branch_labels = None
depends_on = None

SETTING = "require_electronic_signatures"
TABLE = "test_signatures"


def _uuid() -> postgresql.UUID:
    return postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.add_column("projects", sa.Column(SETTING, sa.Boolean(), nullable=False, server_default=sa.text("false")))
    op.create_table(
        TABLE,
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column("project_id", _uuid(), sa.ForeignKey("projects.id", ondelete="SET NULL"), nullable=True),
        sa.Column("entity_type", sa.String(30), nullable=False),
        sa.Column("entity_id", _uuid(), nullable=False),
        sa.Column("entity_label", sa.String(500), nullable=False),
        sa.Column("entity_version", sa.Integer(), nullable=True),
        sa.Column("action", sa.String(20), nullable=False),
        sa.Column("meaning", sa.String(20), nullable=False),
        sa.Column("method", sa.String(20), nullable=False),
        sa.Column("content_digest", sa.String(64), nullable=False),
        sa.Column("signer_id", _uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("signer_name", sa.String(200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "entity_type IN ('test_case', 'test_strategy', 'test_baseline', 'test_plan_run')",
            name="ck_test_signatures_entity",
        ),
        sa.CheckConstraint("action IN ('approve', 'reject', 'create', 'close')", name="ck_test_signatures_action"),
        sa.CheckConstraint(
            "meaning IN ('reviewed', 'approved', 'verified')", name="ck_test_signatures_meaning",
        ),
        sa.CheckConstraint("method IN ('password', 'totp')", name="ck_test_signatures_method"),
    )
    # Created in this revision (empty): a plain build is instant.
    op.create_index("ix_test_signatures_entity", TABLE, ["entity_type", "entity_id", "created_at"])
    op.create_index("ix_test_signatures_project_created", TABLE, ["project_id", "created_at"])
    # The audit seal and the audit stream read the table by time.
    op.create_index("ix_test_signatures_created", TABLE, ["created_at"])
    op.create_index("ix_test_signatures_signer", TABLE, ["signer_id"])


def downgrade() -> None:
    op.drop_table(TABLE)
    op.drop_column("projects", SETTING)

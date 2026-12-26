"""Prepare project-scoped PR settings, requests and unique head snapshots."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0288"
down_revision = "0287"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "change_request_settings",
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column(
            "enabled", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column("sponsor_id", sa.UUID(), nullable=True),
        sa.Column("max_cases", sa.Integer(), server_default="8", nullable=False),
        sa.Column(
            "comment_enabled",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column(
            "excluded_paths",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'"),
            nullable=False,
        ),
        sa.Column(
            "excluded_bots",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text('\'["dependabot[bot]", "renovate[bot]"]\''),
            nullable=False,
        ),
        sa.CheckConstraint(
            "max_cases BETWEEN 1 AND 8", name="ck_change_request_max_cases"
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["sponsor_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("project_id"),
    )
    op.create_table(
        "change_requests",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("provider", sa.String(length=24), nullable=False),
        sa.Column("repository", sa.String(length=512), nullable=False),
        sa.Column("number", sa.BigInteger(), nullable=False),
        sa.Column("title", sa.String(length=512), nullable=False),
        sa.Column("author_login", sa.String(length=255), nullable=True),
        sa.Column(
            "login_erased",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("url", sa.String(length=2048), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("base_branch", sa.String(length=255), nullable=False),
        sa.Column("head_sha", sa.String(length=64), nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "state IN ('open', 'draft', 'closed', 'merged')",
            name="ck_change_request_state",
        ),
        sa.CheckConstraint("number > 0", name="ck_change_request_number"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "project_id",
            "provider",
            "repository",
            "number",
            name="uq_change_request_identity",
        ),
    )
    op.create_index(
        "ix_change_requests_closed",
        "change_requests",
        ["closed_at", "id"],
        unique=False,
    )
    op.create_table(
        "change_snapshots",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("change_request_id", sa.UUID(), nullable=False),
        sa.Column("head_sha", sa.String(length=64), nullable=False),
        sa.Column("base_sha", sa.String(length=64), nullable=False),
        sa.Column("is_fork", sa.Boolean(), nullable=False),
        sa.Column(
            "state", sa.String(length=16), server_default="received", nullable=False
        ),
        sa.Column("reason", sa.String(length=160), nullable=True),
        sa.Column(
            "files",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'"),
            nullable=False,
        ),
        sa.Column(
            "omitted_files",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'"),
            nullable=False,
        ),
        sa.Column("context_hash", sa.String(length=64), nullable=True),
        sa.Column("revision", sa.Integer(), server_default="1", nullable=False),
        sa.Column("attempt", sa.Integer(), server_default="1", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "state IN ('received', 'fetching', 'ready', 'generating', 'drafted', 'no_tests', 'skipped', 'failed', 'superseded')",
            name="ck_change_snapshot_state",
        ),
        sa.CheckConstraint(
            "revision > 0 AND attempt > 0", name="ck_change_snapshot_counters"
        ),
        sa.ForeignKeyConstraint(
            ["change_request_id"], ["change_requests.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "change_request_id", "head_sha", name="uq_change_snapshot_head"
        ),
    )


def downgrade() -> None:
    op.drop_table("change_snapshots")
    op.drop_index("ix_change_requests_closed", table_name="change_requests")
    op.drop_table("change_requests")
    op.drop_table("change_request_settings")

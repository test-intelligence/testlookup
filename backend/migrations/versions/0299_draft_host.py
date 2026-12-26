"""Scope project draft consent to one selected Git integration."""

import sqlalchemy as sa
from alembic import op

revision = "0299"
down_revision = "0298"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "change_request_settings",
        sa.Column("git_provider", sa.String(32), server_default="github", nullable=False),
    )


def downgrade() -> None:
    # Never reassign a GitLab signing secret or consent to a GitHub integration.
    op.execute("UPDATE change_request_settings SET enabled=false, sponsor_id=NULL, comment_enabled=false, target_hash=NULL, webhook_ciphertext=NULL WHERE git_provider <> 'github'")
    op.drop_column("change_request_settings", "git_provider")

"""Bind project opt-in to a GitHub target and seed the PR draft stop switch."""

from alembic import op
import sqlalchemy as sa

revision = "0289"
down_revision = "0288"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("change_request_settings", sa.Column("target_hash", sa.String(64), nullable=True))
    op.add_column("change_request_settings", sa.Column("webhook_ciphertext", sa.Text(), nullable=True))
    op.execute(
        sa.text(
            "INSERT INTO feature_flags "
            "(id, key, description, enabled_global, rollout_percent, created_at, updated_at) "
            "VALUES (gen_random_uuid(), 'pr_test_drafts', "
            "'Allow opted-in projects to draft tests from pull requests.', false, 100, now(), now()) "
            "ON CONFLICT (key) DO NOTHING"
        )
    )


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM feature_flags WHERE key = 'pr_test_drafts'"))
    op.drop_column("change_request_settings", "webhook_ciphertext")
    op.drop_column("change_request_settings", "target_hash")

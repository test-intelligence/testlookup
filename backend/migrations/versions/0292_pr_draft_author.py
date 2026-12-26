"""Bind keyless PR draft authors to their original project and sponsor."""

from alembic import op
import sqlalchemy as sa

revision = "0292"
down_revision = "0291"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("pr_draft_project_id", sa.Uuid()))
    op.create_check_constraint(
        "ck_users_pr_draft_agent",
        "users",
        "pr_draft_project_id IS NULL OR (principal_type = 'agent' AND is_synthetic AND NOT has_local_password)",
    )
    op.create_index(
        "uq_users_pr_draft_sponsor",
        "users",
        ["pr_draft_project_id", "sponsor_user_id"],
        unique=True,
        postgresql_where=sa.text("pr_draft_project_id IS NOT NULL"),
    )


def downgrade() -> None:
    # An older server sees ordinary agents. Leave these identities revoked.
    op.execute(
        "UPDATE users SET is_active = false WHERE pr_draft_project_id IS NOT NULL"
    )
    op.drop_index("uq_users_pr_draft_sponsor", table_name="users")
    op.drop_constraint("ck_users_pr_draft_agent", "users", type_="check")
    op.drop_column("users", "pr_draft_project_id")

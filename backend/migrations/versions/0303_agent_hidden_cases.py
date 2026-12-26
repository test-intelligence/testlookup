"""Keep selected accepted PR tests private from coding agents."""

from alembic import op
import sqlalchemy as sa

revision = "0303"
down_revision = "0302"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "managed_test_cases",
        sa.Column(
            "hidden_from_agents",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.add_column(
        "managed_test_cases",
        sa.Column(
            "pr_delivery_started",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.create_index(
        "ix_mtc_hidden_project",
        "managed_test_cases",
        ["project_id"],
        postgresql_where=sa.text("hidden_from_agents"),
    )
    op.create_check_constraint(
        "ck_mtc_hidden_delivery",
        "managed_test_cases",
        "NOT (hidden_from_agents AND pr_delivery_started)",
    )


def downgrade() -> None:
    op.drop_constraint("ck_mtc_hidden_delivery", "managed_test_cases", type_="check")
    op.drop_index("ix_mtc_hidden_project", table_name="managed_test_cases")
    op.drop_column("managed_test_cases", "pr_delivery_started")
    op.drop_column("managed_test_cases", "hidden_from_agents")

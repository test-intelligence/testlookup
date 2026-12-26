"""Set project PR review targets and distinguish unknown metering from zero usage."""

import sqlalchemy as sa
from alembic import op

revision = "0296"
down_revision = "0295"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "change_request_settings",
        sa.Column(
            "acceptance_limit", sa.Integer(), server_default="50", nullable=False
        ),
    )
    op.create_check_constraint(
        "ck_change_request_acceptance_limit",
        "change_request_settings",
        "acceptance_limit BETWEEN 0 AND 100",
    )
    op.add_column("agent_runs", sa.Column("usage_status", sa.String(16)))


def downgrade() -> None:
    op.drop_column("agent_runs", "usage_status")
    op.drop_constraint(
        "ck_change_request_acceptance_limit", "change_request_settings", type_="check"
    )
    op.drop_column("change_request_settings", "acceptance_limit")

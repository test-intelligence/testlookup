"""Explainable authorship hints for tracked pull requests."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0300"
down_revision = "0299"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "change_request_settings",
        sa.Column(
            "agent_accounts", JSONB, nullable=False, server_default=sa.text("'[]'")
        ),
    )
    op.add_column(
        "change_requests",
        sa.Column(
            "authorship", sa.String(12), nullable=False, server_default="unknown"
        ),
    )
    op.add_column(
        "change_requests",
        sa.Column(
            "authorship_reason",
            sa.String(20),
            nullable=False,
            server_default="insufficient",
        ),
    )
    op.create_check_constraint(
        "ck_change_authorship",
        "change_requests",
        "authorship IN ('agent','person','unknown')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_change_authorship", "change_requests", type_="check")
    op.drop_column("change_requests", "authorship_reason")
    op.drop_column("change_requests", "authorship")
    op.drop_column("change_request_settings", "agent_accounts")

"""Track per-project GitHub polling progress and successful completion."""

from alembic import op
import sqlalchemy as sa

revision = "0290"
down_revision = "0289"
branch_labels = None
depends_on = None

TABLE = "change_request_settings"


def upgrade() -> None:
    for key in ("last_poll_at", "poll_through", "poll_started_at", "poll_due_at"):
        op.add_column(TABLE, sa.Column(key, sa.DateTime(timezone=True)))
    op.add_column(TABLE, sa.Column("poll_page", sa.Integer(), nullable=False, server_default="1"))
    op.add_column(TABLE, sa.Column("poll_failures", sa.Integer(), nullable=False, server_default="0"))
    op.add_column(TABLE, sa.Column("poll_error", sa.String(160)))
    op.create_index(
        "ix_change_settings_poll_due", TABLE, ["poll_due_at"], postgresql_where=sa.text("enabled")
    )


def downgrade() -> None:
    op.drop_index("ix_change_settings_poll_due", TABLE)
    for key in (
        "poll_error",
        "poll_failures",
        "poll_page",
        "poll_due_at",
        "poll_started_at",
        "poll_through",
        "last_poll_at",
    ):
        op.drop_column(TABLE, key)

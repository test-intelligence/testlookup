"""Connect a project to Bitbucket Data Center or Cloud with separate credentials."""

from alembic import op
import sqlalchemy as sa

revision = "0305"
down_revision = "0304"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "bitbucket_integrations",
        sa.Column(
            "project_id",
            sa.UUID(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("provider", sa.String(32), primary_key=True),
        sa.Column("id", sa.UUID(), nullable=False, unique=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("api_base", sa.String(512), nullable=False),
        sa.Column("repository", sa.String(256), nullable=False),
        sa.Column("token_ciphertext", sa.Text(), nullable=False),
        sa.Column("comment_author", sa.String(64)),
        sa.CheckConstraint(
            "provider IN ('bitbucket_dc','bitbucket_cloud')",
            name="ck_bitbucket_provider",
        ),
    )


def downgrade() -> None:
    op.drop_table("bitbucket_integrations")

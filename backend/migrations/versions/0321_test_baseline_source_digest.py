"""A baseline that came with a project archive keeps the digest it had in the source.

``test_baselines.content_digest`` is over the ids of the frozen cases, and a
project created from an archive gives every case a new id. The import writes the
digest of the new ids there, and puts the digest the baseline had in the project
it was exported from in ``source_content_digest``, so the two can be compared.
Empty on every baseline that was made here, and no row is rewritten.

Revision ID: 0321
Revises: 0320
"""
import sqlalchemy as sa
from alembic import op

revision = "0321"
down_revision = "0320"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("test_baselines", sa.Column("source_content_digest", sa.String(64), nullable=True))


def downgrade() -> None:
    op.drop_column("test_baselines", "source_content_digest")

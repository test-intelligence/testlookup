"""A per-project switch to keep a project out of shared model training.

The failure-classification model is one model for the whole instance. It is
trained on the error messages of failures whose classification a person
confirmed or the analysis was confident about, from every project. A project
whose failure text must not inform a model other teams use had no way to say
so.

``projects.exclude_from_model_training`` is ``NOT NULL DEFAULT false``: every
existing project stays in, as before. With it on, the next training run reads
none of that project's failures. A model already trained is not changed until
it is trained again. Adding a NOT NULL column with a constant default is
metadata-only on PostgreSQL 11+.

Revision ID: 0277
Revises: 0276
"""
from alembic import op
import sqlalchemy as sa

revision = "0277"
down_revision = "0276"
branch_labels = None
depends_on = None

TABLE = "projects"
COLUMN = "exclude_from_model_training"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column(COLUMN, sa.Boolean(), nullable=False, server_default=sa.text("false")))


def downgrade() -> None:
    op.drop_column(TABLE, COLUMN)

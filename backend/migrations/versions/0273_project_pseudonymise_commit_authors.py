"""A per-project switch to store commit authors under a pseudonym.

The commits between a failing run and its last green one are stored with each
commit's author name, to show who changed what beside the failure. That is
personal data about people who may have no account here, and a project had no
way to keep the attribution without keeping the names.

``projects.pseudonymise_commit_authors`` is ``NOT NULL DEFAULT false``: every
existing project keeps storing author names as before. With it on, a commit's
author is stored as a stable per-project pseudonym, so "the same author
changed three of these files" still reads, without the name. Adding a NOT NULL
column with a constant default is metadata-only on PostgreSQL 11+.

Commit ranges already stored are not rewritten by this migration or by the
switch; they change when the range is resolved again.

Revision ID: 0273
Revises: 0272
"""
from alembic import op
import sqlalchemy as sa

revision = "0273"
down_revision = "0272"
branch_labels = None
depends_on = None

TABLE = "projects"
COLUMN = "pseudonymise_commit_authors"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column(COLUMN, sa.Boolean(), nullable=False, server_default=sa.text("false")))


def downgrade() -> None:
    op.drop_column(TABLE, COLUMN)

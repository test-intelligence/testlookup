"""Mark the accounts whose password is a random value nobody knows.

An account created by single sign-on or by SCIM is stored with a bcrypt hash
of a random token, because the column is not nullable. Nothing in the row said
so, and the routes that ask for the account password (two-factor enrolment,
disabling it, new recovery codes) answered "Password is incorrect" to such a
person whatever they typed, counting each try toward a lockout.

``users.has_local_password`` defaults to true. It is set false here only where
the identity events show both things: the account was created by single
sign-on (``JIT_PROVISIONED``) or by SCIM (``SCIM_USER_CREATED``), and it has
never changed or reset its password since (``PASSWORD_CHANGED``,
``PASSWORD_RESET_REDEEMED``). Identity events are subject to retention, so an
old account whose creation event is gone keeps the default: it behaves as it
did before this migration, which is the safe side.

Revision ID: 0281
Revises: 0280
"""
from alembic import op
import sqlalchemy as sa

revision = "0281"
down_revision = "0280"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("has_local_password", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    op.execute(
        """
        UPDATE users
           SET has_local_password = false
         WHERE EXISTS (
                 SELECT 1 FROM identity_events e
                  WHERE e.user_id = users.id
                    AND e.event_type IN ('JIT_PROVISIONED', 'SCIM_USER_CREATED')
               )
           AND NOT EXISTS (
                 SELECT 1 FROM identity_events e
                  WHERE e.user_id = users.id
                    AND e.event_type IN ('PASSWORD_CHANGED', 'PASSWORD_RESET_REDEEMED')
               )
        """
    )


def downgrade() -> None:
    op.drop_column("users", "has_local_password")

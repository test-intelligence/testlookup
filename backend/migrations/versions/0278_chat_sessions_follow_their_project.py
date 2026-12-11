"""A chat conversation is deleted with the project it is about.

``chat_sessions.project_id`` was ``ON DELETE SET NULL``: deleting a project
kept every question and answer about it, in sessions that no longer named a
project. The key becomes ``ON DELETE CASCADE``, so the sessions go with the
project and their messages with them (``chat_messages.session_id`` already
cascades).

Sessions that were detached by an earlier project deletion cannot be told
apart from sessions that never had a project, so none is removed here.

The new key is added ``NOT VALID`` and validated in a second statement, so
the table is not scanned under the lock that blocks writes.

Revision ID: 0278
Revises: 0277
"""
from alembic import op

revision = "0278"
down_revision = "0277"
branch_labels = None
depends_on = None

TABLE = "chat_sessions"
KEY = "chat_sessions_project_id_fkey"


def _replace(action: str) -> None:
    # Whatever the existing key is called (an install built from the models
    # rather than from migration 0003 may have named it differently).
    op.execute(
        f"""
        DO $$
        DECLARE existing record;
        BEGIN
            FOR existing IN
                SELECT conname FROM pg_constraint
                WHERE conrelid = '{TABLE}'::regclass AND contype = 'f'
                  AND confrelid = 'projects'::regclass
            LOOP
                EXECUTE format('ALTER TABLE {TABLE} DROP CONSTRAINT %I', existing.conname);
            END LOOP;
        END $$;
        """
    )
    op.execute(
        f"ALTER TABLE {TABLE} ADD CONSTRAINT {KEY} FOREIGN KEY (project_id) "
        f"REFERENCES projects (id) ON DELETE {action} NOT VALID"
    )
    op.execute(f"ALTER TABLE {TABLE} VALIDATE CONSTRAINT {KEY}")


def upgrade() -> None:
    _replace("CASCADE")


def downgrade() -> None:
    _replace("SET NULL")

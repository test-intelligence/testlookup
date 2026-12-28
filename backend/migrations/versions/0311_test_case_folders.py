"""Test case folders, and where a cloned case or plan came from.

A library had suites, tags and feature areas, and no tree to browse: a team
with thousands of cases found one by searching for it.

* ``test_case_folders``: a project's folder tree. ``path`` is the folder's full
  path (``Checkout/Payments``) and ``path_key`` the same for comparisons (lower
  case), unique per project, so two folders in one place cannot share a name.
  ``depth`` is 1 for a top folder and at most 6.
* ``managed_test_cases.folder_id``: the one folder a case is in. NULL for every
  case that exists, which is what the list shows as "No folder".
* ``test_case_versions.folder_id``: the folder the case was in when a version
  was saved. A plain column, not a foreign key: a version is never changed, and
  a folder can go.
* ``managed_test_cases.cloned_from_id`` / ``cloned_from_version`` and
  ``test_plans.cloned_from_id``: what a clone was made from.
* The flag ``test_case_folders`` (scope: project): ON for a new install, OFF for
  an upgraded one (the fresh-install condition of 0201 / 0229).

Additive: one empty table and five nullable columns. No row is rewritten here,
and suites keep their meaning. Folders from the suites a library already has
are made on request, per project (``POST /test-management/folders/set-up``).

The downgrade drops the folders, where cases were in them and what clones came
from. The cases stay.

Revision ID: 0311
Revises: 0310
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0311"
down_revision = "0310"
branch_labels = None
depends_on = None

TABLE = "test_case_folders"
CASES = "managed_test_cases"
PLANS = "test_plans"

#: (index, table, column). Partial: most rows hold NULL, and only a set one is ever looked up.
_INDEXES = (
    ("ix_mtc_folder", CASES, "folder_id"),
    ("ix_mtc_cloned_from", CASES, "cloned_from_id"),
    ("ix_tp_cloned_from", PLANS, "cloned_from_id"),
)

#: (key, description). Named ``_FLAGS`` so the feature-flag catalogue guard reads the key.
_FLAGS = (
    (
        "test_case_folders",
        "Folders: organise a project's test cases in a folder tree, beside their suites.",
    ),
)

# The fresh-install condition of 0201 / 0229: no user and no project exists.
FRESH_INSTALL = (
    "NOT EXISTS (SELECT 1 FROM users) AND NOT EXISTS (SELECT 1 FROM projects)"
)

INSERT_SQL = (
    "INSERT INTO feature_flags "
    "(id, key, description, enabled_global, rollout_percent, created_at, updated_at) "
    "SELECT gen_random_uuid(), :key, :description, (" + FRESH_INSTALL + "), "
    "100, now(), now() "
    "ON CONFLICT (key) DO NOTHING"
)

DELETE_SQL = (
    "DELETE FROM feature_flags WHERE key = :key AND description = :description "
    "AND created_at = updated_at AND enabled_projects IS NULL AND enabled_roles IS NULL "
    "AND rollout_percent = 100"
)


def _uuid() -> postgresql.UUID:
    return postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column("project_id", _uuid(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("parent_id", _uuid(), sa.ForeignKey(f"{TABLE}.id", ondelete="CASCADE"), nullable=True),
        sa.Column("name", sa.String(100), nullable=False),
        # test_case_folder_vocab: six names of 100 characters and the slashes between them
        sa.Column("path", sa.String(605), nullable=False),
        sa.Column("path_key", sa.String(700), nullable=False),
        sa.Column("depth", sa.SmallInteger(), nullable=False),
        sa.Column("created_by_id", _uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("name <> '' AND position('/' in name) = 0", name="ck_test_case_folders_name"),
        sa.CheckConstraint("depth BETWEEN 1 AND 6", name="ck_test_case_folders_depth"),
        sa.UniqueConstraint("project_id", "path_key", name="uq_test_case_folders_project_path"),
    )
    # On the table created just above (empty): a plain build is instant.
    op.create_index("ix_test_case_folders_parent", TABLE, ["parent_id"])
    op.add_column(CASES, sa.Column(
        "folder_id", _uuid(), sa.ForeignKey(f"{TABLE}.id", ondelete="SET NULL"), nullable=True,
    ))
    op.add_column(CASES, sa.Column(
        "cloned_from_id", _uuid(), sa.ForeignKey(f"{CASES}.id", ondelete="SET NULL"), nullable=True,
    ))
    op.add_column(CASES, sa.Column("cloned_from_version", sa.Integer(), nullable=True))
    op.add_column("test_case_versions", sa.Column("folder_id", _uuid(), nullable=True))
    op.add_column(PLANS, sa.Column(
        "cloned_from_id", _uuid(), sa.ForeignKey(f"{PLANS}.id", ondelete="SET NULL"), nullable=True,
    ))
    for key, description in _FLAGS:
        op.execute(sa.text(INSERT_SQL).bindparams(key=key, description=description))
    # Tables that hold rows: their new indexes are built concurrently.
    with op.get_context().autocommit_block():
        for name, table, column in _INDEXES:
            op.create_index(
                name, table, [column], postgresql_where=sa.text(f"{column} IS NOT NULL"),
                postgresql_concurrently=True, if_not_exists=True,
            )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        for name, table, _column in reversed(_INDEXES):
            op.drop_index(name, table_name=table, postgresql_concurrently=True, if_exists=True)
    for key, description in _FLAGS:
        op.execute(sa.text(DELETE_SQL).bindparams(key=key, description=description))
    op.drop_column(PLANS, "cloned_from_id")
    op.drop_column("test_case_versions", "folder_id")
    op.drop_column(CASES, "cloned_from_version")
    op.drop_column(CASES, "cloned_from_id")
    op.drop_column(CASES, "folder_id")
    op.drop_index("ix_test_case_folders_parent", table_name=TABLE)
    op.drop_table(TABLE)

"""Steps that test cases share, and files on test cases.

Steps that many test cases need, such as signing in, were written into each of
them. A screenshot or a data file a case needs had no place at all.

* ``shared_step_blocks``: a named list of steps of one project. ``version`` is
  its current one. ``archived_at`` is set on a removed block that a test case or
  a saved version still names.
* ``shared_step_versions``: the steps of each version, never changed. A step of
  a test case that comes from a block carries the block's id and version beside
  its own text, so every reader of the steps finds them in full.
* ``test_case_files``: a file for test cases. The bytes are in the object store.
* ``managed_test_cases.file_ids`` and ``test_case_versions.file_ids``: the files
  the case has, and had at that version. NULL for every case and version that
  exists. A file stays as long as one of them names it.
* The flags ``test_case_shared_steps`` and ``test_case_files`` (scope: project):
  ON for a new install, OFF for an upgraded one (the fresh-install condition of
  0201 / 0229).

Additive: three empty tables and two nullable columns. No row is rewritten here.

The downgrade drops the blocks, their versions and the rows of the files. The
test cases keep all of their steps. Bytes in the object store stay there: remove
the ``test-case-files/`` folder by hand.

Revision ID: 0313
Revises: 0312
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0313"
down_revision = "0312"
branch_labels = None
depends_on = None

BLOCKS = "shared_step_blocks"
BLOCK_VERSIONS = "shared_step_versions"
FILES = "test_case_files"
CASES = "managed_test_cases"
VERSIONS = "test_case_versions"

#: (key, description). Named ``_FLAGS`` so the feature-flag catalogue guard reads the key.
_FLAGS = (
    (
        "test_case_shared_steps",
        "Shared steps: steps written once and used in many test cases, with versions.",
    ),
    (
        "test_case_files",
        "Files on test cases: screenshots, documents and data files, kept with each version of the case.",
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


def _project() -> sa.Column:
    return sa.Column("project_id", _uuid(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)


def _person(name: str) -> sa.Column:
    return sa.Column(name, _uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


def _now(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())


def upgrade() -> None:
    op.create_table(
        BLOCKS,
        sa.Column("id", _uuid(), primary_key=True),
        _project(),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("name_key", sa.String(200), nullable=False),
        sa.Column("description", sa.String(500), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        _person("created_by_id"),
        _person("updated_by_id"),
        _now("created_at"),
        _now("updated_at"),
        sa.CheckConstraint("version >= 1", name="ck_shared_step_blocks_version"),
    )
    # A removed block leaves its name free.
    op.create_index(
        "uq_shared_step_blocks_project_name", BLOCKS, ["project_id", "name_key"], unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    op.create_table(
        BLOCK_VERSIONS,
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column("block_id", _uuid(), sa.ForeignKey(f"{BLOCKS}.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("steps", postgresql.JSONB(), nullable=False),
        sa.Column("change_summary", sa.String(500), nullable=True),
        _person("changed_by_id"),
        _now("created_at"),
        sa.UniqueConstraint("block_id", "version", name="uq_shared_step_versions_block_version"),
    )
    op.create_table(
        FILES,
        sa.Column("id", _uuid(), primary_key=True),
        _project(),
        sa.Column("file_name", sa.String(255), nullable=False),
        sa.Column("media_type", sa.String(100), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("storage_key", sa.String(300), nullable=False),
        sa.Column("scan_status", sa.String(16), nullable=False),
        _person("uploaded_by_id"),
        _now("uploaded_at"),
        sa.CheckConstraint("size_bytes > 0", name="ck_test_case_files_size"),
        sa.CheckConstraint("scan_status IN ('clean', 'not_scanned')", name="ck_test_case_files_scan"),
        sa.UniqueConstraint("storage_key", name="uq_test_case_files_storage_key"),
    )
    op.create_index("ix_test_case_files_project", FILES, ["project_id"])
    op.add_column(CASES, sa.Column("file_ids", postgresql.JSONB(), nullable=True))
    op.add_column(VERSIONS, sa.Column("file_ids", postgresql.JSONB(), nullable=True))
    for key, description in _FLAGS:
        op.execute(sa.text(INSERT_SQL).bindparams(key=key, description=description))


def downgrade() -> None:
    for key, description in _FLAGS:
        op.execute(sa.text(DELETE_SQL).bindparams(key=key, description=description))
    op.drop_column(VERSIONS, "file_ids")
    op.drop_column(CASES, "file_ids")
    op.drop_table(FILES)
    op.drop_table(BLOCK_VERSIONS)
    op.drop_table(BLOCKS)

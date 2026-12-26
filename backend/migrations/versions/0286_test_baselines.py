"""Test baselines: a named, frozen set of case versions, and its flag.

Nothing recorded which test definitions a release was tested against: a case
edited after the release changed what everyone read afterwards.

* ``test_baselines``: one row per baseline. Its name, what it was taken from
  (the case list's filters, a suite or a plan), the release it is for, how
  many cases it holds and a digest of them. A row is written once and never
  updated: a newer baseline that replaces it names it in ``supersedes_id``.
* ``test_baseline_items``: one row per case, with the version that was frozen
  and the title, status and suite that version had. ``test_case_id`` is a
  plain column, not a foreign key: a frozen set must not lose a member when a
  case row goes.
* The flag ``test_baselines`` (scope: project): ON for a new install, OFF for
  an upgraded one (the fresh-install condition of 0201 / 0229). Off, the
  baseline routes answer 404 and the page does not offer the section.

Additive: two new tables and one flag row. No existing table changes.

The downgrade drops both tables with the baselines in them, and removes the
flag row only while it still equals the seed (the 0209 rule).

Revision ID: 0286
Revises: 0285
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0286"
down_revision = "0285"
branch_labels = None
depends_on = None

#: (key, description). Named ``_FLAGS`` so the feature-flag catalogue guard reads the key.
_FLAGS = (
    (
        "test_baselines",
        "Baselines: freeze a named set of test-case versions, for example for a release, and compare two of them.",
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


def upgrade() -> None:
    op.create_table(
        "test_baselines",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        # the release it is for; the name stays when the release is deleted
        sa.Column("release_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("releases.id", ondelete="SET NULL"), nullable=True),
        sa.Column("release_name", sa.String(255), nullable=True),
        # what it was taken from
        sa.Column("source_kind", sa.String(16), nullable=False),
        sa.Column("source_label", sa.String(500), nullable=True),
        sa.Column("source_filter", postgresql.JSONB(), nullable=True),
        sa.Column("source_plan_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("test_plans.id", ondelete="SET NULL"), nullable=True),
        sa.Column("source_plan_version", sa.Integer(), nullable=True),
        # what it holds
        sa.Column("item_count", sa.Integer(), nullable=False),
        sa.Column("content_digest", sa.String(64), nullable=False),
        # the older baseline it replaces
        sa.Column("supersedes_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("test_baselines.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_by_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("supersedes_id", name="uq_test_baselines_supersedes"),
        sa.CheckConstraint("source_kind IN ('filter', 'suite', 'plan')", name="ck_test_baselines_source_kind"),
        sa.CheckConstraint("item_count > 0", name="ck_test_baselines_item_count"),
    )
    # Both on the table created just above (empty): plain builds are instant.
    op.create_index("ix_test_baselines_project_created", "test_baselines", ["project_id", "created_at"])
    op.create_index(
        "uq_test_baselines_project_name", "test_baselines", ["project_id", sa.text("lower(name)")], unique=True,
    )
    op.create_table(
        "test_baseline_items",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("baseline_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("test_baselines.id", ondelete="CASCADE"), nullable=False),
        # deliberately no foreign key: see the module docstring
        sa.Column("test_case_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("case_version", sa.Integer(), nullable=False),
        # as that version read
        sa.Column("case_title", sa.String(500), nullable=False),
        sa.Column("case_status", sa.String(30), nullable=True),
        sa.Column("suite_name", sa.String(500), nullable=True),
        sa.UniqueConstraint("baseline_id", "test_case_id", name="uq_test_baseline_items_baseline_case"),
        sa.CheckConstraint("case_version >= 1", name="ck_test_baseline_items_version"),
    )
    for key, description in _FLAGS:
        op.execute(sa.text(INSERT_SQL).bindparams(key=key, description=description))


def downgrade() -> None:
    for key, description in _FLAGS:
        op.execute(sa.text(DELETE_SQL).bindparams(key=key, description=description))
    op.drop_table("test_baseline_items")
    op.drop_index("uq_test_baselines_project_name", table_name="test_baselines")
    op.drop_index("ix_test_baselines_project_created", table_name="test_baselines")
    op.drop_table("test_baselines")

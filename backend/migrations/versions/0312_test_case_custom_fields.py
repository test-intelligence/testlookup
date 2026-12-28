"""Custom fields of test cases, and test case templates.

A test case had the fields the product gives it. A team that records a browser,
a component owner or a regulation per case put it in the tags or the title.

* ``test_case_field_definitions``: a project's own fields. ``key`` is made from
  the name once and never changes; it is what the values are stored under, so a
  renamed field keeps them. ``archived_at`` is set on a removed field that a
  saved version still holds a value of.
* ``test_case_templates``: what a new test case can start from: type, priority,
  preconditions, steps, expected result, tags and field values.
* ``managed_test_cases.custom_fields`` and ``test_case_versions.custom_fields``:
  ``{key: value}``. NULL for every case and version that exists.
* The flag ``test_case_custom_fields`` (scope: project): ON for a new install,
  OFF for an upgraded one (the fresh-install condition of 0201 / 0229).

Additive: two empty tables and two nullable columns. No row is rewritten here.

The downgrade drops the fields, their values (also in saved versions) and the
templates. The cases stay.

Revision ID: 0312
Revises: 0311
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0312"
down_revision = "0311"
branch_labels = None
depends_on = None

FIELDS = "test_case_field_definitions"
TEMPLATES = "test_case_templates"
CASES = "managed_test_cases"
VERSIONS = "test_case_versions"

#: (key, description). Named ``_FLAGS`` so the feature-flag catalogue guard reads the key.
_FLAGS = (
    (
        "test_case_custom_fields",
        "Custom fields: a project's own fields on its test cases, and templates a new test case starts from.",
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


def _stamps() -> list[sa.Column]:
    return [
        sa.Column("created_by_id", _uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    ]


def upgrade() -> None:
    op.create_table(
        FIELDS,
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column("project_id", _uuid(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("key", sa.String(60), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("name_key", sa.String(200), nullable=False),
        sa.Column("type", sa.String(20), nullable=False),
        sa.Column("options", postgresql.JSONB(), nullable=True),
        sa.Column("required", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("help_text", sa.String(300), nullable=True),
        sa.Column("position", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        *_stamps(),
        sa.CheckConstraint(
            "type IN ('text', 'number', 'date', 'single_choice', 'multi_choice', 'user')",
            name="ck_test_case_fields_type",
        ),
        sa.CheckConstraint(
            "(type IN ('single_choice', 'multi_choice')) = (options IS NOT NULL)", name="ck_test_case_fields_options",
        ),
        sa.UniqueConstraint("project_id", "key", name="uq_test_case_fields_project_key"),
        sa.UniqueConstraint("project_id", "name_key", name="uq_test_case_fields_project_name"),
    )
    op.create_table(
        TEMPLATES,
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column("project_id", _uuid(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("name_key", sa.String(200), nullable=False),
        sa.Column("description", sa.String(500), nullable=True),
        sa.Column("test_type", sa.String(50), nullable=True),
        sa.Column("priority", sa.String(20), nullable=True),
        sa.Column("preconditions", sa.Text(), nullable=True),
        sa.Column("steps", postgresql.JSONB(), nullable=True),
        sa.Column("expected_result", sa.Text(), nullable=True),
        sa.Column("tags", postgresql.JSONB(), nullable=True),
        sa.Column("custom_fields", postgresql.JSONB(), nullable=True),
        *_stamps(),
        sa.UniqueConstraint("project_id", "name_key", name="uq_test_case_templates_project_name"),
    )
    op.add_column(CASES, sa.Column("custom_fields", postgresql.JSONB(), nullable=True))
    op.add_column(VERSIONS, sa.Column("custom_fields", postgresql.JSONB(), nullable=True))
    for key, description in _FLAGS:
        op.execute(sa.text(INSERT_SQL).bindparams(key=key, description=description))


def downgrade() -> None:
    for key, description in _FLAGS:
        op.execute(sa.text(DELETE_SQL).bindparams(key=key, description=description))
    op.drop_column(VERSIONS, "custom_fields")
    op.drop_column(CASES, "custom_fields")
    op.drop_table(TEMPLATES)
    op.drop_table(FIELDS)

"""Requirement records (TM-7 R1, R2, R3).

* ``requirements``: one row per requirement of a project. ``key`` is the key as
  first written, ``key_norm`` the same key through
  ``core/test_library_vocab.normalize_requirement_key`` (unique per project).
  ``source`` says where the record came from: ``manual``, ``knowledge_source``,
  ``generation_batch``, or ``test_case`` for one that exists because a test case
  links the key and nobody has changed it since. The ``tracker_*`` columns hold
  what the last look-up in Jira, GitHub or GitLab answered.
* ``test_case_requirement_links.requirement_id``: the record a link points to.
  NULL on the links that exist today: the backfill
  (``POST /admin/maintenance/backfill-requirements``) fills it, and nothing
  waits for that. The link keeps its own key, so the version before this one
  reads and writes it as it does now.
* ``test_baseline_items.requirement_links``: the links a case had when a
  baseline froze it, in the shape ``test_case_versions.requirement_links`` has.
  Linking a requirement saves no version, so the frozen version alone can miss
  a link. NULL on the baselines that exist: they are read by their versions.
* ``projects.requirement_tracker``: where the project's requirement keys are
  looked up. NULL, as on every existing project, means nowhere. The two columns
  beside it say when that last ran and what stopped it.
* The description of the flag ``test_case_requirement_traceability``, where
  nobody has changed it. Whether it is on stays as it is.

Additive: one empty table and five nullable columns. No row is rewritten here.

The downgrade drops the records, what was written in them and the links that
baselines froze. The links of the test cases keep their keys, titles and types.

Revision ID: 0310
Revises: 0309
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0310"
down_revision = "0309"
branch_labels = None
depends_on = None

TABLE = "requirements"
LINKS = "test_case_requirement_links"
BASELINE_ITEMS = "test_baseline_items"
LINK_INDEX = "ix_tcrl_requirement"
TRACKERS = "'jira', 'github', 'gitlab'"

FLAG = "test_case_requirement_traceability"
#: 0229's description, and the one that is true from here on.
DESCRIPTION_BEFORE = (
    "Requirement keys on test cases, uncovered-requirement gaps and the requirement coverage stat "
    "(TCL-06 lite: no matrix, no export, no Jira)."
)
DESCRIPTION_AFTER = (
    "Requirements: records with a title and status, the test cases that verify each one, and their results "
    "by release or baseline."
)


def _uuid() -> postgresql.UUID:
    return postgresql.UUID(as_uuid=True)


def _describe_flag(before: str, after: str) -> None:
    op.execute(
        sa.text("UPDATE feature_flags SET description = :after WHERE key = :key AND description = :before")
        .bindparams(key=FLAG, before=before, after=after)
    )


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column("project_id", _uuid(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("key", sa.String(200), nullable=False),
        sa.Column("key_norm", sa.String(200), nullable=False),
        sa.Column("title", sa.String(500), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        # requirement_vocab.STATUSES
        sa.Column("status", sa.String(20), nullable=False, server_default=sa.text("'active'")),
        # requirement_vocab.SOURCES
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("external_url", sa.String(1000), nullable=True),
        sa.Column("tracker", sa.String(20), nullable=True),
        sa.Column("tracker_title", sa.String(500), nullable=True),
        sa.Column("tracker_status", sa.String(100), nullable=True),
        sa.Column("tracker_url", sa.String(1000), nullable=True),
        sa.Column("tracker_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("tracker_error", sa.String(200), nullable=True),
        sa.Column("created_by_id", _uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("key_norm <> ''", name="ck_requirements_key_norm_nonempty"),
        sa.CheckConstraint("status IN ('active', 'retired')", name="ck_requirements_status"),
        sa.CheckConstraint(
            "source IN ('manual', 'test_case', 'generation_batch', 'knowledge_source')", name="ck_requirements_source",
        ),
        sa.CheckConstraint(f"tracker IN ({TRACKERS})", name="ck_requirements_tracker"),
        sa.UniqueConstraint("project_id", "key_norm", name="uq_requirements_project_key"),
    )
    op.add_column(LINKS, sa.Column(
        "requirement_id", _uuid(), sa.ForeignKey("requirements.id", ondelete="SET NULL"), nullable=True,
    ))
    op.add_column(BASELINE_ITEMS, sa.Column("requirement_links", postgresql.JSONB(none_as_null=True), nullable=True))
    op.add_column("projects", sa.Column("requirement_tracker", sa.String(20), nullable=True))
    op.add_column("projects", sa.Column("requirement_tracker_checked_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("projects", sa.Column("requirement_tracker_error", sa.String(200), nullable=True))
    op.create_check_constraint(
        "ck_projects_requirement_tracker", "projects", f"requirement_tracker IN ({TRACKERS})",
    )
    _describe_flag(DESCRIPTION_BEFORE, DESCRIPTION_AFTER)
    # The links table exists since 0229, so its new index is built concurrently.
    with op.get_context().autocommit_block():
        op.create_index(
            LINK_INDEX, LINKS, ["requirement_id"], postgresql_concurrently=True, if_not_exists=True,
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.drop_index(LINK_INDEX, table_name=LINKS, postgresql_concurrently=True, if_exists=True)
    _describe_flag(DESCRIPTION_AFTER, DESCRIPTION_BEFORE)
    op.drop_constraint("ck_projects_requirement_tracker", "projects", type_="check")
    op.drop_column("projects", "requirement_tracker_error")
    op.drop_column("projects", "requirement_tracker_checked_at")
    op.drop_column("projects", "requirement_tracker")
    op.drop_column(BASELINE_ITEMS, "requirement_links")
    op.drop_column(LINKS, "requirement_id")
    op.drop_table(TABLE)

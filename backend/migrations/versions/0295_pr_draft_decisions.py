"""Retain PR decisions and their timing independently of the audit log."""

from alembic import op
import sqlalchemy as sa

revision = "0295"
down_revision = "0294"
branch_labels = None
depends_on = None

TABLE = "managed_test_cases"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("pr_draft_decision", sa.String(12)))
    op.add_column(TABLE, sa.Column("pr_decided_at", sa.DateTime(timezone=True)))
    op.add_column(TABLE, sa.Column("pr_rejection_reason", sa.String(30)))
    # A historical free-form rejection has no measured category. Never infer one
    # from prose. The presence of a detached citation also proves acceptance.
    op.execute("""
        UPDATE managed_test_cases c SET pr_draft_decision = 'pending'
        FROM generation_batches b WHERE c.generation_batch_id = b.id
          AND c.project_id = b.project_id AND b.generation_mode = 'pull_request'
    """)
    op.execute("""
        UPDATE managed_test_cases c SET
          pr_draft_decision = CASE a.action WHEN 'generation_accepted' THEN 'accepted' ELSE 'rejected' END,
          pr_decided_at = a.created_at,
          pr_rejection_reason = CASE WHEN a.action = 'generation_rejected' AND
            a.reason IN ('not relevant', 'wrong expected result', 'already covered', 'too vague', 'not testable', 'other')
            THEN a.reason WHEN a.action = 'generation_rejected' THEN 'uncategorized' END
        FROM test_case_audit_logs a
        WHERE c.pr_draft_decision = 'pending' AND a.entity_type = 'test_case'
          AND c.id = a.entity_id AND c.project_id = a.project_id
          AND a.action IN ('generation_accepted', 'generation_rejected')
    """)
    op.execute("""
        UPDATE managed_test_cases c SET pr_draft_decision = 'accepted'
        WHERE c.pr_draft_decision = 'pending' AND EXISTS (
            SELECT 1 FROM generation_change_evidence e WHERE e.case_id = c.id AND e.snapshot_id IS NULL
        )
    """)
    op.create_check_constraint(
        "ck_mtc_pr_decision",
        TABLE,
        """
(pr_draft_decision IS NULL AND pr_decided_at IS NULL AND pr_rejection_reason IS NULL)
OR (pr_draft_decision IS NOT NULL AND (
    (pr_draft_decision = 'pending' AND pr_decided_at IS NULL AND pr_rejection_reason IS NULL)
 OR (pr_draft_decision = 'accepted' AND pr_rejection_reason IS NULL)
 OR (pr_draft_decision = 'rejected' AND pr_decided_at IS NOT NULL AND
     pr_rejection_reason IS NOT NULL AND pr_rejection_reason IN ('not relevant', 'wrong expected result', 'already covered',
                             'too vague', 'not testable', 'other', 'uncategorized'))
))
    """,
    )


def downgrade() -> None:
    op.drop_constraint("ck_mtc_pr_decision", TABLE, type_="check")
    for field in ("pr_rejection_reason", "pr_decided_at", "pr_draft_decision"):
        op.drop_column(TABLE, field)

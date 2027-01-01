"""Restore missing history and default suite links for completed live runs.

Only promote a suite when the project has no chosen default. Keep existing
owners, assignments, catalog choices and history. The existing periodic
assignment job can resolve old failures once the default is usable again.

Revision ID: 0326
Revises: 0325
"""
from alembic import op

revision = "0326"
down_revision = "0325"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Preserve each observation's original date so an upgrade cannot turn
    # a months-old sequence of runs into today's flaky tests.
    op.execute("""
        INSERT INTO test_case_history
            (id, test_case_id, test_run_id, test_fingerprint, status, duration_ms, failure_category, created_at)
        SELECT gen_random_uuid(), tc.id, tr.id, tc.test_fingerprint, tc.status,
               tc.duration_ms, tc.failure_category, tc.created_at
        FROM test_runs tr JOIN test_cases tc ON tc.test_run_id = tr.id
        WHERE tr.ingestion_source = 'live' AND tr.status <> 'IN_PROGRESS'
          AND NOT EXISTS (
              SELECT 1 FROM test_case_history h WHERE h.test_case_id = tc.id AND h.test_run_id = tr.id
          )
    """)

    # Restrict catalog repair to the projects whose default was blocked.
    # Link existing fingerprints in place, including cases a person moved
    # to another suite. Only the missing fingerprints need new catalog rows.
    op.execute("""
        WITH promoted AS (
            UPDATE test_suites s SET is_default = true, updated_at = now()
            FROM projects p
            WHERE s.project_id = p.id AND s.name = 'Default Suite (' || p.name || ')'
              AND NOT EXISTS (
                  SELECT 1 FROM test_suites d WHERE d.project_id = p.id AND d.is_default IS TRUE
              )
            RETURNING s.id, s.project_id, s.name, p.default_qa_lead_user_id
        ), seeded AS (
            INSERT INTO test_suite_owners (id, project_id, suite_name, owner_user_id)
            SELECT gen_random_uuid(), project_id, name, default_qa_lead_user_id
            FROM promoted WHERE default_qa_lead_user_id IS NOT NULL
            ON CONFLICT (project_id, suite_name) DO NOTHING
        ), missing AS (
            SELECT s.project_id, s.id AS suite_id, tc.id, tc.test_run_id, tc.test_fingerprint,
                   tc.test_name, tc.class_name, tc.created_at, c.id AS existing_id
            FROM promoted s
            JOIN test_runs tr ON tr.project_id = s.project_id
            JOIN test_cases tc ON tc.test_run_id = tr.id
            LEFT JOIN canonical_test_cases c ON c.project_id = s.project_id
                                           AND c.test_fingerprint = tc.test_fingerprint
            WHERE tr.ingestion_source = 'live' AND tr.status <> 'IN_PROGRESS'
              AND tc.canonical_test_case_id IS NULL AND COALESCE(tc.suite_name, '') = ''
        ), added AS (
            INSERT INTO canonical_test_cases
                (id, project_id, test_suite_id, test_fingerprint, test_name, class_name,
                 first_seen_run_id, last_seen_run_id)
            SELECT DISTINCT ON (project_id, test_fingerprint)
                   gen_random_uuid(), project_id, suite_id, test_fingerprint, test_name, class_name,
                   first_value(test_run_id) OVER (
                       PARTITION BY project_id, test_fingerprint ORDER BY created_at, id
                   ), test_run_id
            FROM missing WHERE existing_id IS NULL
            ORDER BY project_id, test_fingerprint, created_at DESC, id DESC
            RETURNING id, project_id, test_fingerprint
        )
        UPDATE test_cases tc SET canonical_test_case_id = COALESCE(m.existing_id, a.id)
        FROM missing m LEFT JOIN added a USING (project_id, test_fingerprint)
        WHERE tc.id = m.id AND tc.canonical_test_case_id IS NULL
    """)


def downgrade() -> None:
    """Keep repaired data. Older code reads these rows and cannot distinguish them from normal results."""

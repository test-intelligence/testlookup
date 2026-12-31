/**
 * Role names and one-line descriptions shown wherever a role is picked or shown (enterprise roles E00-S05).
 * A job role's line says what its permissions open TODAY, not what the role is for: most routes still ask for a rank.
 * `test_job_role_descriptions_match_the_routes.py` fails when a route starts to check another of their permissions.
 */
import { ASSIGNABLE_ROLES, JOB_ROLES, RANK_ROLES, type JobRole, type Role } from '@/types/permissions'

export interface RoleInfo {
  label: string
  description: string
}

export const ROLE_INFO: Record<Role, RoleInfo> = {
  ADMIN: { label: 'Admin', description: 'Runs the instance: users, SSO, flags, retention, integrations.' },
  QA_LEAD: { label: 'QA Lead', description: 'Owns quality for a project: quarantine, test-case approval, QA sign-off.' },
  QA_ENGINEER: { label: 'QA Engineer', description: 'Writes, runs and triages tests; files defects.' },
  TESTER: { label: 'Tester', description: 'Runs manual and acceptance tests assigned to them.' },
  VIEWER: { label: 'Viewer', description: 'Reads everything in their projects; changes nothing.' },
  RELEASE_MANAGER: {
    label: 'Release Manager',
    description: 'Assigns test plan runs, manages test environments and generates run comparison reports. Otherwise a Viewer; release changes need QA Lead.',
  },
  PROJECT_MANAGER: {
    label: 'Project Manager',
    description: 'Assigns and reopens test plan runs and manages test environments. Otherwise a Viewer.',
  },
  PRODUCT_MANAGER: {
    label: 'Product Manager',
    description: 'Writes requirements, assigns and runs test plan runs, and raises defects from failed results. Otherwise a Viewer.',
  },
  DEVELOPER: {
    label: 'Developer',
    description: 'Generates run comparison reports. Otherwise a Viewer; sending results and triage need QA Engineer.',
  },
  AGENT: { label: 'AI Agent', description: 'A registered AI agent: reads, analyses and files proposals a person approves.' },
}

export function roleLabel(role: string | null | undefined): string {
  return ROLE_INFO[role as Role]?.label ?? String(role ?? '')
}

/** Primary-role options for a person (never AGENT), ranks first. */
export const PERSON_ROLE_OPTIONS = ASSIGNABLE_ROLES.map((value) => ({ value, ...ROLE_INFO[value] }))

/** Extra-role options: the four job roles. */
export const EXTRA_ROLE_OPTIONS = JOB_ROLES.map((value) => ({ value, ...ROLE_INFO[value] }))

/** Short text for a role plus its extra roles, e.g. "QA Engineer + Release Manager". */
export function rolesSummary(role: string | null | undefined, extras: readonly string[] | null | undefined): string {
  const names = [roleLabel(role), ...(extras ?? []).map(roleLabel)]
  return names.filter(Boolean).join(' + ')
}

export function isJobRole(role: string | null | undefined): role is JobRole {
  return (JOB_ROLES as readonly string[]).includes(String(role))
}

export { RANK_ROLES }

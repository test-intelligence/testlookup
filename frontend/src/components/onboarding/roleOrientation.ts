/**
 * The first-sign-in card on Home (issue 987): three pages per role, for a
 * person who joins a deployment that already has data. The no-runs first-run
 * guide (`FirstRunGuide`) covers an empty project; nothing covered this one.
 *
 * The roles and what each one does first follow the guide's "Start here" table
 * (`content/guide/introduction.md`) and "Start here by role"
 * (`content/guide/workflows.md`). `guide` is the page that table names for the
 * role. Keep the two in step. Page names are the sidebar's (`navConfig.ts`)
 * and the Admin pages' (`settingsNav.ts`).
 */

export type OrientationRole = 'VIEWER' | 'TESTER' | 'QA_ENGINEER' | 'QA_LEAD' | 'ADMIN'

export interface OrientationLink {
  /** The page's name on screen. */
  label: string
  to: string
  /** What the person does there first. */
  what: string
}

export interface Orientation {
  /** "a QA engineer", as the guide's table writes it. */
  roleName: string
  links: readonly [OrientationLink, OrientationLink, OrientationLink]
  /** The guide page the "Start here" table names for this role. */
  guide: { label: string; to: string }
}

const WORKFLOWS = 'Step-by-step workflows'

export const ORIENTATION: Record<OrientationRole, Orientation> = {
  QA_ENGINEER: {
    roleName: 'a QA engineer',
    links: [
      { label: 'Runs', to: '/runs', what: 'Send a run and open it' },
      { label: 'Inbox', to: '/my-failures', what: 'Investigate the failed tests assigned to you' },
      { label: 'Flaky tests', to: '/flaky', what: 'Check a flaky test and its history' },
    ],
    guide: { label: WORKFLOWS, to: '/docs/workflows#as-a-qa-engineer' },
  },
  QA_LEAD: {
    roleName: 'a QA lead',
    links: [
      { label: 'Inbox → Approvals', to: '/my-failures?tab=approvals', what: 'Review run reports and decide quarantine requests' },
      { label: 'Releases', to: '/releases', what: 'Create a release and evaluate it' },
      { label: 'Reports', to: '/reports/summary', what: 'Share a summary report' },
    ],
    guide: { label: WORKFLOWS, to: '/docs/workflows#as-a-qa-lead' },
  },
  ADMIN: {
    roleName: 'an administrator',
    links: [
      { label: 'Projects', to: '/projects', what: 'Create the first project and add its members' },
      { label: 'AI configuration', to: '/settings/ai', what: 'Choose the analysis mode and a model provider' },
      { label: 'System health', to: '/settings/system-health', what: 'Check the services when an upload or an analysis fails' },
    ],
    guide: { label: WORKFLOWS, to: '/docs/workflows#as-an-administrator' },
  },
  VIEWER: {
    roleName: 'a viewer',
    links: [
      { label: 'Runs', to: '/runs', what: 'Read the latest runs and their results' },
      { label: 'Search', to: '/search', what: 'Find a failure you have seen before' },
      { label: 'Reports', to: '/reports/summary', what: 'Read or export a summary report' },
    ],
    guide: { label: 'Finding your way around', to: '/docs/navigation' },
  },
  // Not a row of the guide's table: a tester reads runs and failures and writes test cases.
  TESTER: {
    roleName: 'a tester',
    links: [
      { label: 'Test cases', to: '/test-management', what: 'Write and edit test cases' },
      { label: 'Runs', to: '/runs', what: 'Read the latest runs and their results' },
      { label: 'Failures', to: '/failures', what: 'Investigate a failed test' },
    ],
    guide: { label: 'Finding your way around', to: '/docs/navigation' },
  },
}

/**
 * This browser's note that the person already dismissed the card. The server
 * holds the dismissal (per user, `GET /api/v1/auth/me/dismissals`); this only
 * saves Home that request on every later load.
 */
export const ORIENTATION_SEEN_KEY = 'tl_first_sign_in_orientation_dismissed'

export function orientationSeenKey(userId: string): string {
  return `${ORIENTATION_SEEN_KEY}:${userId}`
}

export function isOrientationDismissedHere(userId: string | null | undefined): boolean {
  if (!userId) return false
  try {
    return localStorage.getItem(orientationSeenKey(userId)) === '1'
  } catch {
    return false
  }
}

export function rememberOrientationDismissed(userId: string | null | undefined): void {
  if (!userId) return
  try {
    localStorage.setItem(orientationSeenKey(userId), '1')
  } catch {
    /* storage blocked: Home asks the server again next time */
  }
}

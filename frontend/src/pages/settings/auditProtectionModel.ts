/** The words of the "Protection in the database" card on /settings/audit (TM-4 A6). */
import { serverReason } from '@/services/apiErrors'
import type { AuditProtection } from '@/types/auditProtection'
import { formatCompactDateTime } from '@/utils/formatters'

export const PROTECTION_TEXT = {
  heading: 'Protection in the database',
  explainer:
    'With the protection on, the database refuses every change to audit records, signatures and saved versions of test ' +
    'cases, test plans and test strategies, also from outside TestLookup. Records that reach their retention period ' +
    'are still removed.',
  turnOn: 'Turn on',
  turnOff: 'Turn off',
  working: 'Saving…',
  offTitle: 'Turn off the protection',
  offAbout:
    'Audit records and saved versions can then be changed directly in the database. Turn the protection on again as ' +
    'soon as the work is done. The reason is kept in the audit log.',
  offReason: 'For example: repair of a wrong import',
  isOn: 'The database protects the audit records.',
  isOff: 'The protection is off.',
  loadError: 'The state of the protection could not be loaded. Reload the page to try again.',
  couldNotChange: 'The protection could not be changed. Try again.',
} as const

/** What each protected table holds, in words. */
export const TABLE_WORDS: Record<string, string> = {
  settings_audit_log: 'changes of settings',
  access_audit_logs: 'changes of access',
  test_case_audit_logs: 'changes in test management',
  identity_events: 'sign-ins',
  test_signatures: 'signatures',
  audit_checkpoints: 'audit checkpoints',
  audit_prunings: 'removals after the retention period',
  test_case_versions: 'versions of test cases',
  test_plan_versions: 'versions of test plans',
  test_strategy_versions: 'versions of test strategies',
}

export type ProtectionTone = 'plain' | 'good' | 'warning'

function when(state: AuditProtection): string {
  const at = state.changed_at ? ` ${formatCompactDateTime(state.changed_at)}` : ''
  return `${at}${state.changed_by ? ` by ${state.changed_by}` : ''}`
}

/** Whether the button turns the protection on: also when only a part of it is in force. */
export const offersOn = (state: AuditProtection) => state.status !== 'on'

export function protectionLine(state: AuditProtection): { text: string; tone: ProtectionTone } {
  if (state.lifted) {
    const what = state.status === 'off' ? '' : ` for ${unprotectedWords(state)}`
    return { text: `Switched off in the database${what}, after it was turned on here${when(state)}.`, tone: 'warning' }
  }
  if (state.status === 'incomplete') return { text: `Off for ${unprotectedWords(state)}.`, tone: 'warning' }
  if (state.status === 'on') return { text: `On. Turned on${when(state)}.`, tone: 'good' }
  if (!state.changed_at) return { text: 'Off.', tone: 'plain' }
  return { text: `Off. Turned off${when(state)}${state.reason ? `: ${state.reason}` : '.'}`, tone: 'plain' }
}

/** The records without protection, in words. */
export function unprotectedWords(state: AuditProtection): string {
  const words = state.unprotected.map((table) => TABLE_WORDS[table] ?? table)
  return words.length < 2 ? words.join('') : `${words.slice(0, -1).join(', ')} and ${words[words.length - 1]}`
}

export const protectionRefusal = (error: unknown): string => serverReason(error) || PROTECTION_TEXT.couldNotChange

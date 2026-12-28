// The scopes the server enforces (backend/app/core/deps.py; re-audit N20,
// QA-R3-11, QA round 4, N31/N32): project:read for a read-only key (enterprise
// roles E01: it holds no write scope, so every write is refused), stream:write for
// live streaming, project:write for writes, project:admin for project
// administration (it implies project:write), ai for the routes that ask or
// generate with a language model (it lets a read-only key ask questions; the
// server can be set to require it), testcase:write and testplan:execute for a
// pipeline that writes test cases, or runs test plans, and nothing else (TM-8
// W3). A key with no scopes keeps full access. The server refuses any other scope name, so this list must match its
// vocabulary exactly (backend/tests/test_spa_permission_parity.py).
export const AVAILABLE_SCOPES = ['project:read', 'stream:write', 'project:write', 'project:admin', 'ai', 'testcase:write', 'testplan:execute']

/** What a key with this scope may do, shown under the choices for each one picked. */
export const SCOPE_HINTS: Record<string, string> = {
  'project:read': 'Read project data. Every change is refused.',
  'stream:write': 'Send test results.',
  'project:write': 'Change what a QA engineer can change: runs, triage, suites, test cases and test plans.',
  'project:admin': 'Everything a QA lead or an administrator can do. Includes project:read and project:write.',
  ai: 'Ask questions and generate with AI.',
  'testcase:write': 'Create, import and edit test cases. It cannot approve or delete them.',
  'testplan:execute': 'Start test plan runs and record results in them. It cannot close a run or change a plan.',
}

/** The two narrow scopes do not read: a command that looks a test case or a run up needs project:read as well. */
export const NEEDS_READ = 'Add project:read so commands can also look up test cases, plans and runs.'
const NARROW = ['testcase:write', 'testplan:execute']

export function scopeNotes(scopes: string[]): string[] {
  const notes = AVAILABLE_SCOPES.filter((scope) => scopes.includes(scope)).map((scope) => `${scope}: ${SCOPE_HINTS[scope]}`)
  const reads = scopes.includes('project:read') || scopes.includes('project:admin')
  return scopes.some((scope) => NARROW.includes(scope)) && !reads ? [...notes, NEEDS_READ] : notes
}

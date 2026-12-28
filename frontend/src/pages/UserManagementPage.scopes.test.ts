import { describe, expect, it } from 'vitest'
import { AVAILABLE_SCOPES, NEEDS_READ, SCOPE_HINTS, scopeNotes } from './keyScopeOptions'

// The server enforces these two scopes (backend/app/core/deps.py): a key that
// lists scopes but not project:admin is refused on project-administration
// routes. Without them in the picker, an admin could not mint such a key here.
describe('API key scope picker', () => {
  it('offers the scopes the server enforces', () => {
    expect(AVAILABLE_SCOPES).toContain('stream:write')
    expect(AVAILABLE_SCOPES).toContain('project:admin')
  })

  // A label the server does not check mints a key that reads as limited and
  // is not (QA round 4): offer only what is enforced.
  it('offers nothing the server does not enforce', () => {
    expect([...AVAILABLE_SCOPES].sort()).toEqual([
      'ai', 'project:admin', 'project:read', 'project:write', 'stream:write', 'testcase:write', 'testplan:execute',
    ])
  })

  it('says what each scope lets a key do', () => {
    expect(Object.keys(SCOPE_HINTS).sort()).toEqual([...AVAILABLE_SCOPES].sort())
  })

  // TM-8 W3: neither narrow scope reads, so a key with one of them alone cannot find a plan or a test case.
  it.each([
    [['testplan:execute'], true],
    [['stream:write', 'testcase:write'], true],
    [['testplan:execute', 'project:read'], false],
    [['testcase:write', 'project:admin'], false],
    [['stream:write'], false],
  ])('for %j the advice to add project:read is shown: %s', (scopes, shown) => {
    const notes = scopeNotes(scopes)
    expect(notes.includes(NEEDS_READ)).toBe(shown)
    expect(notes).toHaveLength(scopes.length + (shown ? 1 : 0))
  })
})

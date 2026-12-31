/**
 * A page that removes `?project=` from its own address must be one the scope line knows about
 * (`consumesProjectParam`). Otherwise the scope line writes the project back, the page removes it again, and a
 * removal that lands after the reader's next click puts the previous address back (pull request 1003: on the
 * Pull requests tab, "Later attempt" returned to the earlier attempt on CI).
 */
import { describe, expect, it } from 'vitest'
import { consumesProjectParam } from './scopeAddress'

const CODE = import.meta.glob('/src/**/*.{ts,tsx}', { query: '?raw', import: 'default', eager: true }) as Record<string, string>

/** Each file that removes the parameter, with an address its page is shown at. */
const KNOWN: Record<string, { pathname: string; search: string }> = {
  '/src/pages/ChatPage.tsx': { pathname: '/chat', search: '?prompt=why' },
  '/src/pages/test-management/PullRequestsTab.tsx': { pathname: '/test-management', search: '?tab=pull-requests&prBatch=b1' },
}

const REMOVES = /\.delete\(\s*(?:'project'|"project"|PROJECT_PARAM)\s*\)/

describe('pages that remove ?project= from their address', () => {
  const removers = Object.keys(CODE)
    .filter((file) => !/\.test\.tsx?$/.test(file) && file !== '/src/components/layout/scopeAddress.ts')
    .filter((file) => REMOVES.test(CODE[file]))
    .sort()

  it('are exactly the ones listed here', () => {
    expect(removers).toEqual(Object.keys(KNOWN).sort())
  })

  it.each(Object.entries(KNOWN))('%s: the scope line leaves the project alone at its address', (_file, at) => {
    expect(consumesProjectParam(at.pathname, new URLSearchParams(at.search))).toBe(true)
  })

  it('no other address is left alone', () => {
    expect(consumesProjectParam('/test-management', new URLSearchParams('?tab=plans'))).toBe(false)
    expect(consumesProjectParam('/test-management', new URLSearchParams(''))).toBe(false)
    expect(consumesProjectParam('/overview', new URLSearchParams(''))).toBe(false)
  })
})

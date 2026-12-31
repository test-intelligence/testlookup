import { beforeEach, describe, expect, it } from 'vitest'
import { readSourceFile } from '@/test/readSourceFile'
import { NAV_ITEMS } from '@/components/layout/navConfig'
import { SETTINGS_GROUPS } from '@/components/layout/settingsNav'
import {
  ORIENTATION, ORIENTATION_SEEN_KEY, isOrientationDismissedHere, orientationSeenKey, rememberOrientationDismissed,
  type OrientationRole,
} from './roleOrientation'

const ROLES: OrientationRole[] = ['VIEWER', 'TESTER', 'QA_ENGINEER', 'QA_LEAD', 'ADMIN']

describe('ORIENTATION (issue 987: three pages per role)', () => {
  it('has three different pages for every rank', () => {
    for (const role of ROLES) {
      const { links } = ORIENTATION[role]
      expect(links, role).toHaveLength(3)
      expect(new Set(links.map((l) => l.to)).size, role).toBe(3)
    }
  })

  it('names each page as the screen does: a sidebar label, an Admin page label, or Search', () => {
    const onScreen = new Map<string, string>()
    for (const item of NAV_ITEMS) onScreen.set(item.to, item.label)
    for (const group of SETTINGS_GROUPS) for (const item of group.items) onScreen.set(item.to, item.label)
    onScreen.set('/search', 'Search')
    for (const role of ROLES) {
      for (const link of ORIENTATION[role].links) {
        const path = link.to.split('?')[0]
        // "Inbox → Approvals": the page, then its tab.
        expect(link.label.split(' → ')[0], `${role}: ${link.to}`).toBe(onScreen.get(path))
      }
    }
  })

  it('sends each role to the guide page the "Start here" table names for it', async () => {
    const intro = await readSourceFile('src/content/guide/introduction.md')
    const rows = intro.split('\n').filter((line) => line.startsWith('| A'))
    const rowFor = (name: string) => rows.find((row) => row.toLowerCase().includes(`**${name}**`))
    const pairs: [OrientationRole, string][] = [
      ['QA_ENGINEER', 'qa engineer'], ['QA_LEAD', 'qa lead'], ['ADMIN', 'administrator'], ['VIEWER', 'viewer'],
    ]
    for (const [role, name] of pairs) {
      const row = rowFor(name)
      expect(row, `no "Start here" row for ${name}`).toBeTruthy()
      const { guide, roleName } = ORIENTATION[role]
      expect(row, `${role}: the table's link`).toContain(`[${guide.label}](${guide.to})`)
      expect(roleName.toLowerCase()).toContain(name)
    }
  })
})

describe('the browser\'s note of a dismissal', () => {
  beforeEach(() => {
    for (let i = localStorage.length - 1; i >= 0; i--) {
      const k = localStorage.key(i)
      if (k && k.startsWith(ORIENTATION_SEEN_KEY)) localStorage.removeItem(k)
    }
  })

  it('is kept per user: one person closing the card does not close it for the next on this browser', () => {
    expect(isOrientationDismissedHere('u-1')).toBe(false)
    rememberOrientationDismissed('u-1')
    expect(localStorage.getItem(orientationSeenKey('u-1'))).toBe('1')
    expect(isOrientationDismissedHere('u-1')).toBe(true)
    expect(isOrientationDismissedHere('u-2')).toBe(false)
  })

  it('without a user neither reads nor writes', () => {
    rememberOrientationDismissed(null)
    expect(isOrientationDismissedHere(null)).toBe(false)
    expect(localStorage.length === 0 || [...Array(localStorage.length).keys()].every((i) => !localStorage.key(i)?.startsWith(ORIENTATION_SEEN_KEY))).toBe(true)
  })
})

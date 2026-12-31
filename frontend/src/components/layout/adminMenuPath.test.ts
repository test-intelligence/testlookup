import { describe, expect, it } from 'vitest'

import { ADMIN_LABEL, adminMenuPath } from './adminMenuPath'
import { ADMIN_ITEM } from './navConfig'
import { SETTINGS_GROUPS } from './settingsNav'

describe('adminMenuPath', () => {
  it('writes the path as the screen shows it: Admin, the group, the item', () => {
    expect(adminMenuPath('billing')).toBe('Admin → AI → LLM cost budget')
    expect(adminMenuPath('feature-flags')).toBe('Admin → System → Feature flags')
    expect(adminMenuPath('my-api-keys')).toBe('Admin → Account → My API keys')
  })

  it('has a path for every item of the Admin menu', () => {
    for (const group of SETTINGS_GROUPS) {
      for (const item of group.items) {
        expect(adminMenuPath(item.id)).toBe(`Admin → ${group.label} → ${item.label}`)
      }
    }
  })

  it('uses the sidebar item\'s own label, and does not import navConfig (a lazy page importing it grows the first-load bundle)', async () => {
    expect(ADMIN_LABEL).toBe(ADMIN_ITEM.label)
    const source = (await import('./adminMenuPath.ts?raw')).default as string
    expect(source).not.toMatch(/from '\.\/navConfig'/)
  })

  it('names the menu alone for an id that is not in it', () => {
    expect(adminMenuPath('no-such-page')).toBe('Admin')
  })
})

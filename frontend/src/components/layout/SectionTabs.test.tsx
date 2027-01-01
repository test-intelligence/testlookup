import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import SectionTabs from './SectionTabs'

const perms = vi.hoisted(() => ({ canAccessManagement: true, canReadReleases: true }))
vi.mock('@/hooks/usePermissions', () => ({ usePermissions: () => perms }))
const chat = vi.hoisted(() => ({ enabled: false }))
vi.mock('./useChatEnabled', () => ({ useChatEnabled: () => chat.enabled }))
beforeEach(() => {
  chat.enabled = false
  perms.canAccessManagement = true
  perms.canReadReleases = true
})

function tabsAt(path: string): { labels: string[]; active: string | null } {
  render(
    <MemoryRouter initialEntries={[path]}>
      <SectionTabs />
    </MemoryRouter>,
  )
  const links = [...document.querySelectorAll('[data-route-tab]')]
  return {
    labels: links.map((a) => a.textContent ?? ''),
    active: document.querySelector('[data-route-tab][aria-current="page"]')?.textContent ?? null,
  }
}

describe('SectionTabs (UX redesign P1)', () => {
  it.each([
    ['/runs', ['History', 'Live', 'Compare'], 'History'],
    ['/runs/r1', ['History', 'Live', 'Compare'], 'History'],
    ['/runs/compare', ['History', 'Live', 'Compare'], 'Compare'],
    ['/live', ['History', 'Live', 'Compare'], 'Live'],
    ['/coverage', ['Trends', 'Coverage', 'Explorer'], 'Coverage'],
    ['/deep-investigate/r1', ['Failures', 'Defects', 'Root cause'], 'Root cause'],
    ['/value-metrics', ['Summary', 'Value'], 'Value'],
    ['/policies', ['Releases', 'Gate policies'], 'Gate policies'],
  ])('%s: the section tabs, with the page active', (path, labels, active) => {
    expect(tabsAt(path)).toEqual({ labels, active })
  })

  it.each(['/overview', '/suites', '/coverage/suite', '/release-gate', '/search', '/settings/ai', '/docs', '/flaky', '/my-failures', '/reviews'])(
    '%s: a single-page place, or no place: no tabs',
    (path) => {
      render(
        <MemoryRouter initialEntries={[path]}>
          <SectionTabs />
        </MemoryRouter>,
      )
      expect(screen.queryByRole('navigation')).toBeNull()
    },
  )

  describe('the entry for using the AI features (issue 991)', () => {
    it.each([
      ['/chat', 'Ask AI'],
      ['/agents', 'Pipeline runs'],
      ['/agents/run/r1', 'Pipeline runs'],
    ])('%s where the chat can run: Ask AI and Pipeline runs, with %s active, for every role', (path, active) => {
      chat.enabled = true
      perms.canAccessManagement = false
      perms.canReadReleases = false
      expect(tabsAt(path)).toEqual({ labels: ['Ask AI', 'Pipeline runs'], active })
    })

    it.each(['/agents', '/chat'])('%s where the chat cannot run: no tab that would lead to a page that refuses', (path) => {
      expect(tabsAt(path).labels).toEqual([])
    })

    it('the Workflow editor is configuration: no tabs, with or without the chat', () => {
      chat.enabled = true
      expect(tabsAt('/agents/workflows').labels).toEqual([])
    })
  })

  it("a QA engineer reads Releases but is not offered Gate policies, so one tab is no tabs (D-118)", () => {
    perms.canAccessManagement = false
    expect(tabsAt('/releases').labels).toEqual([])
  })

  it('a viewer or tester is shown no Releases tabs (D-118)', () => {
    perms.canAccessManagement = false
    perms.canReadReleases = false
    expect(tabsAt('/releases').labels).toEqual([])
    expect(tabsAt('/policies').labels).toEqual([])
  })
})

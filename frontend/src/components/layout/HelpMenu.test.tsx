import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { useHelpStore } from '@/store/helpStore'
import HelpMenu from './HelpMenu'

vi.mock('./AppVersionBadge', () => ({ default: () => <div data-stub="app-version">v9.9.9</div> }))

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <HelpMenu />
    </MemoryRouter>,
  )
}

afterEach(() => {
  act(() => useHelpStore.getState().close())
})

describe('HelpMenu (UX redesign P1)', () => {
  it('"Help for this page" opens the topic mapped to the current route', async () => {
    renderAt('/defects')
    fireEvent.click(screen.getByRole('button', { name: 'Help' }))
    // The items load when the menu is first opened (only the button is in the eager bundle).
    fireEvent.click(await screen.findByRole('menuitem', { name: /Help for this page/ }))
    expect(screen.queryByRole('menuitem', { name: /Help for this page/ })).toBeNull()
    // The topic map loads on this click (kept off the eager bundle).
    await waitFor(() =>
      expect(useHelpStore.getState()).toMatchObject({ topic: 'failure-analysis', anchor: 'promoting-to-a-defect' }),
    )
  })

  it('lists the guides that left the sidebar, and loads the build line when opened', async () => {
    renderAt('/runs')
    expect(screen.queryByText('v9.9.9')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Help' }))
    const hrefs = (await screen.findAllByRole('menuitem')).map((el) => el.getAttribute('href')).filter(Boolean)
    expect(hrefs).toEqual(['/getting-started', '/docs/workflows', '/docs', '/docs/charts', '/docs/troubleshooting'])
    // The task recipes are the guide's one task-based page: reachable from every page, by name.
    expect(screen.getByRole('menuitem', { name: 'Step-by-step workflows' })).toHaveAttribute('href', '/docs/workflows')
    expect(await screen.findByText('v9.9.9')).toBeInTheDocument()
  })
})

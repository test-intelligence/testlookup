import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { useAuthStore } from '@/store/authStore'
import { ALL_PROJECTS_ID, useProjectStore } from '@/store/projectStore'
import RoleOrientationCard from './RoleOrientationCard'
import { ORIENTATION_SEEN_KEY, orientationSeenKey } from './roleOrientation'

const { http, toastError } = vi.hoisted(() => ({
  http: {
    getData: vi.fn(),
    postData: vi.fn(),
  },
  toastError: vi.fn(),
}))

vi.mock('@/services/http', () => ({
  getData: (...args: unknown[]) => http.getData(...args),
  postData: (...args: unknown[]) => http.postData(...args),
}))
vi.mock('react-hot-toast', () => ({ default: { error: toastError, success: vi.fn() } }))

const KEY = 'first_sign_in_orientation'
const URL = '/api/v1/auth/me/dismissals'

function signInAs(role: string, id = `u-${role}`) {
  useAuthStore.setState({ user: { id, role } as never })
}

function renderCard() {
  return render(
    <SWRConfig value={{ provider: () => new Map() }}>
      <MemoryRouter>
        <RoleOrientationCard />
      </MemoryRouter>
    </SWRConfig>,
  )
}

const links = (card: HTMLElement) =>
  within(within(card).getByRole('list')).getAllByRole('link').map((a) => [a.textContent?.trim(), a.getAttribute('href')])

describe('RoleOrientationCard (issue 987: a first sign-in orientation per role)', () => {
  beforeEach(() => {
    http.getData.mockReset()
    http.postData.mockReset()
    toastError.mockReset()
    http.getData.mockResolvedValue({ dismissed: [] })
    for (let i = localStorage.length - 1; i >= 0; i--) {
      const k = localStorage.key(i)
      if (k && k.startsWith(ORIENTATION_SEEN_KEY)) localStorage.removeItem(k)
    }
    // One project selected, so no link carries the "pick a project" note.
    useProjectStore.setState({ activeProjectId: 'p1', activeProject: { id: 'p1', name: 'Payments' } as never })
  })
  afterEach(() => {
    useAuthStore.setState({ user: null })
    useProjectStore.setState({ activeProjectId: ALL_PROJECTS_ID, activeProject: null })
  })

  it.each([
    ['QA_ENGINEER', 'Where to start as a QA engineer', [['Runs', '/runs'], ['Inbox', '/my-failures'], ['Flaky tests', '/flaky']], '/docs/workflows#as-a-qa-engineer'],
    ['QA_LEAD', 'Where to start as a QA lead', [['Inbox → Approvals', '/my-failures?tab=approvals'], ['Releases', '/releases'], ['Reports', '/reports/summary']], '/docs/workflows#as-a-qa-lead'],
    ['ADMIN', 'Where to start as an administrator', [['Projects', '/projects'], ['AI configuration', '/settings/ai'], ['System health', '/settings/system-health']], '/docs/workflows#as-an-administrator'],
    ['VIEWER', 'Where to start as a viewer', [['Runs', '/runs'], ['Search', '/search'], ['Reports', '/reports/summary']], '/docs/navigation'],
    ['TESTER', 'Where to start as a tester', [['Test cases', '/test-management'], ['Runs', '/runs'], ['Failures', '/failures']], '/docs/navigation'],
  ])('%s: three pages for the role, Help → Getting started, and the role\'s guide page', async (role, title, expected, guide) => {
    signInAs(role as string)
    renderCard()
    const card = await screen.findByTestId('role-orientation-card')
    expect(within(card).getByRole('heading', { name: title as string })).toBeInTheDocument()
    expect(links(card)).toEqual(expected)
    expect(within(card).getByRole('link', { name: 'Help → Getting started' })).toHaveAttribute('href', '/getting-started')
    expect(within(card).getByText(/Guide for your role/).querySelector('a')).toHaveAttribute('href', guide as string)
    expect(http.getData).toHaveBeenCalledWith(URL, { suppressToast: true })
  })

  it('draws nothing until the server has answered, and nothing when it says the card was dismissed', async () => {
    signInAs('QA_ENGINEER')
    http.getData.mockResolvedValue({ dismissed: [KEY] })
    renderCard()
    expect(screen.queryByTestId('role-orientation-card')).toBeNull()
    await waitFor(() => expect(localStorage.getItem(orientationSeenKey('u-QA_ENGINEER'))).toBe('1'))
    expect(screen.queryByTestId('role-orientation-card')).toBeNull()
  })

  it('a browser that knows the card was dismissed asks the server nothing', () => {
    signInAs('QA_ENGINEER')
    localStorage.setItem(orientationSeenKey('u-QA_ENGINEER'), '1')
    renderCard()
    expect(screen.queryByTestId('role-orientation-card')).toBeNull()
    expect(http.getData).not.toHaveBeenCalled()
  })

  it('the note is per user: the next person on this browser still gets the card', async () => {
    localStorage.setItem(orientationSeenKey('u-first'), '1')
    signInAs('VIEWER', 'u-second')
    renderCard()
    expect(await screen.findByTestId('role-orientation-card')).toBeInTheDocument()
  })

  it('draws nothing and raises no toast when the read fails', async () => {
    signInAs('QA_ENGINEER')
    http.getData.mockRejectedValue(new Error('down'))
    renderCard()
    await waitFor(() => expect(http.getData).toHaveBeenCalled())
    expect(screen.queryByTestId('role-orientation-card')).toBeNull()
    expect(toastError).not.toHaveBeenCalled()
  })

  it('without a signed-in user asks nothing and draws nothing', () => {
    useAuthStore.setState({ user: null })
    renderCard()
    expect(screen.queryByTestId('role-orientation-card')).toBeNull()
    expect(http.getData).not.toHaveBeenCalled()
  })

  it('Dismiss saves the dismissal for the user on the server, hides the card and notes it in this browser', async () => {
    signInAs('QA_LEAD')
    http.postData.mockResolvedValue({ dismissed: [KEY] })
    renderCard()
    const card = await screen.findByTestId('role-orientation-card')
    fireEvent.click(within(card).getByRole('button', { name: 'Dismiss where to start' }))
    await waitFor(() => expect(screen.queryByTestId('role-orientation-card')).toBeNull())
    expect(http.postData).toHaveBeenCalledWith(URL, { dismissal_key: KEY })
    await waitFor(() => expect(localStorage.getItem(orientationSeenKey('u-QA_LEAD'))).toBe('1'))
    expect(toastError).not.toHaveBeenCalled()
  })

  it('when the server does not take the dismissal the card comes back, with a toast, and nothing is noted', async () => {
    signInAs('QA_LEAD')
    http.postData.mockRejectedValue(new Error('down'))
    renderCard()
    const card = await screen.findByTestId('role-orientation-card')
    fireEvent.click(within(card).getByRole('button', { name: 'Dismiss where to start' }))
    await waitFor(() => expect(toastError).toHaveBeenCalledWith('Could not save your preference'))
    expect(await screen.findByTestId('role-orientation-card')).toBeInTheDocument()
    expect(localStorage.getItem(orientationSeenKey('u-QA_LEAD'))).toBeNull()
  })

  it('in All Projects a page that shows one project at a time says so beside its link', async () => {
    useProjectStore.setState({ activeProjectId: ALL_PROJECTS_ID, activeProject: null })
    signInAs('QA_ENGINEER')
    renderCard()
    const card = await screen.findByTestId('role-orientation-card')
    const flaky = within(card).getByRole('link', { name: /Flaky tests/ }).closest('li') as HTMLElement
    expect(flaky).toHaveTextContent('pick a project')
  })
})

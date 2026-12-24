/**
 * Which report sections each role may receive (a manager's card), and what a
 * change there does to the reader's own card beside it. Both read a small
 * in-memory server.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { emailReportContent, type ReportSection } from '@/services/emailReportContent'
import { useAuthStore } from '@/store/authStore'
import { useProjectStore } from '@/store/projectStore'
import EmailReportContentCard from './EmailReportContentCard'

vi.mock('@/services/emailReportContent', async (original) => ({
  ...(await original<object>()), emailReportContent: { personal: vi.fn(), savePersonal: vi.fn(), roles: vi.fn(), saveRole: vi.fn() },
}))

const service = vi.mocked(emailReportContent)
const initialAuth = useAuthStore.getState()
const initialProject = useProjectStore.getState()
const SUPPORTED: ReportSection[] = ['project', 'results', 'failures']
/** What the server holds: each role's sections, and this reader's own choice (null = the role's). */
let allowed: Record<string, ReportSection[]>
let own: ReportSection[] | null
const roles = () => ({ roles: Object.entries(allowed).map(([role, sections]) => ({ role, allowed_sections: sections, supported_sections: SUPPORTED })) })
const personal = () => ({
  roles: ['VIEWER'], available_sections: allowed.VIEWER, selected_sections: own ?? allowed.VIEWER, using_defaults: own === null, can_manage_roles: true,
})

beforeEach(() => {
  vi.resetAllMocks()
  useAuthStore.setState({ user: { id: 'me' } as never })
  useProjectStore.setState({ activeProjectId: 'p1', activeProject: { id: 'p1', name: 'Checkout' } as never })
  allowed = { VIEWER: ['project'], QA_LEAD: ['project', 'results', 'failures'] }
  own = null
  service.roles.mockImplementation(async () => roles())
  service.saveRole.mockImplementation(async (_project, role, sections) => { allowed = { ...allowed, [role]: sections }; return roles() })
  service.personal.mockImplementation(async () => personal())
  service.savePersonal.mockImplementation(async (_project, sections) => { own = sections; return personal() })
})
afterEach(() => {
  useAuthStore.setState(initialAuth)
  useProjectStore.setState(initialProject)
})

const NAMES = { roles: 'Email report sections by role', mine: 'My email report sections' }
const show = (...cards: (keyof typeof NAMES)[]) => {
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}><MemoryRouter>
      {cards.map((c) => <EmailReportContentCard key={c} manageRoles={c === 'roles'} />)}
    </MemoryRouter></SWRConfig>,
  )
  for (const c of cards) fireEvent.click(screen.getByRole('button', { name: NAMES[c] }))
}
const card = (name: keyof typeof NAMES) => within(screen.getByRole('region', { name: NAMES[name] }))
const ticked = (name: keyof typeof NAMES) => card(name).getAllByRole('checkbox').filter((b) => (b as HTMLInputElement).checked).map((b) => b.parentElement?.textContent)
const pick = (role: string) => fireEvent.change(card('roles').getByRole('combobox'), { target: { value: role } })
const click = (name: keyof typeof NAMES, button: string) => fireEvent.click(card(name).getByRole('button', { name: button }))

describe('sections by role', () => {
  it('saves the chosen role’s sections, in the report’s order, and the reader’s own card follows', async () => {
    show('roles', 'mine')
    await card('roles').findByRole('combobox')
    await card('mine').findByText('Viewer · Using role defaults')
    expect(card('mine').queryByLabelText('Test result totals')).not.toBeInTheDocument()
    pick('QA_LEAD')
    expect(ticked('roles')).toEqual(['Project details', 'Test result totals', 'Failing tests and diagnostics'])
    pick('VIEWER')
    expect(ticked('roles')).toEqual(['Project details'])
    expect(card('roles').getByRole('button', { name: 'Save sections' })).toBeDisabled()

    fireEvent.click(card('roles').getByLabelText('Failing tests and diagnostics'))
    fireEvent.click(card('roles').getByLabelText('Test result totals'))
    click('roles', 'Save sections')
    expect(await card('roles').findByText('Report settings saved.')).toBeInTheDocument()
    expect(service.saveRole).toHaveBeenCalledWith('p1', 'VIEWER', ['project', 'results', 'failures'])
    expect(await card('mine').findByLabelText('Test result totals')).toBeChecked()
    // The other role is as it was.
    pick('QA_LEAD')
    expect(ticked('roles')).toHaveLength(3)
    expect(card('roles').queryByText('Report settings saved.')).not.toBeInTheDocument()
    fireEvent.click(card('roles').getByLabelText('Project details'))
    click('roles', 'Save sections')
    await card('roles').findByText('Report settings saved.')
    expect(allowed).toEqual({ VIEWER: ['project', 'results', 'failures'], QA_LEAD: ['results', 'failures'] })
  })

  it('a refusal is shown, keeps the ticks, and goes away with the next change', async () => {
    service.saveRole.mockRejectedValue(new Error('no'))
    show('roles')
    fireEvent.click(await card('roles').findByLabelText('Test result totals'))
    click('roles', 'Save sections')
    expect(await card('roles').findByRole('alert')).toHaveTextContent('Could not save report settings. Try again.')
    expect(ticked('roles')).toEqual(['Project details', 'Test result totals'])
    fireEvent.click(card('roles').getByLabelText('Test result totals'))
    expect(card('roles').queryByRole('alert')).not.toBeInTheDocument()
  })

  it('that cannot be read are asked for again with Retry; none at all is said', async () => {
    service.roles.mockRejectedValueOnce(new Error('no'))
    allowed = {}
    show('roles')
    fireEvent.click(within(await card('roles').findByRole('alert')).getByRole('button'))
    expect(await card('roles').findByText('No report roles are available.')).toBeInTheDocument()
    expect(service.roles).toHaveBeenLastCalledWith('p1')
  })
})

describe('my own sections', () => {
  it('“Use role defaults” gives the choice back to the role, and drops a tick not saved yet', async () => {
    own = []
    allowed.VIEWER = ['project', 'results']
    show('mine')
    await card('mine').findByText('Viewer · Using your selection')
    fireEvent.click(card('mine').getByLabelText('Test result totals'))
    click('mine', 'Use role defaults')
    expect(await card('mine').findByText('Viewer · Using role defaults')).toBeInTheDocument()
    expect(service.savePersonal).toHaveBeenCalledWith('p1', null)
    expect(ticked('mine')).toEqual(['Project details', 'Test result totals'])
    expect(card('mine').getByRole('button', { name: 'Use role defaults' })).toBeDisabled()
    expect(card('mine').getByRole('link', { name: 'Manage sections by role' })).toHaveAttribute('href', '/settings/notifications')
  })

  it('that cannot be read are asked for again with Retry', async () => {
    service.personal.mockRejectedValueOnce(new Error('no'))
    show('mine')
    fireEvent.click(within(await card('mine').findByRole('alert')).getByRole('button'))
    await waitFor(() => expect(ticked('mine')).toEqual(['Project details']))
  })
})

/**
 * Registering, keying and revoking an AI agent: what the choices send, what a
 * refusal leaves open, and what the list says once it has been read again.
 * The service is a small in-memory server.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { agentPrincipalsService } from '@/services/agentPrincipalsService'
import { userManagementService } from '@/services/userManagementService'
import { useAuthStore } from '@/store/authStore'
import { useProjectStore } from '@/store/projectStore'
import type { AgentPrincipal } from '@/types/agentPrincipals'
import AgentIdentitiesPanel from './AgentIdentitiesPanel'

vi.mock('@/services/agentPrincipalsService', () => ({ agentPrincipalsService: { list: vi.fn(), register: vi.fn(), revoke: vi.fn(), mintKey: vi.fn(), revokeAll: vi.fn() } }))
vi.mock('@/services/userManagementService', () => ({ userManagementService: { listUsers: vi.fn() } }))
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))

const service = vi.mocked(agentPrincipalsService)
const initialAuth = useAuthStore.getState()
const initialProject = useProjectStore.getState()
const agent = (id: string, name: string, more: Partial<AgentPrincipal> = {}): AgentPrincipal => ({
  id, name, username: id, purpose: null, sponsor_user_id: 'u1', sponsor_username: 'sam', sponsor_active: true, is_active: true,
  expires_at: '2099-01-01T00:00:00Z', created_at: null, active_key_count: 0, last_used_at: null,
  projects: [{ project_id: 'p1', project_name: 'Payments', permissions: [] }, { project_id: 'p2', project_name: 'Mobile', permissions: [] }], ...more,
})
const change = (id: string, more: (a: AgentPrincipal) => Partial<AgentPrincipal>) => { stored = stored.map((a) => (a.id === id ? { ...a, ...more(a) } : a)) }
let stored: AgentPrincipal[]
const refusal = (detail?: unknown) => ({ response: { data: { detail } } })

beforeEach(() => {
  vi.resetAllMocks()
  useAuthStore.setState({ user: { id: 'me', role: 'ADMIN' } as never })
  useProjectStore.setState({ projects: [{ id: 'p1', name: 'Payments' }, { id: 'p2', name: 'Mobile' }] as never })
  stored = [agent('a1', 'Triage bot'), agent('a2', 'Report bot')]
  vi.mocked(userManagementService.listUsers).mockResolvedValue([{ id: 'u1', username: 'sam', full_name: null }] as never)
  service.list.mockImplementation(async () => stored)
  service.register.mockImplementation(async (sent) => { stored = [...stored, agent('a3', sent.name)]; return stored[2] })
  service.revoke.mockImplementation(async (id) => { change(id, () => ({ is_active: false })); return stored[0] })
  service.revokeAll.mockImplementation(async () => { stored = stored.map((a) => ({ ...a, is_active: false })); return { revoked_agents: 2, revoked_keys: 3 } })
  service.mintKey.mockImplementation(async (id, sent) => {
    change(id, (a) => ({ active_key_count: a.active_key_count + 1 }))
    return { id: 'k1', name: sent.name, key_hint: 'made', scopes: sent.scopes, project_id: sent.project_id, expires_at: '2026-04-02T00:00:00Z', raw_key: 'made-up-key' }
  })
})
afterEach(() => {
  useAuthStore.setState(initialAuth)
  useProjectStore.setState(initialProject)
})

const show = async (ready: string | RegExp = 'Triage bot') => {
  render(<SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}><AgentIdentitiesPanel /></SWRConfig>)
  await screen.findByText(ready)
}
const row = (id = 'a1') => within(screen.getByTestId(`agent-row-${id}`))
const click = (name: string, scope: Pick<typeof screen, 'getByRole'> = screen) => fireEvent.click(scope.getByRole('button', { name }))
const type = (label: string | RegExp, value: string, scope: Pick<typeof screen, 'getByLabelText'> = screen) => fireEvent.change(scope.getByLabelText(label), { target: { value } })
const tick = (label: string) => fireEvent.click(screen.getByLabelText(label))

describe('registering', () => {
  const fill = async () => {
    await show()
    click('Register an agent')
    await screen.findByRole('option', { name: 'sam' })
    type('Name', ' Fixer ')
    type('Purpose', ' Fixes ')
    type(/^Sponsor/, 'u1')
    tick('Payments')
    tick('Mobile')
    tick('Payments')
  }
  const button = () => screen.getByRole('button', { name: 'Register agent' })

  it('sends what is ticked in the end, and the agent joins the list', async () => {
    await fill()
    type(/^Stops working after/, '365')
    click('Register agent')
    expect(await screen.findByText('Fixer')).toBeInTheDocument()
    expect(service.register).toHaveBeenCalledWith({ name: 'Fixer', purpose: 'Fixes', sponsor_user_id: 'u1', project_ids: ['p2'], permissions: [], expires_days: 365 })
    expect(screen.queryByTestId('agent-register-form')).not.toBeInTheDocument()
  })

  it.each([['0', false], ['1', true], ['365', true], ['366', false]])('for %s days can be sent: %s', async (days, allowed) => {
    await fill()
    type(/^Stops working after/, days)
    expect((button() as HTMLButtonElement).disabled).toBe(!allowed)
  })

  it('says that the people could not be read, and Retry fills the list', async () => {
    vi.mocked(userManagementService.listUsers).mockRejectedValueOnce(new Error('no'))
    await show()
    click('Register an agent')
    const sponsor = screen.getByLabelText(/^Sponsor/)
    expect(await screen.findByRole('alert')).toHaveTextContent(/^The people who can sponsor an agent could not be read\./)
    expect(within(sponsor).getAllByRole('option')).toHaveLength(1)
    click('Retry')
    expect(await within(sponsor).findByRole('option', { name: 'sam' })).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('needs at least one project', async () => {
    await fill()
    tick('Mobile')
    expect(button()).toBeDisabled()
  })

  it('refused keeps the form and says why; Cancel closes it', async () => {
    service.register.mockRejectedValue(refusal(' Sam has no access to Mobile '))
    await fill()
    click('Register agent')
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Sam has no access to Mobile'))
    expect(screen.getByLabelText('Name')).toHaveValue(' Fixer ')
    expect(button()).toBeEnabled()
    click('Cancel')
    expect(screen.queryByTestId('agent-register-form')).not.toBeInTheDocument()
  })
})

describe('a key', () => {
  it('is for the project, scopes and days chosen, is shown once, and is counted', async () => {
    await show()
    click('New key', row())
    type('Project', 'p2', row())
    fireEvent.click(row().getByLabelText('project:write'))
    fireEvent.click(row().getByLabelText('project:read'))
    type(/^Expires after/, '30', row())
    click('Create key', row())
    expect(await row().findByText('made-up-key')).toBeInTheDocument()
    expect(service.mintKey).toHaveBeenCalledWith('a1', { project_id: 'p2', name: 'Triage bot key', scopes: ['project:write'], expires_days: 30 })
    expect(await row().findByText(/^1 active key ·/)).toBeInTheDocument()
    click('Done', row())
    expect(screen.queryByText('made-up-key')).not.toBeInTheDocument()
  })

  it.each([
    ['no scope', () => fireEvent.click(row().getByLabelText('project:read'))],
    ['more than 30 days', () => type(/^Expires after/, '31', row())],
    ['no days', () => type(/^Expires after/, '', row())],
  ])('with %s cannot be made', async (_what, choose) => {
    await show()
    click('New key', row())
    choose()
    expect(row().getByRole('button', { name: 'Create key' })).toBeDisabled()
  })

  it.each([
    ['with fields that are wrong', [{ msg: 'should be at most 30' }], 'Validation error: should be at most 30'],
    ['without a reason', undefined, 'Could not create the key'],
  ])('refused %s says so and keeps the form; Cancel closes it', async (_what, detail, sentence) => {
    service.mintKey.mockRejectedValue(refusal(detail))
    await show()
    click('New key', row())
    click('Create key', row())
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(sentence))
    click('Cancel', row())
    expect(screen.queryByTestId('agent-key-form')).not.toBeInTheDocument()
  })

  const minted = async () => { await show(); click('New key', row()); click('Create key', row()); await row().findByText('made-up-key') }
  it('is put on the clipboard by Copy', async () => {
    const writeText = vi.fn(async () => {})
    vi.stubGlobal('isSecureContext', true)
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } })
    try {
      await minted()
      click('Copy', row())
      await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Key copied'))
      expect(writeText).toHaveBeenCalledWith('made-up-key')
    } finally {
      Reflect.deleteProperty(navigator, 'clipboard')
      vi.unstubAllGlobals()
    }
  })

  it('still on the screen cannot be replaced by the next one before Done', async () => {
    await minted()
    expect(row().queryByRole('button', { name: 'New key' })).not.toBeInTheDocument()
    click('Done', row())
    expect(row().getByRole('button', { name: 'New key' })).toBeInTheDocument()
  })

  // A browser gives a page served over plain http no clipboard; this test has none either.
  it('that could not be copied is not announced as copied', async () => {
    await minted()
    click('Copy', row())
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Clipboard access denied — copy manually'))
    expect(toast.success).not.toHaveBeenCalledWith('Key copied')
    expect(row().getByText('made-up-key')).toBeInTheDocument()
  })
})

describe('revoking', () => {
  const why = () => screen.getByRole('textbox', { name: /Why/ })
  const because = (reason: string) => fireEvent.change(why(), { target: { value: reason } })

  it('one agent sends the reason, and only that agent stops', async () => {
    await show()
    click('Revoke', row())
    expect(screen.getByRole('button', { name: 'Revoke agent' })).toBeDisabled()
    because(' leaked key ')
    click('Revoke agent')
    expect(await row().findByText('Revoked')).toBeInTheDocument()
    expect(service.revoke).toHaveBeenCalledWith('a1', 'leaked key')
    expect(row().queryByRole('button')).not.toBeInTheDocument()
    expect(row('a2').getByText('Active')).toBeInTheDocument()
  })

  it('all of them says how many, and the switch goes away', async () => {
    await show()
    click('Revoke all agents')
    because('incident')
    fireEvent.click(within(screen.getByRole('group')).getByRole('button', { name: 'Revoke all agents' }))
    await waitFor(() => expect(screen.getAllByText('Revoked')).toHaveLength(2))
    expect(service.revokeAll).toHaveBeenCalledWith('incident')
    expect(toast.success).toHaveBeenCalledWith('Revoked 2 agents and 3 keys')
    expect(screen.queryByRole('button', { name: 'Revoke all agents' })).not.toBeInTheDocument()
  })

  it.each([
    ['one', () => { service.revoke.mockRejectedValue(refusal()); click('Revoke', row()) }, 'Revoke agent', 'Could not revoke the agent'],
    ['all', () => { service.revokeAll.mockRejectedValue(refusal()); click('Revoke all agents') }, 'Revoke all agents', 'Could not revoke the agents'],
  ])('%s refused says so, keeps the reason, and leaves the agent active', async (_what, open, action, message) => {
    await show()
    open()
    because('leaked')
    click(action, within(screen.getByRole('group')))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(message))
    expect(why()).toHaveValue('leaked')
    expect(row().getByText('Active')).toBeInTheDocument()
    click('Cancel')
    expect(screen.queryByRole('group')).not.toBeInTheDocument()
  })
})

describe('the list', () => {
  it.each([['ADMIN', 'No agents are registered yet.'], ['QA_LEAD', 'You do not sponsor any agents.']])('that is empty for %s says so', async (role, sentence) => {
    useAuthStore.setState({ user: { id: 'me', role } as never })
    stored = []
    await show(sentence)
  })

  it('that cannot be read says why, and Retry reads it', async () => {
    service.list.mockRejectedValueOnce({ response: { status: 503, data: { detail: 'The database is down' } } })
    await show(/^The agents could not be read\./)
    expect(screen.getByRole('alert')).toHaveTextContent('The database is down')
    expect(screen.queryByText('No agents are registered yet.')).not.toBeInTheDocument()
    click('Retry')
    expect(await screen.findByText('Triage bot')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('that cannot be read again keeps what it shows', async () => {
    await show()
    service.list.mockRejectedValue(new Error('no'))
    click('Revoke', row())
    fireEvent.change(row().getByRole('textbox'), { target: { value: 'left' } })
    click('Revoke agent', row())
    await waitFor(() => expect(service.list).toHaveBeenCalledTimes(2))
    expect(screen.getByText('Report bot')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('an agent past its expiry is not called Active', async () => {
    stored = [agent('a1', 'Triage bot', { expires_at: '2020-01-01T00:00:00Z' })]
    await show()
    expect(row().getByText(/^Expires/)).toHaveTextContent('2019')
    expect(row().queryByText('Active')).not.toBeInTheDocument()
    expect(row().getByText('Expired')).toBeInTheDocument()
    // A key made now would have expired already.
    expect(row().queryByRole('button', { name: 'New key' })).not.toBeInTheDocument()
    expect(row().getByRole('button', { name: 'Revoke' })).toBeInTheDocument()
  })

  it('an agent without an expiry stays Active', async () => {
    stored = [agent('a1', 'Triage bot', { expires_at: null })]
    await show()
    expect(row().getByText('Active')).toBeInTheDocument()
    expect(row().getByRole('button', { name: 'New key' })).toBeInTheDocument()
  })
})

/** AssistantsPage: everybody's connected assistants, and which assistants may connect (administrators). */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { MemoryRouter } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { SwrMutateBridge } from '@/components/SwrMutateBridge'

const api = vi.hoisted(() => ({
  listEveryonesAssistants: vi.fn(), listAssistantClients: vi.fn(), registerAssistantClient: vi.fn(),
  disableAssistantClient: vi.fn(), enableAssistantClient: vi.fn(), disconnectAssistant: vi.fn(),
}))
const perms = vi.hoisted(() => ({ isAdmin: true }))
const copy = vi.hoisted(() => vi.fn())
vi.mock('@/services/oauthService', () => api)
vi.mock('@/hooks/usePermissions', () => ({ usePermissions: () => perms }))
vi.mock('@/utils/clipboard', () => ({ copyTextToClipboard: copy }))
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))

import AssistantsPage from './AssistantsPage'

const ADA = {
  id: 'g1', user_id: 'u1', username: 'ada', full_name: 'Ada Lovelace', is_allowed: true,
  client_name: 'Example Assistant', client_host: 'assistant.example', project_id: 'p1', project_name: 'Checkout',
  scopes: ['project:read', 'ai'], resource: 'https://mcp.example.com/mcp', resource_host: 'mcp.example.com',
  approved_at: '2026-12-01T09:00:00Z', expires_at: '2027-03-01T09:00:00Z', last_used_at: '2026-12-10T08:30:00Z',
  client_address: '203.0.113.7', user_agent: null,
}
const BO = {
  ...ADA, id: 'g2', user_id: 'u2', username: 'bo', full_name: null, is_allowed: false, client_name: 'Team tool',
  client_host: null, project_name: 'Payments', scopes: ['project:read'], client_address: null,
}
const PUBLISHED = {
  id: 'c1', client_id: 'https://assistant.example/oauth/client.json', kind: 'metadata_document', host: 'assistant.example',
  name: 'Example Assistant', redirect_uris: ['https://assistant.example/a', 'https://assistant.example/b'],
  refused_redirect_uris: ['https://assistant.example/b'], is_active: true, is_allowed: true, connections: 2, created_at: null,
}
const BY_HAND = {
  ...PUBLISHED, id: 'c2', client_id: 'testlookup-abc', kind: 'registered', host: null, name: 'Team tool',
  redirect_uris: ['https://tool.example/cb', 'http://localhost:8765/cb'],
  refused_redirect_uris: ['https://tool.example/cb', 'http://localhost:8765/cb'], connections: 0,
}
const refusal = (status: number, detail: unknown) => ({ response: { status, data: { detail } } })

const page = () =>
  render(
    <MemoryRouter>
      <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
        <SwrMutateBridge />
        <AssistantsPage />
      </SWRConfig>
    </MemoryRouter>,
  )
const rowOf = async (attribute: string, id: string) =>
  waitFor(() => {
    const row = document.querySelector<HTMLElement>(`[data-${attribute}="${id}"]`)
    expect(row).not.toBeNull()
    return row as HTMLElement
  })
const press = (name: string | RegExp, inside: HTMLElement = document.body) =>
  fireEvent.click(within(inside).getByRole('button', { name }))

describe('AssistantsPage', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    perms.isAdmin = true
    api.listEveryonesAssistants.mockResolvedValue({ connections: [ADA, BO], total: 2 })
    api.listAssistantClients.mockResolvedValue([PUBLISHED, BY_HAND])
    api.disconnectAssistant.mockResolvedValue(undefined)
    api.disableAssistantClient.mockResolvedValue(undefined)
    api.enableAssistantClient.mockResolvedValue({})
    copy.mockResolvedValue(true)
  })

  it('refuses anyone who is not an administrator and asks the server for nothing', () => {
    perms.isAdmin = false
    page()
    expect(screen.getByText('Admin access required')).toBeInTheDocument()
    expect(api.listEveryonesAssistants).not.toHaveBeenCalled()
    expect(api.listAssistantClients).not.toHaveBeenCalled()
  })

  it('says whose connection it is, to which assistant, for which project and with which permissions', async () => {
    page()
    const ada = await rowOf('connection', 'g1')
    expect(ada).toHaveTextContent('Ada Lovelaceada')
    expect(ada).toHaveTextContent('Example Assistantassistant.example')
    expect(ada).toHaveTextContent('from 203.0.113.7')
    expect(ada).toHaveTextContent("CheckoutRead this project's dataAsk questions and start AI runs")
    expect(ada).not.toHaveTextContent('Not working')
    expect(screen.getByRole('heading', { name: 'Connections (2)' })).toBeInTheDocument()
  })

  it('says when a connection that has not ended is refused by the settings', async () => {
    page()
    const bo = await rowOf('connection', 'g2')
    expect(bo).toHaveTextContent('Team toolregistered by an administrator')
    expect(bo).toHaveTextContent('Not working: the server’s settings no longer allow it.')
  })

  it('ends a connection only after the second click, then reads both lists again', async () => {
    page()
    press('Disconnect Example Assistant for Ada Lovelace', await rowOf('connection', 'g1'))
    expect(api.disconnectAssistant).not.toHaveBeenCalled()
    api.listEveryonesAssistants.mockResolvedValue({ connections: [BO], total: 1 })
    press('Disconnect')
    await waitFor(() => expect(document.querySelector('[data-connection="g1"]')).toBeNull())
    expect(api.disconnectAssistant).toHaveBeenCalledWith('g1')
    expect(api.listAssistantClients).toHaveBeenCalledTimes(2)
    expect(toast.success).toHaveBeenCalledWith('Example Assistant disconnected for Ada Lovelace')
  })

  it('keeps the row and gives the reason when ending it failed', async () => {
    api.disconnectAssistant.mockRejectedValue(refusal(404, 'Connection not found'))
    page()
    press(/^Disconnect Example/, await rowOf('connection', 'g1'))
    press('Disconnect')
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Connection not found'))
    expect(document.querySelector('[data-connection="g1"]')).not.toBeNull()
  })

  it('searches on the server, from the first page', async () => {
    api.listEveryonesAssistants.mockResolvedValue({ connections: [ADA], total: 60 })
    page()
    await rowOf('connection', 'g1')
    press('Next page')
    await waitFor(() => expect(api.listEveryonesAssistants).toHaveBeenLastCalledWith({ page: 2, page_size: 25 }))
    fireEvent.change(screen.getByRole('searchbox', { name: 'Search connections' }), { target: { value: ' ada ' } })
    await waitFor(() => expect(api.listEveryonesAssistants).toHaveBeenLastCalledWith({ q: 'ada', page: 1, page_size: 25 }))
  })

  it('stays on the page someone turned to right after opening it', async () => {
    api.listEveryonesAssistants.mockResolvedValue({ connections: [ADA], total: 60 })
    page()
    await rowOf('connection', 'g1')
    press('Next page')
    await act(() => new Promise((done) => setTimeout(done, 400))) // longer than the pause a search waits for
    expect(screen.getByText('Page 2 of 3')).toBeInTheDocument()
  })

  it('goes back a page when the last connection of the last page has ended', async () => {
    api.listEveryonesAssistants.mockImplementation(({ page: asked }) =>
      Promise.resolve({ connections: asked === 1 ? [ADA] : [BO], total: 26 }))
    page()
    await rowOf('connection', 'g1')
    press('Next page')
    press(/^Disconnect Team tool/, await rowOf('connection', 'g2'))
    api.listEveryonesAssistants.mockImplementation(({ page: asked }) =>
      Promise.resolve({ connections: asked === 1 ? [ADA] : [], total: 25 }))
    press('Disconnect')
    await rowOf('connection', 'g1')
    await waitFor(() => expect(api.listEveryonesAssistants).toHaveBeenLastCalledWith({ page: 1, page_size: 25 }))
  })

  it('tells an empty search from nobody being connected', async () => {
    api.listEveryonesAssistants.mockResolvedValue({ connections: [], total: 0 })
    page()
    expect(await screen.findByText('Nobody has connected an assistant.')).toBeInTheDocument()
    fireEvent.change(screen.getByRole('searchbox', { name: 'Search connections' }), { target: { value: 'zed' } })
    expect(await screen.findByText('No connection matches “zed”.')).toBeInTheDocument()
  })

  it('says so when signing in from an assistant is turned off', async () => {
    api.listEveryonesAssistants.mockRejectedValue(refusal(404, 'Not Found'))
    api.listAssistantClients.mockRejectedValue(refusal(404, 'Not Found'))
    page()
    expect(await screen.findByTestId('assistants-off')).toHaveTextContent('MCP_OAUTH_ENABLED')
    expect(screen.queryByRole('button', { name: 'Register an assistant' })).toBeNull()
  })

  it('a failed read is not an empty list, and Retry reads it again', async () => {
    api.listEveryonesAssistants.mockRejectedValue(refusal(500, 'down'))
    page()
    const panel = await screen.findByTestId('connections-unavailable')
    expect(screen.queryByText('Nobody has connected an assistant.')).toBeNull()
    api.listEveryonesAssistants.mockResolvedValue({ connections: [ADA], total: 1 })
    press('Retry', panel)
    await rowOf('connection', 'g1')
  })

  it('warns about a return address only where it stops a sign-in', async () => {
    page()
    const published = await rowOf('assistant', 'c1')
    expect(published).not.toHaveTextContent('A sign-in cannot return to')
    const byHand = await rowOf('assistant', 'c2')
    expect(byHand).toHaveTextContent('https://tool.example/cb until it is in MCP_OAUTH_REDIRECT_URIS')
    expect(byHand).toHaveTextContent('http://localhost:8765/cb until MCP_OAUTH_ALLOW_LOOPBACK_REDIRECTS is on')
  })

  it('warns about a published description when none of its addresses is allowed', async () => {
    api.listAssistantClients.mockResolvedValue([{ ...PUBLISHED, refused_redirect_uris: PUBLISHED.redirect_uris }])
    page()
    expect(await rowOf('assistant', 'c1')).toHaveTextContent('https://assistant.example/a, https://assistant.example/b until')
  })

  it('tells disabled from no longer listed', async () => {
    api.listAssistantClients.mockResolvedValue([
      { ...PUBLISHED, is_allowed: false }, { ...BY_HAND, is_active: false, is_allowed: false },
    ])
    page()
    expect(await rowOf('assistant', 'c1')).toHaveTextContent('no longer in MCP_OAUTH_CLIENT_ID_HOSTS')
    expect(await rowOf('assistant', 'c2')).toHaveTextContent('Disabled')
  })

  it('disabling says what it ends first; enabling needs one click', async () => {
    page()
    press('Disable Example Assistant', await rowOf('assistant', 'c1'))
    expect(screen.getByRole('group')).toHaveTextContent('This ends its 2 connections now')
    expect(api.disableAssistantClient).not.toHaveBeenCalled()
    api.listAssistantClients.mockResolvedValue([{ ...PUBLISHED, is_active: false, is_allowed: false, connections: 0 }])
    press('Disable')
    await screen.findByRole('button', { name: 'Enable Example Assistant' })
    expect(api.disableAssistantClient).toHaveBeenCalledWith('c1')
    expect(api.listEveryonesAssistants).toHaveBeenCalledTimes(2)
    press('Enable Example Assistant')
    await waitFor(() => expect(api.enableAssistantClient).toHaveBeenCalledWith('c1'))
  })

  it('registers an assistant, shows its client ID to copy and what is still missing', async () => {
    api.registerAssistantClient.mockResolvedValue({ ...BY_HAND, client_id: 'testlookup-new' })
    page()
    await rowOf('assistant', 'c1')
    press('Register an assistant')
    const form = screen.getByRole('region', { name: 'Register an assistant' })
    expect(within(form).getByRole('button', { name: 'Register' })).toBeDisabled()
    fireEvent.change(within(form).getByLabelText('Name'), { target: { value: ' Team tool ' } })
    fireEvent.change(within(form).getByLabelText(/^Return addresses/), {
      target: { value: 'https://tool.example/cb\n\n http://localhost:8765/cb ' },
    })
    press('Register', form)
    const made = await screen.findByRole('region', { name: 'Team tool is registered' })
    expect(api.registerAssistantClient).toHaveBeenCalledWith({
      name: 'Team tool', redirect_uris: ['https://tool.example/cb', 'http://localhost:8765/cb'],
    })
    expect(made).toHaveTextContent('https://tool.example/cb until it is in MCP_OAUTH_REDIRECT_URIS')
    await act(async () => press('Copy', made))
    expect(copy).toHaveBeenCalledWith('testlookup-new')
    press('Done', made)
    expect(screen.queryByRole('region', { name: 'Team tool is registered' })).toBeNull()
  })

  it('keeps what was typed and gives the reason when the server refuses it', async () => {
    api.registerAssistantClient.mockRejectedValue(
      refusal(422, [{ loc: ['body', 'redirect_uris'], msg: "'ftp://x' is not a usable redirect address", type: 'value_error' }]))
    page()
    await rowOf('assistant', 'c1')
    press('Register an assistant')
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'x' } })
    fireEvent.change(screen.getByLabelText(/^Return addresses/), { target: { value: 'ftp://x' } })
    press('Register')
    expect(await screen.findByRole('alert')).toHaveTextContent("'ftp://x' is not a usable redirect address")
    expect(screen.getByLabelText(/^Return addresses/)).toHaveValue('ftp://x')
  })
})

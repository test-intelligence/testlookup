/**
 * My assistants (issue 990): a person connects ChatGPT, Claude or Claude Desktop from this page alone. The address
 * to paste is the server's own (never built in the page), each assistant has its numbered steps, and the page says
 * so when signing in from an assistant is turned off.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { MemoryRouter } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { backendUrl } from '@/services/api'

// The API's address as this build reaches it: the page's own origin, or the address in VITE_API_BASE_URL
// (CI sets one). `api.backendUrl.test.ts` covers what backendUrl gives for each.
const API_ADDRESS = backendUrl('/').replace(/\/+$/, '')

const details = vi.hoisted(() => vi.fn())
const list = vi.hoisted(() => vi.fn())
const copy = vi.hoisted(() => vi.fn())
const perms = vi.hoisted(() => ({ value: { isAdmin: false, canGenerateApiKeys: true } }))

vi.mock('@/services/oauthService', () => ({
  getAssistantConnectDetails: details,
  listConnectedAssistants: list,
  disconnectAssistant: vi.fn(),
}))
vi.mock('@/hooks/usePermissions', () => ({ usePermissions: () => perms.value }))
vi.mock('@/utils/clipboard', () => ({ copyTextToClipboard: copy }))
vi.mock('react-hot-toast', () => ({ default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }))

import MyAssistantsPage from './MyAssistantsPage'

const SERVER = 'https://mcp.testlookup.example.com/mcp'
const ON = { server_addresses: [SERVER], scopes: ['project:read', 'project:write', 'ai'], ends_after_days: 45, ends_after_unused_days: 14 }
const OFF = { response: { status: 404 } }

function renderPage(at = '/settings/my-assistants') {
  return render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <MemoryRouter initialEntries={[at]}>
        <MyAssistantsPage />
      </MemoryRouter>
    </SWRConfig>,
  )
}

const address = () => screen.getByTestId('assistant-address')
const steps = () => screen.getByTestId('assistant-steps')
const stepTexts = (name: string) =>
  within(within(steps()).getByRole('list', { name })).getAllByRole('listitem').map((item) => item.textContent ?? '')
const choose = (name: string) => fireEvent.click(within(steps()).getByRole('tab', { name }))

beforeEach(() => {
  vi.clearAllMocks()
  perms.value = { isAdmin: false, canGenerateApiKeys: true }
  details.mockResolvedValue(ON)
  list.mockResolvedValue([])
  copy.mockResolvedValue(true)
})

describe('MyAssistantsPage — the address to paste', () => {
  it('is named "My assistants" and opens its own guide section', async () => {
    renderPage()
    const header = document.querySelector('[data-page-header]') as HTMLElement
    expect(within(header).getByRole('heading', { level: 1, name: 'My assistants' })).toBeInTheDocument()
    expect(header.querySelector('[data-help-topic="administration"][data-help-anchor="my-assistants"]')).not.toBeNull()
    await within(address()).findByText(SERVER)
  })

  it("shows the server's own address, and Copy puts exactly that on the clipboard", async () => {
    renderPage()
    expect(await within(address()).findByText(SERVER)).toBeInTheDocument()

    fireEvent.click(within(address()).getByRole('button', { name: 'Copy the server address' }))

    await waitFor(() => expect(copy).toHaveBeenCalledWith(SERVER))
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Server address copied'))
  })

  it('says so when the clipboard refuses, so the address is copied by hand', async () => {
    copy.mockResolvedValue(false)
    renderPage()
    fireEvent.click(await within(address()).findByRole('button', { name: 'Copy the server address' }))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Clipboard access denied. Copy it by hand.'))
  })

  it('lists every address when the server has more than one, each with its own Copy', async () => {
    const second = 'https://mcp-two.testlookup.example.com/mcp'
    details.mockResolvedValue({ ...ON, server_addresses: [SERVER, second] })
    renderPage()

    const rows = within(await within(address()).findByRole('list', { name: 'Server address' })).getAllByRole('listitem')
    expect(rows.map((row) => row.querySelector('code')?.textContent)).toEqual([SERVER, second])
    fireEvent.click(within(rows[1]).getByRole('button', { name: 'Copy the server address' }))
    await waitFor(() => expect(copy).toHaveBeenCalledWith(second))
    expect(address()).toHaveTextContent('This TestLookup has 2 server addresses.')
  })

  it('says that no address is set, and who sets it, when signing in is on without one', async () => {
    details.mockResolvedValue({ ...ON, server_addresses: [] })
    renderPage()
    expect(await within(address()).findByRole('status')).toHaveTextContent(
      'this TestLookup has no server address set. The person who runs the server sets it (MCP_OAUTH_RESOURCES).',
    )
    expect(within(address()).queryByRole('button', { name: /Copy/ })).toBeNull()
  })

  it('shows a retry, and no invented address, when the address could not be read', async () => {
    details.mockRejectedValueOnce({ response: { status: 500 } })
    renderPage()

    expect(await screen.findByTestId('assistant-address-unavailable')).toBeInTheDocument()
    expect(address().querySelector('code')).toBeNull()
    expect(screen.queryByTestId('assistant-sign-in-off')).toBeNull()

    fireEvent.click(within(screen.getByTestId('assistant-address-unavailable')).getByRole('button'))
    expect(await within(address()).findByText(SERVER)).toBeInTheDocument()
  })
})

describe('MyAssistantsPage — signing in from an assistant is turned off', () => {
  beforeEach(() => {
    details.mockRejectedValue(OFF)
  })

  it('says it is off, that it is a server setting, and who turns it on', async () => {
    renderPage()
    const off = await screen.findByTestId('assistant-sign-in-off')
    expect(off).toHaveTextContent('Signing in from an assistant is turned off in this TestLookup')
    expect(off).toHaveTextContent('It is a server setting (MCP_OAUTH_ENABLED). The person who runs this TestLookup server turns it on; ask a TestLookup administrator.')
    expect(address().querySelector('[data-copyable-address]')).toBeNull()
  })

  it('gives no ChatGPT or Claude steps to follow, and still the whole way for Claude Desktop', async () => {
    renderPage()
    await screen.findByTestId('assistant-sign-in-off')

    expect(within(steps()).getByTestId('assistant-needs-sign-in')).toHaveTextContent('that is turned off here')
    expect(within(steps()).queryByRole('list')).toBeNull()
    choose('Claude')
    expect(within(steps()).queryByRole('list')).toBeNull()

    choose('Claude Desktop')
    expect(stepTexts('Steps for Claude Desktop')).toHaveLength(4)
  })

  it('leaves out what only a connection by signing in has: its permissions and when it ends', async () => {
    renderPage()
    await screen.findByTestId('assistant-sign-in-off')
    expect(screen.queryByTestId('assistant-scopes')).toBeNull()
    expect(screen.queryByTestId('assistant-ends')).toBeNull()
    expect(screen.getByTestId('assistant-abilities')).toHaveTextContent('can never do more than your own role allows')
  })
})

describe('MyAssistantsPage — the steps for each assistant', () => {
  it('opens on ChatGPT: where to click, what to paste, and Allow on the TestLookup page', async () => {
    renderPage()
    await within(address()).findByText(SERVER)

    const texts = stepTexts('Steps for ChatGPT')
    expect(texts).toHaveLength(5)
    expect(texts[0]).toContain('choose the plus button, then Add custom MCP server')
    expect(texts[1]).toContain('paste the server address from step 1 as the URL and choose OAuth')
    expect(texts[2]).toContain('Create as a plugin')
    expect(texts[3]).toContain('choose one project and what the assistant may do, then choose Allow')
    expect(texts[4]).toContain('“Which projects can you see in TestLookup?”')
    expect(within(steps()).getByRole('link', { name: 'chatgpt.com/plugins' })).toHaveAttribute('href', 'https://chatgpt.com/plugins')
    expect(within(steps()).getByRole('tab', { name: 'ChatGPT' })).toHaveAttribute('aria-selected', 'true')
  })

  it('has the steps for a Claude connector', async () => {
    renderPage()
    await within(address()).findByText(SERVER)
    choose('Claude')

    const texts = stepTexts('Steps for Claude')
    expect(texts).toHaveLength(5)
    expect(texts[0]).toContain('choose + Add, then Add custom connector')
    expect(texts[1]).toContain('choose Claude’s OAuth client (CIMD)')
    expect(texts[3]).toContain('then choose Allow')
    expect(within(steps()).getByRole('link', { name: 'claude.ai/customize/connectors' }))
      .toHaveAttribute('href', 'https://claude.ai/customize/connectors')
  })

  it('gives Claude Desktop the address of the API this page uses, and a personal key that can read', async () => {
    renderPage()
    await within(address()).findByText(SERVER)
    choose('Claude Desktop')

    const texts = stepTexts('Steps for Claude Desktop')
    expect(texts[0]).toContain('testlookup-claude-desktop.mcpb')
    expect(texts[1]).toContain('For TestLookup address, enter the address of this TestLookup’s API:')
    // The API's address, without a path: the page's own origin behind the web server's proxy.
    expect(within(steps()).getByText(API_ADDRESS)).toBeInTheDocument()
    expect(texts[2]).toContain('For TestLookup API key, create a key under Admin, Account, My API keys')
    expect(texts[2]).toContain('choose the project:read scope')
    expect(texts[2]).toContain('A key from Streaming API keys does not work: it sends results and reads nothing.')
    expect(within(steps()).getByRole('link', { name: 'My API keys' })).toHaveAttribute('href', '/settings/my-api-keys')
    expect(screen.queryByTestId('assistant-no-keys')).toBeNull()

    fireEvent.click(within(steps()).getByRole('button', { name: 'Copy the testlookup address' }))
    await waitFor(() => expect(copy).toHaveBeenCalledWith(API_ADDRESS))
    // Never the MCP server's address: the extension runs its own server and talks to the API.
    expect(copy).not.toHaveBeenCalledWith(SERVER)
  })

  it('tells a role that cannot own a key so, and what to do instead', async () => {
    perms.value = { isAdmin: false, canGenerateApiKeys: false }
    renderPage()
    await within(address()).findByText(SERVER)
    choose('Claude Desktop')
    expect(screen.getByTestId('assistant-no-keys')).toHaveTextContent(
      'Your role cannot own API keys; that needs the QA engineer role or higher. Ask an administrator, or connect ChatGPT or Claude, which sign in and need no key.',
    )
  })

  it('does not send that role to signing in while signing in is turned off', async () => {
    perms.value = { isAdmin: false, canGenerateApiKeys: false }
    details.mockRejectedValue(OFF)
    renderPage('/settings/my-assistants?tab=claude-desktop')
    await screen.findByTestId('assistant-sign-in-off')
    const note = screen.getByTestId('assistant-no-keys')
    expect(note).toHaveTextContent('Ask an administrator.')
    expect(note).not.toHaveTextContent('ChatGPT')
  })

  it('sends a developer to the guide for Claude Code and Codex, with the same key', async () => {
    renderPage()
    await within(address()).findByText(SERVER)
    choose('Claude Code and Codex')
    const texts = stepTexts('Steps for Claude Code and Codex')
    expect(texts[0]).toContain('choose the project:read scope')
    expect(texts[1]).toContain('user-guide/assistant-connectors.md')
  })

  it('opens the assistant named in the link', async () => {
    renderPage('/settings/my-assistants?tab=claude-desktop')
    await within(address()).findByText(SERVER)
    expect(within(steps()).getByRole('tab', { name: 'Claude Desktop' })).toHaveAttribute('aria-selected', 'true')
    expect(stepTexts('Steps for Claude Desktop')).toHaveLength(4)
  })
})

describe('MyAssistantsPage — what a connection gets, and where it is ended', () => {
  it('names the permissions this TestLookup offers and when a connection ends, from the server', async () => {
    renderPage()
    expect(await screen.findByTestId('assistant-scopes')).toHaveTextContent(
      "It can always: Read this project's data. When you connect you can also tick: Triage and write below the QA-lead role; Ask questions and start AI runs.",
    )
    expect(screen.getByTestId('assistant-ends')).toHaveTextContent(
      'A connection ends by itself 45 days after you allowed it, after 14 days without use',
    )
    expect(screen.getByTestId('assistant-abilities')).toHaveTextContent('you approve or reject the change in TestLookup')
  })

  it('says a connection can only read when nothing else is offered', async () => {
    details.mockResolvedValue({ ...ON, scopes: ['project:read'] })
    renderPage()
    expect(await screen.findByTestId('assistant-scopes')).toHaveTextContent(
      'This TestLookup lets a connected assistant do nothing else.',
    )
  })

  it('holds the list of what is connected as you, asked for on request', async () => {
    renderPage()
    await within(address()).findByText(SERVER)
    expect(list).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Show connected assistants' }))
    expect(await screen.findByText('No assistant is connected as you.')).toBeInTheDocument()
  })

  it("points to My API keys for an assistant with a key, and an administrator to everybody's connections", async () => {
    renderPage()
    const elsewhere = await screen.findByTestId('assistant-elsewhere')
    expect(within(elsewhere).getByRole('link', { name: 'My API keys' })).toHaveAttribute('href', '/settings/my-api-keys')
    expect(within(elsewhere).queryByRole('link', { name: 'Connected assistants' })).toBeNull()
  })

  it("shows an administrator where everybody's connections are", async () => {
    perms.value = { isAdmin: true, canGenerateApiKeys: true }
    renderPage()
    const elsewhere = await screen.findByTestId('assistant-elsewhere')
    expect(elsewhere).toHaveTextContent('Everybody’s connections are under Admin, Security & access, Connected assistants.')
    expect(within(elsewhere).getByRole('link', { name: 'Connected assistants' })).toHaveAttribute('href', '/settings/assistants')
  })
})

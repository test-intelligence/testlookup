/** ConnectedAssistantsCard: the assistants a person allowed, listed on request and disconnected one at a time. */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import toast from 'react-hot-toast'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const list = vi.hoisted(() => vi.fn())
const disconnect = vi.hoisted(() => vi.fn())
vi.mock('@/services/oauthService', () => ({ listConnectedAssistants: list, disconnectAssistant: disconnect }))
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))

import ConnectedAssistantsCard from './ConnectedAssistantsCard'

const FIRST = {
  id: 'g1', client_name: 'Example Assistant', client_host: 'assistant.example', project_id: 'p1', project_name: 'Checkout',
  scopes: ['project:read', 'ai'], resource: 'https://mcp.example.com/mcp', resource_host: 'mcp.example.com',
  approved_at: '2026-12-01T09:00:00Z', expires_at: '2027-03-01T09:00:00Z', last_used_at: '2026-12-10T08:30:00Z',
  client_address: '203.0.113.7', user_agent: 'Laptop/1.0',
}
const SECOND = { ...FIRST, id: 'g2', client_name: 'Team tool', client_host: null, scopes: ['project:read'], client_address: null }

const show = () => fireEvent.click(screen.getByRole('button', { name: 'Show connected assistants' }))
const rows = async () => within(await screen.findByRole('list', { name: 'Your connected assistants' })).getAllByRole('listitem')

describe('ConnectedAssistantsCard', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    list.mockResolvedValue([FIRST, SECOND])
    disconnect.mockResolvedValue(undefined)
  })

  it('asks the server for nothing until the reader asks', () => {
    render(<ConnectedAssistantsCard />)
    expect(list).not.toHaveBeenCalled()
  })

  it('says which assistant, for which project, with which permissions and from where', async () => {
    render(<ConnectedAssistantsCard />)
    show()
    const [first, second] = await rows()
    expect(first).toHaveTextContent('Example Assistant (assistant.example)')
    expect(first).toHaveTextContent("Checkout · Read this project's data, Ask questions and start AI runs")
    expect(first).toHaveTextContent('203.0.113.7')
    expect(second).toHaveTextContent('Team tool (registered by an administrator)')
    expect(second).toHaveTextContent('an address that was not recorded')
  })

  it('disconnects one only after the second click, and removes it from the list', async () => {
    render(<ConnectedAssistantsCard />)
    show()
    const [first] = await rows()
    fireEvent.click(within(first).getByRole('button', { name: 'Disconnect' }))
    expect(disconnect).not.toHaveBeenCalled()
    fireEvent.click(within(first).getByRole('button', { name: 'Disconnect' }))
    await waitFor(() => expect(disconnect).toHaveBeenCalledWith('g1'))
    await waitFor(async () => expect(await rows()).toHaveLength(1))
    expect((await rows())[0]).toHaveTextContent('Team tool')
  })

  it('keeps the entry when disconnecting failed, and says so', async () => {
    disconnect.mockRejectedValue(new Error('down'))
    render(<ConnectedAssistantsCard />)
    show()
    const [first] = await rows()
    fireEvent.click(within(first).getByRole('button', { name: 'Disconnect' }))
    fireEvent.click(within(first).getByRole('button', { name: 'Disconnect' }))
    await waitFor(() => expect(toast.error).toHaveBeenCalled())
    expect(await rows()).toHaveLength(2)
  })

  it('tells "none", "turned off" and "could not be loaded" apart', async () => {
    list.mockResolvedValueOnce([])
    const none = render(<ConnectedAssistantsCard />)
    show()
    expect(await screen.findByText('No assistant is connected as you.')).toBeInTheDocument()
    none.unmount()

    list.mockRejectedValueOnce({ response: { status: 404 } })
    const off = render(<ConnectedAssistantsCard />)
    show()
    expect(await screen.findByText(/is turned off in this TestLookup/)).toBeInTheDocument()
    off.unmount()

    list.mockRejectedValueOnce({ response: { status: 500 } })
    render(<ConnectedAssistantsCard />)
    show()
    expect(await screen.findByRole('alert')).toHaveTextContent('could not be loaded')
    expect(screen.getByRole('button', { name: 'Show connected assistants' })).toBeEnabled()
  })

  it('names no page to connect on by itself, and links to My assistants where the profile asks for it', () => {
    const { unmount } = render(<ConnectedAssistantsCard />)
    expect(screen.queryByRole('link', { name: 'My assistants' })).toBeNull()
    unmount()

    render(<MemoryRouter><ConnectedAssistantsCard connectTo="/settings/my-assistants" /></MemoryRouter>)
    expect(screen.getByRole('link', { name: 'My assistants' })).toHaveAttribute('href', '/settings/my-assistants')
    expect(screen.getByTestId('connected-assistants')).toHaveTextContent('To connect one, open My assistants.')
  })
})

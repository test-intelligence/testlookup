/**
 * Outbound webhooks: validation, the row's actions (toggle, test, history,
 * replay), and what the page shows when a read or a write fails. The project
 * store is the real one, so a project switch is a real switch.
 */
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import toast from 'react-hot-toast'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { outboundWebhookService, type WebhookSubscriptionRead } from '@/services/outboundWebhookService'
import { useAuthStore } from '@/store/authStore'
import { ALL_PROJECTS_ID, useProjectStore } from '@/store/projectStore'
import OutboundWebhooksPage from './OutboundWebhooksPage'

vi.mock('@/services/outboundWebhookService', () => ({
  outboundWebhookService: {
    list: vi.fn(), events: vi.fn(), create: vi.fn(), update: vi.fn(), remove: vi.fn(), test: vi.fn(),
    deliveries: vi.fn(), replayDelivery: vi.fn(),
  },
}))
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))
const service = vi.mocked(outboundWebhookService)

const hook = (over: Partial<WebhookSubscriptionRead> = {}): WebhookSubscriptionRead => ({
  id: 'wh-1', project_id: 'proj-1', name: 'Pager', target_url: 'https://hooks.test/x', events: ['run.completed'],
  enabled: true, has_secret: true, max_retries: 3, last_delivered_at: null, last_failure_at: null, last_error: null,
  failure_count: 0, total_delivered: 0, created_at: '2026-10-01T00:00:00Z', updated_at: '2026-10-01T00:00:00Z', ...over,
})
const delivery = (id: string, status: string, over: object = {}) => ({
  id, subscription_id: 'wh-1', event_type: `event.${id}`, status, attempt_count: 1, http_status: null, error: null,
  created_at: '2026-10-01T12:00:00Z', ...over,
})

/** What axios rejects with: its own message, and the server's sentence in the body. */
const refused = (status: number, detail: string) =>
  Object.assign(new Error(`Request failed with status code ${status}`), { response: { status, data: { detail } } })

const initialProject = useProjectStore.getState().activeProjectId
beforeEach(() => {
  vi.resetAllMocks()
  useAuthStore.setState({ user: { id: 'lead', role: 'QA_LEAD' } as never })
  useProjectStore.setState({ activeProjectId: 'proj-1' })
  service.list.mockResolvedValue([hook()])
  service.events.mockResolvedValue({ events: [{ event_type: 'run.completed', description: 'A run finished' }] })
  service.deliveries.mockResolvedValue([])
})
afterEach(() => {
  vi.useRealTimers()
  useAuthStore.setState({ user: null })
  useProjectStore.setState({ activeProjectId: initialProject })
})

const show = () => render(<MemoryRouter><OutboundWebhooksPage /></MemoryRouter>)
const button = (name: string | RegExp) => screen.getByRole('button', { name })
const expand = async () => fireEvent.click(await screen.findByRole('button', { name: 'Pager' }))
async function fillForm() {
  fireEvent.click(await screen.findByRole('button', { name: /New webhook/ }))
  fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Slack' } })
  fireEvent.change(screen.getByLabelText(/Target URL/), { target: { value: 'https://hooks.test/new' } })
  fireEvent.click(screen.getByRole('checkbox', { name: /run\.completed/ }))
}

describe('OutboundWebhooksPage: creating', () => {
  it.each([
    ['a blank name', () => fireEvent.change(screen.getByLabelText('Name'), { target: { value: '  ' } })],
    ['no event', () => fireEvent.click(screen.getByRole('checkbox', { name: /run\.completed/ }))],
  ])('%s is refused here, before anything is sent', async (_what, spoil) => {
    show()
    await fillForm()
    spoil()
    fireEvent.click(button('Create'))
    expect(toast.error).toHaveBeenCalledWith('Name, target URL, and at least one event type are required')
    expect(service.create).not.toHaveBeenCalled()
  })

  it('a server refusal keeps the form and what was typed', async () => {
    service.create.mockRejectedValue({ response: { data: { detail: 'Target host is not allowed' } } })
    show()
    await fillForm()
    fireEvent.click(button('Create'))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Target host is not allowed'))
    expect(screen.getByLabelText('Name')).toHaveValue('Slack')
    await waitFor(() => expect(button('Create')).toBeEnabled())
  })

  it('a double-click on Create makes one webhook: two would deliver every event twice', async () => {
    let answer: () => void = () => undefined
    service.create.mockReturnValue(new Promise((done) => { answer = () => done(hook()) }))
    show()
    await fillForm()
    fireEvent.click(button('Create'))
    fireEvent.click(button('Create'))
    await act(async () => answer())
    expect(service.create).toHaveBeenCalledTimes(1)
    expect(toast.success).toHaveBeenCalledWith('Webhook created')
  })

  it('a webhook that was created is not called failed when the list cannot be read again', async () => {
    service.create.mockResolvedValue(hook({ id: 'wh-2', name: 'Slack' }))
    show()
    await fillForm()
    service.list.mockRejectedValue(refused(503, 'The database is starting.'))
    fireEvent.click(button('Create'))
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Webhook created'))
    expect(vi.mocked(toast.error).mock.calls).toEqual([['Could not load webhooks: The database is starting.']])
    expect(button('Pager')).toBeInTheDocument()
  })

  it('Cancel forgets the draft', async () => {
    show()
    await fillForm()
    fireEvent.click(button('Cancel'))
    fireEvent.click(button(/New webhook/))
    expect(screen.getByLabelText('Name')).toHaveValue('')
    expect(screen.getByRole('checkbox', { name: /run\.completed/ })).not.toBeChecked()
  })

  it('a validation refusal reaches the toast as text', async () => {
    service.create.mockRejectedValue({ response: { status: 422, data: { detail: [{ loc: ['body', 'max_retries'], msg: 'too big' }] } } })
    show()
    await fillForm()
    fireEvent.click(button('Create'))
    await waitFor(() => expect(toast.error).toHaveBeenCalled())
    expect(typeof vi.mocked(toast.error).mock.calls[0][0]).toBe('string')
  })
})

describe('OutboundWebhooksPage: a webhook’s row', () => {
  it('the state chip turns it off, keeping its settings, and shows the re-read state', async () => {
    service.update.mockResolvedValue(hook())
    show()
    const chip = await screen.findByRole('button', { name: 'ENABLED' })
    service.list.mockResolvedValue([hook({ enabled: false })])
    fireEvent.click(chip)
    expect(await screen.findByRole('button', { name: 'DISABLED' })).toBeInTheDocument()
    expect(service.update).toHaveBeenCalledWith('wh-1', {
      name: 'Pager', target_url: 'https://hooks.test/x', events: ['run.completed'], enabled: false, max_retries: 3,
    })
  })

  it('a refused toggle leaves the chip as it was', async () => {
    service.update.mockRejectedValue(new Error('403'))
    show()
    fireEvent.click(await screen.findByRole('button', { name: 'ENABLED' }))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Failed to update: 403'))
    expect(button('ENABLED')).toBeInTheDocument()
  })

  it.each([
    { what: 'toggle', says: 'Failed to update', send: () => { service.update.mockRejectedValue(refused(409, 'Paused by an administrator.')); fireEvent.click(button('ENABLED')) } },
    { what: 'delete', says: 'Failed to delete', send: () => { service.remove.mockRejectedValue(refused(409, 'Paused by an administrator.')); fireEvent.click(button('Delete Pager')); fireEvent.click(button('Delete')) } },
    { what: 'test', says: 'Test failed', send: () => { service.test.mockRejectedValue(refused(409, 'Paused by an administrator.')); fireEvent.click(button('Test')) } },
  ])('a refused $what says what the server said, not the status code', async ({ says, send }) => {
    show()
    await screen.findByRole('button', { name: 'Pager' })
    send()
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(`${says}: Paused by an administrator.`))
  })

  it('so does a refused Re-enable of a paused webhook', async () => {
    service.list.mockResolvedValue([hook({ enabled: false, disabled_reason: 'circuit_open' })])
    service.update.mockRejectedValue(refused(409, 'The target host is not allowed.'))
    show()
    fireEvent.click(await screen.findByRole('button', { name: 'Re-enable' }))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Could not re-enable the webhook: The target host is not allowed.'))
  })

  it('a refused delete keeps the webhook', async () => {
    service.remove.mockRejectedValue(new Error('500'))
    show()
    fireEvent.click(await screen.findByRole('button', { name: 'Delete Pager' }))
    fireEvent.click(button('Delete'))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Failed to delete: 500'))
    expect(button('Pager')).toBeInTheDocument()
  })

  it('below QA lead: reads the row, but has no create, test, delete or toggle', async () => {
    useAuthStore.setState({ user: { id: 'eng', role: 'QA_ENGINEER' } as never })
    show()
    expect(await screen.findByRole('button', { name: 'ENABLED' })).toBeDisabled()
    expect(screen.queryByRole('button', { name: /New webhook|Test|Delete/ })).toBeNull()
  })

  it('a failed test says why, then the history is re-read', async () => {
    service.test.mockResolvedValue({ success: false, status_code: 500, message: 'Receiver answered 500', latency_ms: 4 })
    show()
    await expand()
    expect(await screen.findByText('No deliveries yet.')).toBeInTheDocument()
    service.deliveries.mockResolvedValue([delivery('t', 'FAILED', { http_status: 500 })] as never)
    vi.useFakeTimers()
    fireEvent.click(button('Test'))
    await act(async () => { await vi.advanceTimersByTimeAsync(1_500) })
    expect(toast.error).toHaveBeenCalledWith('Receiver answered 500')
    expect(screen.getByText('HTTP 500')).toBeInTheDocument()
  })
})

describe('OutboundWebhooksPage: delivery history', () => {
  it('only failed deliveries can be replayed, and the replay is the one clicked', async () => {
    service.deliveries.mockResolvedValue([
      delivery('ok', 'SUCCESS', { http_status: 200 }), delivery('wait', 'PENDING'),
      delivery('bad', 'FAILED', { error: 'timed out' }), delivery('dead', 'DLQ'),
    ] as never)
    service.replayDelivery.mockResolvedValue({} as never)
    show()
    await expand()
    expect(await screen.findByText('timed out')).toBeInTheDocument()
    const replays = screen.getAllByRole('button', { name: /Replay/ })
    expect(replays).toHaveLength(2)
    expect(screen.getByText('event.ok').closest('li')).toHaveTextContent('HTTP 200')
    expect(screen.getByText('event.wait').closest('li')).toHaveTextContent('PENDING')
    fireEvent.click(replays[1])
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Replay enqueued'))
    expect(service.replayDelivery).toHaveBeenCalledWith('wh-1', 'dead')
  })

  it('a refused replay says what the server said', async () => {
    service.deliveries.mockResolvedValue([delivery('bad', 'FAILED')] as never)
    service.replayDelivery.mockRejectedValue(refused(409, 'The webhook is paused.'))
    show()
    await expand()
    fireEvent.click(await screen.findByRole('button', { name: /Replay/ }))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Replay failed: The webhook is paused.'))
  })

  it('a history that cannot be read is not called empty; Retry reads it', async () => {
    service.deliveries.mockRejectedValueOnce(refused(503, 'The database is starting.'))
    show()
    await expand()
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load the deliveries. The database is starting.')
    expect(screen.queryByText('No deliveries yet.')).toBeNull()
    let answer: () => void = () => undefined
    service.deliveries.mockReturnValueOnce(new Promise((done) => { answer = () => done([]) }))
    fireEvent.click(button('Retry'))
    expect(screen.queryByRole('alert')).toBeNull()  // gone at once, not only once it is answered
    await act(async () => answer())
    expect(screen.getByText('No deliveries yet.')).toBeInTheDocument()
  })

  it('nothing is claimed while the history is on its way', async () => {
    service.deliveries.mockReturnValue(new Promise(() => undefined))
    show()
    await expand()
    expect(screen.queryByText('No deliveries yet.')).toBeNull()
  })

  it('closing and reopening the history does not ask again', async () => {
    service.deliveries.mockResolvedValue([delivery('ok', 'SUCCESS')] as never)
    show()
    await expand()
    await screen.findByText('event.ok')
    fireEvent.click(button('Pager'))
    expect(screen.queryByText('event.ok')).toBeNull()
    fireEvent.click(button('Pager'))
    expect(screen.getByText('event.ok')).toBeInTheDocument()
    expect(service.deliveries).toHaveBeenCalledTimes(1)
  })
})

describe('OutboundWebhooksPage: project scope', () => {
  it('All projects asks for one project and reads nothing', () => {
    useProjectStore.setState({ activeProjectId: ALL_PROJECTS_ID })
    show()
    expect(screen.getByText('Outbound webhooks are configured per project.')).toBeInTheDocument()
    expect(service.list).not.toHaveBeenCalled()
  })

  it('switching project replaces the list', async () => {
    show()
    await screen.findByRole('button', { name: 'Pager' })
    service.list.mockResolvedValue([hook({ id: 'wh-2', project_id: 'proj-2', name: 'Other' })])
    act(() => useProjectStore.setState({ activeProjectId: 'proj-2' }))
    expect(await screen.findByRole('button', { name: 'Other' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Pager' })).toBeNull()
    expect(service.list).toHaveBeenLastCalledWith('proj-2')
  })

  it('a failed load after a switch does not leave the other project’s webhooks', async () => {
    show()
    await screen.findByRole('button', { name: 'Pager' })
    service.list.mockRejectedValue(new Error('503'))
    act(() => useProjectStore.setState({ activeProjectId: 'proj-2' }))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Could not load webhooks: 503'))
    await screen.findByText('Signature:')
    expect(screen.queryByRole('button', { name: 'Pager' })).toBeNull()
  })

  it('a list that cannot be read is not called empty; Retry reads it', async () => {
    service.list.mockRejectedValueOnce(refused(503, 'The database is starting.'))
    show()
    expect(await screen.findByRole('alert')).toHaveTextContent('The database is starting.')
    expect(toast.error).toHaveBeenCalledWith('Could not load webhooks: The database is starting.')
    expect(screen.queryByText('No webhooks configured')).toBeNull()
    expect(screen.queryByRole('button', { name: /New webhook/ })).toBeNull()
    fireEvent.click(button('Retry'))
    expect(await screen.findByRole('button', { name: 'Pager' })).toBeInTheDocument()
    expect(button(/New webhook/)).toBeInTheDocument()
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('a half-typed webhook and its secret do not follow into the next project', async () => {
    service.create.mockResolvedValue(hook())
    show()
    await fillForm()
    fireEvent.change(screen.getByLabelText(/HMAC secret/), { target: { value: 'dummy-secret' } })
    act(() => useProjectStore.setState({ activeProjectId: 'proj-2' }))
    await waitFor(() => expect(screen.queryByLabelText('Name')).toBeNull())
    await fillForm()
    expect(screen.getByLabelText(/HMAC secret/)).toHaveValue('')
    fireEvent.click(button('Create'))
    await waitFor(() => expect(service.create).toHaveBeenCalledTimes(1))
    expect(service.create.mock.calls[0][0]).toBe('proj-2')
    expect(service.create.mock.calls[0][1].secret).toBeUndefined()
  })

  it('a list that is answered after the switch is not shown', async () => {
    let answer: () => void = () => undefined
    service.list.mockReturnValueOnce(new Promise((done) => { answer = () => done([hook()]) }))
    show()
    service.list.mockResolvedValue([hook({ id: 'wh-2', project_id: 'proj-2', name: 'Other' })])
    act(() => useProjectStore.setState({ activeProjectId: 'proj-2' }))
    await screen.findByRole('button', { name: 'Other' })
    await act(async () => answer())
    expect(screen.queryByRole('button', { name: 'Pager' })).toBeNull()
  })
})

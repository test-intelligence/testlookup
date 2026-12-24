/**
 * Ask AI with the real conversation hook: a conversation is opened, asked in,
 * asked again, left and deleted, always in the project on the screen. Only the
 * requests and the answer stream are stand-ins.
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { MemoryRouter } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { appSettingsService } from '@/services/appSettingsService'
import chatService from '@/services/chatService'
import { ChatStreamError, streamChatTurn } from '@/services/chatStream'
import { useProjectStore } from '@/store/projectStore'
import type { ChatMessage } from '@/types/chat'
import ChatPage from './ChatPage'

vi.mock('@/services/chatService', () => ({ default: { listSessions: vi.fn(), getRunSummaries: vi.fn(), createSession: vi.fn(), deleteSession: vi.fn(), getMessages: vi.fn() } }))
vi.mock('@/services/chatStream', async (original) => ({ ...(await original<object>()), streamChatTurn: vi.fn() }))
vi.mock('@/services/appSettingsService', () => ({ appSettingsService: { getAIMode: vi.fn() } }))
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))

const chat = vi.mocked(chatService)
const stream = vi.mocked(streamChatTurn)
const initial = useProjectStore.getState()
const SHOP = { id: 'shop', name: 'Shop' }
const BANK = { id: 'bank', name: 'Bank' }

/** The server: each project's conversations and runs, and each conversation's messages. */
let sessions: Record<string, { id: string; title: string }[]>
let history: Record<string, ChatMessage[]>
const said = (id: string, role: 'user' | 'assistant', content: string, status?: string) =>
  ({ id, role, content, sources: status ? [{ type: 'meta', status }] : null, created_at: '2026-08-04T10:00:00Z' }) as ChatMessage

/** The answers being written, newest last. */
type Turn = { session: string; body: object; signal: AbortSignal; emit: (event: string, data: object) => void; end: () => Promise<void>; fail: (why: unknown) => Promise<void> }
let turns: Turn[]
const lastTurn = () => turns[turns.length - 1]

beforeEach(() => {
  vi.resetAllMocks()
  localStorage.clear()
  useProjectStore.setState({ activeProject: SHOP, activeProjectId: 'shop', projects: [SHOP, BANK] } as never)
  sessions = { shop: [{ id: 'login', title: 'Login failures' }, { id: 'cart', title: 'Cart' }], bank: [{ id: 'wire', title: 'Wire transfers' }] }
  history = {
    login: [said('q1', 'user', 'Why does login fail?'), said('a1', 'assistant', 'The gateway answered 502.', 'complete')],
    cart: [said('q2', 'user', 'Is the cart flaky?')],
    wire: [said('q3', 'user', 'Which wires failed?'), said('a3', 'assistant', 'Two of them.', 'complete')],
  }
  turns = []
  vi.mocked(appSettingsService.getAIMode).mockResolvedValue({ analysis_mode: 'llm' } as never)
  chat.listSessions.mockImplementation(async (project) => sessions[project ?? ''] as never)
  chat.getMessages.mockImplementation(async (id) => [...(history[id] ?? [])])
  chat.getRunSummaries.mockImplementation(async (project) => [{ test_run_id: `run-${project}`, build_number: `${project}-7`, executive_summary: '', generated_at: new Date().toISOString() }] as never)
  chat.createSession.mockImplementation(async ({ project_id: project = '' }) => {
    const made = { id: 'new', title: 'New conversation' }
    sessions[project] = [made, ...sessions[project]]
    history.new = []
    return made as never
  })
  chat.deleteSession.mockImplementation(async (id) => { for (const project in sessions) sessions[project] = sessions[project].filter((s) => s.id !== id) })
  stream.mockImplementation((session, body, { signal, onEvent }) => new Promise((resolve, reject) => {
    const stop = () => reject(new DOMException('aborted', 'AbortError'))
    if (signal.aborted) return stop() // as fetch does: nothing is sent
    signal.addEventListener('abort', stop)
    turns.push({
      session, body, signal,
      emit: (event, data) => act(() => onEvent({ event, data } as never)),
      end: () => act(async () => { resolve() }),
      fail: (why) => act(async () => { reject(why) }),
    })
  }))
})
afterEach(() => { useProjectStore.setState(initial, true) })

const show = async () => {
  const view = render(<SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}><MemoryRouter><ChatPage /></MemoryRouter></SWRConfig>)
  await screen.findByText('Login failures')
  return view
}
const click = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }))
const open = async (title: string, firstMessage: string) => { fireEvent.click(screen.getByText(title)); await screen.findByText(firstMessage) }
const ask = async (question: string) => {
  const before = turns.length
  fireEvent.change(screen.getByLabelText('Ask a question'), { target: { value: question } })
  click('Send')
  await waitFor(() => expect(turns.length).toBe(before + 1))
}
const switchTo = (project: { id: string }) => act(() => { useProjectStore.setState({ activeProject: project, activeProjectId: project.id } as never) })
const transcript = () => screen.getByTestId('chat-transcript')
const titles = () => screen.getAllByTestId('chat-session').map((row) => row.textContent)

describe('a conversation', () => {
  it('starts from a recent run of this project; another project has its own runs and conversations', async () => {
    await show()
    expect(chat.getRunSummaries).toHaveBeenCalledWith('shop', 5)
    fireEvent.click(await screen.findByRole('button', { name: 'Ask about this run' }))
    await waitFor(() => expect(turns).toHaveLength(1))
    expect(chat.createSession).toHaveBeenCalledWith({ project_id: 'shop' })
    expect(turns[0]).toMatchObject({ session: 'new', body: { message: 'What happened in build shop-7? Which tests failed and why?' } })

    switchTo(BANK)
    expect(await screen.findByText('Wire transfers')).toBeInTheDocument()
    expect(await screen.findByText('bank-7')).toBeInTheDocument()
    expect(titles()).toEqual(['Wire transfers'])
    expect(screen.queryByText('shop-7')).not.toBeInTheDocument()
    expect(turns[0].signal.aborted).toBe(true)
  })

  it('is listed in its own project only', async () => {
    await show()
    switchTo(BANK)
    await waitFor(() => expect(titles()).toEqual(['Wire transfers']))
    switchTo(SHOP)
    await waitFor(() => expect(titles()).toEqual(['Login failures', 'Cart']))
  })

  it('opened from the list shows its own messages, and leaving it stops the answer being written', async () => {
    await show()
    await open('Login failures', 'The gateway answered 502.')
    await ask('And since when?')
    lastTurn().emit('delta', { text: 'Since Monday' })
    expect(transcript()).toHaveTextContent('Since Monday')
    await open('Cart', 'Is the cart flaky?')
    expect(lastTurn().signal.aborted).toBe(true)
    expect(transcript()).not.toHaveTextContent('Since Monday')
    expect(transcript()).not.toHaveTextContent('The gateway answered 502.')
    expect(screen.getByRole('button', { name: 'Send' })).toBeInTheDocument()
  })

  it('shows the finished answer once, under its question, before the server’s list is read again', async () => {
    await show()
    await open('Login failures', 'The gateway answered 502.')
    await ask('And since when?')
    chat.getMessages.mockReturnValue(new Promise(() => {}))
    lastTurn().emit('start', { user_message_id: 'q9', retry: false })
    lastTurn().emit('delta', { text: 'Since Mon' })
    lastTurn().emit('done', { message: said('a9', 'assistant', 'Since Monday.', 'complete') })
    await lastTurn().end()
    const shown = [...transcript().querySelectorAll('[data-testid="chat-user-message"], [data-testid="chat-assistant-message"]')].map((m) => m.textContent)
    expect(shown.map((text) => (text ?? '').replace(/AI-suggested.*/, ''))).toEqual(['Why does login fail?', 'The gateway answered 502.', 'And since when?', 'Since Monday.'])
    expect(screen.queryByTestId('chat-pending-answer')).not.toBeInTheDocument()
  })

  it('left open by closing the page stops its answer', async () => {
    const { unmount } = await show()
    await open('Login failures', 'The gateway answered 502.')
    await ask('And since when?')
    unmount()
    expect(lastTurn().signal.aborted).toBe(true)
  })

  it('whose messages cannot be read says so, and Retry reads them', async () => {
    chat.getMessages.mockRejectedValueOnce(new Error('no'))
    await show()
    fireEvent.click(screen.getByText('Login failures'))
    expect(await screen.findByTestId('chat-messages-unavailable')).toBeInTheDocument()
    click('Retry')
    expect(await screen.findByText('The gateway answered 502.')).toBeInTheDocument()
    expect(screen.queryByTestId('chat-messages-unavailable')).not.toBeInTheDocument()
  })
})

describe('asking again', () => {
  it('a conversation that could not be started: Retry starts it and asks the same question', async () => {
    chat.createSession.mockRejectedValueOnce(new Error('no'))
    await show()
    fireEvent.change(screen.getByLabelText('Ask a question'), { target: { value: 'What is slow?' } })
    click('Send')
    expect(await screen.findByText('Could not start a conversation. Try again.')).toBeInTheDocument()
    expect(transcript()).toHaveTextContent('What is slow?')
    expect(screen.getByLabelText('Ask a question')).toHaveValue('What is slow?')
    expect(turns).toHaveLength(0)

    click('Retry')
    await waitFor(() => expect(turns).toHaveLength(1))
    expect(turns[0]).toMatchObject({ session: 'new', body: { message: 'What is slow?' } })
    expect(screen.queryByText('Could not start a conversation. Try again.')).not.toBeInTheDocument()
    await waitFor(() => expect(titles()[0]).toBe('New conversation'))
  })

  it('a question left without an answer is answered once, however often the button is pressed', async () => {
    await show()
    await open('Cart', 'Is the cart flaky?')
    const button = screen.getByRole('button', { name: 'Answer it now' })
    act(() => { button.click(); button.click() })
    await waitFor(() => expect(turns).toHaveLength(1))
    expect(turns[0]).toMatchObject({ session: 'cart', body: { retry: true } })
    expect(screen.getAllByText('Is the cart flaky?')).toHaveLength(1)
    lastTurn().emit('done', { message: said('a2', 'assistant', 'No, it is steady.', 'complete') })
    await lastTurn().end()
    expect(turns).toHaveLength(1)
  })

  it('Regenerate takes a stopped answer away and writes a new one', async () => {
    history.cart.push(said('a2', 'assistant', 'The cart is', 'stopped'))
    await show()
    await open('Cart', 'The cart is')
    click(/Regenerate/)
    await waitFor(() => expect(turns).toHaveLength(1))
    expect(turns[0].body).toEqual({ retry: true })
    expect(screen.queryByText('The cart is')).not.toBeInTheDocument()
    expect(screen.getByText('Is the cart flaky?')).toBeInTheDocument()
  })

  // { retry: true } answers the last question the server saved, and this one is not that.
  it.each<[string, unknown]>([
    ['the connection dropped', new TypeError('Failed to fetch')],
    ['the hourly limit refused it', new ChatStreamError({ code: 'http_error', message: 'Try again later.', retryable: true }, 429)],
  ])('Retry sends the question the server never had: %s', async (_why, failure) => {
    await show()
    await open('Login failures', 'The gateway answered 502.')
    await ask('And since when?')
    await lastTurn().fail(failure)
    fireEvent.click(await screen.findByRole('button', { name: 'Retry' }))
    await waitFor(() => expect(turns).toHaveLength(2))
    expect(turns[1].body).toEqual({ message: 'And since when?' })
  })

  it('Retry sends it also when an earlier question is still without an answer', async () => {
    await show()
    await open('Cart', 'Is the cart flaky?')
    await ask('Since when?')
    await lastTurn().fail(new TypeError('Failed to fetch'))
    fireEvent.click(await screen.findByRole('button', { name: 'Retry' }))
    await waitFor(() => expect(turns).toHaveLength(2))
    expect(turns[1].body).toEqual({ message: 'Since when?' })
  })

  it('Regenerate, tried again after the connection dropped, does not ask the question a second time', async () => {
    history.cart.push(said('a2', 'assistant', 'The cart is', 'stopped'))
    await show()
    await open('Cart', 'The cart is')
    click(/Regenerate/)
    await waitFor(() => expect(turns).toHaveLength(1))
    await lastTurn().fail(new TypeError('Failed to fetch'))
    fireEvent.click(await screen.findByRole('button', { name: 'Retry' }))
    await waitFor(() => expect(turns).toHaveLength(2))
    expect(turns[1].body).toEqual({ retry: true })
  })

  it('Retry does not ask twice a question the server saved before the connection dropped', async () => {
    await show()
    await open('Login failures', 'The gateway answered 502.')
    await ask('And since when?')
    history.login.push(said('q9', 'user', 'And since when?'))
    const reads = chat.getMessages.mock.calls.length
    await lastTurn().fail(new TypeError('Failed to fetch'))
    await waitFor(() => expect(chat.getMessages.mock.calls.length).toBeGreaterThan(reads))
    fireEvent.click(await screen.findByRole('button', { name: 'Retry' }))
    await waitFor(() => expect(turns).toHaveLength(2))
    expect(turns[1].body).toEqual({ retry: true })
  })
})

describe('a turn that was stopped or left', () => {
  /** Ask `question` as a new conversation, which the server takes its time to create. */
  const askSlowly = async (question: string) => {
    let created: (session: object) => void = () => {}
    chat.createSession.mockReturnValueOnce(new Promise((resolve) => { created = resolve as never }))
    await show()
    fireEvent.change(screen.getByLabelText('Ask a question'), { target: { value: question } })
    click('Send')
    return () => act(async () => { created({ id: 'late', title: 'New conversation' }) })
  }

  it('a conversation still being created when the project changes does not open in the other project', async () => {
    const created = await askSlowly('What is slow?')
    switchTo(BANK)
    await screen.findByText('Wire transfers')
    await created()
    expect(screen.getByLabelText('Ask a question')).toHaveValue('')
    await ask('And in the bank?')
    expect(lastTurn().session).not.toBe('late')
    expect(chat.createSession).toHaveBeenLastCalledWith({ project_id: 'bank' })
  })

  it('nor does it take the place of a conversation opened meanwhile, or of what is typed there', async () => {
    const created = await askSlowly('What is slow?')
    await open('Login failures', 'The gateway answered 502.')
    fireEvent.change(screen.getByLabelText('Ask a question'), { target: { value: 'And since' } })
    await created()
    expect(screen.getByText('The gateway answered 502.')).toBeInTheDocument()
    expect(screen.getByLabelText('Ask a question')).toHaveValue('And since')
    expect(turns).toHaveLength(0)
    await ask('And since when?')
    expect(lastTurn().session).toBe('login')
  })

  it('a conversation that could not be created is not reported in the one opened meanwhile', async () => {
    let refuse: (why: Error) => void = () => {}
    chat.createSession.mockReturnValueOnce(new Promise((_resolve, reject) => { refuse = reject }))
    await show()
    fireEvent.change(screen.getByLabelText('Ask a question'), { target: { value: 'What is slow?' } })
    click('Send')
    await open('Login failures', 'The gateway answered 502.')
    await ask('And since when?')
    await act(async () => { refuse(new Error('no')) })
    expect(screen.queryByText('Could not start a conversation. Try again.')).not.toBeInTheDocument()
    expect(screen.getByTestId('chat-stop')).toBeInTheDocument()
    expect(screen.getByLabelText('Ask a question')).toHaveValue('')
  })

  it('Stop while the conversation is being created keeps the question from being asked, and Regenerate asks it', async () => {
    const created = await askSlowly('What is slow?')
    fireEvent.click(screen.getByTestId('chat-stop'))
    await created()
    expect(await screen.findByText('Stopped before any answer.')).toBeInTheDocument()
    expect(turns).toHaveLength(0)
    click(/Regenerate/)
    await waitFor(() => expect(turns).toHaveLength(1))
    expect(turns[0]).toMatchObject({ session: 'late', body: { message: 'What is slow?' } })
  })

  it('the end of the turn that was left does not end the new one', async () => {
    let end: (why: Error) => void = () => {}
    stream.mockReturnValueOnce(new Promise((_resolve, reject) => { end = reject })) // e.g. busy signing in again
    await show()
    await open('Login failures', 'The gateway answered 502.')
    fireEvent.change(screen.getByLabelText('Ask a question'), { target: { value: 'And since when?' } })
    click('Send')
    await open('Cart', 'Is the cart flaky?')
    await ask('Since when?')
    lastTurn().emit('delta', { text: 'Since Mon' })
    await act(async () => { end(new DOMException('aborted', 'AbortError')) })
    expect(screen.queryByTestId('chat-stopped')).not.toBeInTheDocument()
    lastTurn().emit('delta', { text: 'day.' })
    expect(transcript()).toHaveTextContent('Since Monday.')
  })
})

it('a question that could not be sent does not overwrite what was typed since', async () => {
  let refuse: (why: Error) => void = () => {}
  chat.createSession.mockReturnValueOnce(new Promise((_resolve, reject) => { refuse = reject }))
  await show()
  fireEvent.change(screen.getByLabelText('Ask a question'), { target: { value: 'What is slow?' } })
  click('Send')
  fireEvent.change(screen.getByLabelText('Ask a question'), { target: { value: 'Never mind, what failed?' } })
  await act(async () => { refuse(new Error('no')) })
  expect(screen.getByText('Could not start a conversation. Try again.')).toBeInTheDocument()
  expect(screen.getByLabelText('Ask a question')).toHaveValue('Never mind, what failed?')
})

it('what is typed while a starter question is answered stays in the box', async () => {
  await show()
  fireEvent.click(screen.getAllByTestId('chat-starter')[0])
  await waitFor(() => expect(turns).toHaveLength(1))
  fireEvent.change(screen.getByLabelText('Ask a question'), { target: { value: 'And yesterday?' } })
  lastTurn().emit('done', { message: said('a9', 'assistant', 'Nothing failed.', 'complete') })
  await lastTurn().end()
  expect(screen.getByLabelText('Ask a question')).toHaveValue('And yesterday?')
})

describe('Delete', () => {
  const remove = (title: string) => {
    fireEvent.click(within(screen.getByText(title).closest('[data-testid="chat-session"]') as HTMLElement).getByRole('button', { name: 'Delete conversation' }))
    click('Delete')
  }

  it('of the open conversation takes it off the list and goes back to the start', async () => {
    await show()
    await open('Login failures', 'The gateway answered 502.')
    remove('Login failures')
    await waitFor(() => expect(titles()).toEqual(['Cart']))
    expect(chat.deleteSession).toHaveBeenCalledExactlyOnceWith('login')
    expect(screen.getByTestId('chat-welcome')).toBeInTheDocument()
  })

  it('of another one leaves the open conversation as it is', async () => {
    await show()
    await open('Login failures', 'The gateway answered 502.')
    remove('Cart')
    await waitFor(() => expect(titles()).toEqual(['Login failures']))
    expect(screen.getByText('The gateway answered 502.')).toBeInTheDocument()
  })

  it('answered after another conversation was opened leaves that one open', async () => {
    let deleted: () => void = () => {}
    chat.deleteSession.mockReturnValueOnce(new Promise((resolve) => { deleted = resolve as never }))
    await show()
    await open('Login failures', 'The gateway answered 502.')
    remove('Login failures')
    await open('Cart', 'Is the cart flaky?')
    await act(async () => { deleted() })
    expect(screen.queryByTestId('chat-welcome')).not.toBeInTheDocument()
    expect(screen.getByText('Is the cart flaky?')).toBeInTheDocument()
  })

  it('refused says so and keeps the conversation open', async () => {
    chat.deleteSession.mockRejectedValue(new Error('no'))
    await show()
    await open('Login failures', 'The gateway answered 502.')
    remove('Login failures')
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Could not delete the conversation'))
    expect(titles()).toEqual(['Login failures', 'Cart'])
    expect(screen.getByText('The gateway answered 502.')).toBeInTheDocument()
  })
})

it.each<[string, () => void, string, string]>([
  ['conversations', () => chat.listSessions.mockRejectedValueOnce(new Error('no')), 'No conversations in this project yet', 'Login failures'],
  ['recent runs', () => chat.getRunSummaries.mockRejectedValueOnce(new Error('no')), 'No runs in the last 5 days.', 'shop-7'],
])('%s that cannot be read are not called none, and Retry reads them', async (_what, refuse, none, found) => {
  refuse()
  render(<SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}><MemoryRouter><ChatPage /></MemoryRouter></SWRConfig>)
  await waitFor(() => expect(document.querySelectorAll('.animate-spin')).toHaveLength(0))
  expect(screen.queryByText(none)).not.toBeInTheDocument()
  expect(screen.getByRole('alert')).toHaveTextContent('This page could not load its data')
  click('Retry')
  expect(await screen.findByText(found)).toBeInTheDocument()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

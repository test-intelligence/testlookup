/**
 * The page where a person allows or refuses an assistant. What matters: it says who is asking and for what, it gives no
 * more than the person ticked, it sends the browser only where the API said, and a refusal is one click.
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const review = vi.hoisted(() => vi.fn())
const decide = vi.hoisted(() => vi.fn())
const leaveFor = vi.hoisted(() => vi.fn())
const signOut = vi.hoisted(() => vi.fn())

vi.mock('@/services/oauthService', () => ({ reviewAuthorization: review, decideAuthorization: decide }))
vi.mock('@/utils/oauthRequest', async (original) => ({ ...(await original<object>()), leaveFor }))
vi.mock('@/store/authStore', () => ({
  useAuthStore: (select: (state: object) => unknown) => select({ logoutServer: signOut }),
}))

import type { ConsentDetails } from '@/services/oauthService'
import OAuthAuthorizePage from './OAuthAuthorizePage'

const REQUEST = {
  response_type: 'code',
  client_id: 'https://assistant.example/client.json',
  redirect_uri: 'https://assistant.example/callback',
  code_challenge: 'abc',
  code_challenge_method: 'S256',
  scope: 'project:read project:write ai',
  resource: 'https://mcp.example.com/mcp',
  state: 's1',
}
const CONSENT = {
  client_name: 'Example Assistant',
  client_host: 'assistant.example',
  redirect_host: 'answers.assistant.example',
  redirect_is_loopback: false,
  resource: 'https://mcp.example.com/mcp',
  account: 'sam@example.com',
  account_name: 'Sam Lee',
  projects: [{ id: 'p1', name: 'Checkout' }, { id: 'p2', name: 'Payments' }],
  scopes: ['project:read', 'project:write', 'ai'],
  access_ends_after_days: 90,
  mfa_required: false,
}
const BACK = 'https://assistant.example/callback?code=c&state=s1&iss=i'

const refused = (status: number, detail?: unknown) => Object.assign(new Error('x'), { response: { status, data: { detail } } })
const shows = (changes: Partial<ConsentDetails> = {}) =>
  review.mockResolvedValue({ consent: { ...CONSENT, ...changes }, redirect_to: null })

function open(search = `?${new URLSearchParams(REQUEST)}`) {
  return render(
    <MemoryRouter initialEntries={[`/oauth/authorize${search}`]}>
      <Routes><Route path="/oauth/authorize" element={<OAuthAuthorizePage />} /></Routes>
    </MemoryRouter>,
  )
}
const page = () => document.querySelector('[data-oauth-authorize]') as HTMLElement
const allow = () => screen.findByRole('button', { name: 'Allow' })
const pick = (id: string) => fireEvent.change(screen.getByRole('combobox', { name: 'Project' }), { target: { value: id } })

describe('the page where an assistant is allowed or refused', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    sessionStorage.clear()
    shows()
    decide.mockResolvedValue({ redirect_to: BACK })
  })

  it('says who asks, where the answer goes, for which server and account, what leaves the network and for how long', async () => {
    open()
    expect(await screen.findByRole('heading', { name: 'Connect Example Assistant to TestLookup' })).toBeInTheDocument()
    for (const text of [
      '(assistant.example)', 'answers.assistant.example', 'https://mcp.example.com/mcp', 'Sam Lee, sam@example.com',
      'Continue only if you started this yourself from Example Assistant',
      'leaves your network and goes to the company that runs Example Assistant',
      'test names, error messages, stack traces, failure analysis, and the names of people',
      'ends after 90 days', 'End it sooner under Admin, Account, My assistants.',
    ]) expect(page()).toHaveTextContent(text)
    expect(page()).not.toHaveTextContent('a program on this computer')
    expect(review).toHaveBeenCalledWith(REQUEST)
    expect(decide).not.toHaveBeenCalled()
    expect(leaveFor).not.toHaveBeenCalled()
  })

  it('names a client an administrator registered, and warns about an answer that goes to this computer', async () => {
    shows({ client_host: null, redirect_is_loopback: true, redirect_host: 'localhost' })
    open()
    await allow()
    expect(page()).toHaveTextContent('(registered by an administrator)')
    expect(page()).toHaveTextContent('The answer goes to a program on this computer')
  })

  it('gives one chosen project and only the permissions the person ticked', async () => {
    open()
    expect(await allow()).toBeDisabled()
    const read = screen.getByRole('checkbox', { name: "Read this project's data" })
    expect(read).toBeChecked()
    expect(read).toBeDisabled()
    expect(screen.getByRole('checkbox', { name: 'Triage and write below the QA-lead role' })).not.toBeChecked()
    expect(screen.getByRole('checkbox', { name: 'Ask questions and start AI runs' })).not.toBeChecked()

    pick('p2')
    fireEvent.click(screen.getByRole('checkbox', { name: 'Ask questions and start AI runs' }))
    fireEvent.click(await allow())

    await waitFor(() => expect(leaveFor).toHaveBeenCalledWith(BACK))
    expect(decide).toHaveBeenCalledWith(REQUEST, { decision: 'approved', project_id: 'p2', scopes: ['project:read', 'ai'] })
    expect(page()).toHaveTextContent('Going back to Example Assistant')
  })

  it('offers no permission the API did not list, and chooses the project when there is one', async () => {
    shows({ scopes: ['project:read'], projects: [{ id: 'p1', name: 'Checkout' }] })
    open()
    const button = await allow()
    expect(screen.getAllByRole('checkbox')).toHaveLength(1)
    fireEvent.click(button)
    await waitFor(() => expect(decide).toHaveBeenCalledWith(REQUEST, {
      decision: 'approved', project_id: 'p1', scopes: ['project:read'],
    }))
  })

  it('refuses with one click, with nothing chosen and no code', async () => {
    shows({ mfa_required: true })
    open()
    fireEvent.click(await screen.findByRole('button', { name: 'Refuse' }))
    await waitFor(() => expect(leaveFor).toHaveBeenCalledWith(BACK))
    expect(decide).toHaveBeenCalledWith(REQUEST, { decision: 'refused' })
  })

  it('asks for a fresh code when the account has two-factor authentication, and shows a wrong one', async () => {
    shows({ mfa_required: true, projects: [{ id: 'p1', name: 'Checkout' }] })
    decide.mockRejectedValueOnce(refused(422, { code: 'approval_factor_invalid', message: 'That code is wrong or was already used.' }))
    open()
    expect(await allow()).toBeDisabled()
    const code = screen.getByRole('textbox', { name: 'Authenticator code' })
    fireEvent.change(code, { target: { value: ' 123456 ' } })
    fireEvent.click(await allow())

    expect(await screen.findByRole('alert')).toHaveTextContent('That code is wrong or was already used.')
    expect(code).toHaveValue('')
    expect(leaveFor).not.toHaveBeenCalled()
    expect(decide.mock.calls[0][1]).toMatchObject({ mfa_code: '123456' })

    fireEvent.click(screen.getByRole('button', { name: 'Use a recovery code' }))
    fireEvent.change(screen.getByRole('textbox', { name: 'Recovery code' }), { target: { value: 'ABCDE-FGHJK' } })
    fireEvent.click(await allow())
    await waitFor(() => expect(leaveFor).toHaveBeenCalledWith(BACK))
    expect(decide.mock.calls[1][1]).toEqual({
      decision: 'approved', project_id: 'p1', scopes: ['project:read'], recovery_code: 'ABCDE-FGHJK',
    })
  })

  it('sends one answer however often the button is pressed', async () => {
    shows({ projects: [{ id: 'p1', name: 'Checkout' }] })
    decide.mockReturnValue(new Promise(() => {}))
    open()
    const button = await allow()
    fireEvent.click(button)
    fireEvent.submit(button.closest('form') as HTMLFormElement)
    await act(async () => {})
    expect(decide).toHaveBeenCalledTimes(1)
    expect(screen.getByRole('button', { name: 'Refuse' })).toBeDisabled()
  })

  it('has nothing to give a person without a project, who can still refuse', async () => {
    shows({ projects: [] })
    open()
    expect(await screen.findByRole('alert')).toHaveTextContent('not a member of any project')
    expect(await allow()).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Refuse' })).toBeEnabled()
  })

  it('returns a faulty request to the assistant without asking the person', async () => {
    review.mockResolvedValue({ consent: null, redirect_to: 'https://assistant.example/callback?error=invalid_request' })
    open()
    await waitFor(() => expect(leaveFor).toHaveBeenCalledWith('https://assistant.example/callback?error=invalid_request'))
    expect(screen.queryByRole('button', { name: 'Allow' })).not.toBeInTheDocument()
  })

  it.each(['javascript:alert(1)', 'http://assistant.example/callback'])('never leaves for %s, whoever says so', async (address) => {
    review.mockResolvedValue({ consent: null, redirect_to: address })
    open()
    expect(await screen.findByTestId('data-unavailable')).toBeInTheDocument()
    expect(leaveFor).not.toHaveBeenCalled()
  })

  it('shows on the page why a client or its address is not allowed, and sends nothing anywhere', async () => {
    review.mockRejectedValue(refused(400, { code: 'redirect_not_allowed', message: 'Nothing was sent. An administrator can allow it.' }))
    open()
    expect(await screen.findByRole('alert')).toHaveTextContent('Nothing was sent. An administrator can allow it.')
    expect(leaveFor).not.toHaveBeenCalled()
    expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument()
  })

  it('says so when the feature is off', async () => {
    review.mockRejectedValue(refused(404, 'Not Found'))
    open()
    expect(await screen.findByRole('heading', { name: 'Connecting assistants is turned off' })).toBeInTheDocument()
  })

  it('offers another try when the application could not be checked just now', async () => {
    review.mockRejectedValueOnce(refused(503, { code: 'client_document_unavailable', message: 'TestLookup could not read the description.' }))
    open()
    expect(await screen.findByText('TestLookup could not read the description.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await allow()).toBeInTheDocument()
    expect(review).toHaveBeenCalledTimes(2)
  })

  it('opened by itself, explains where to start and asks the API nothing', () => {
    open('')
    expect(within(screen.getByRole('alert')).getByText(/An assistant opens this page/)).toBeInTheDocument()
    expect(review).not.toHaveBeenCalled()
  })

  it('takes up the request this tab kept across a single sign-on', async () => {
    const { pathAcrossSingleSignOn } = await import('@/utils/oauthRequest')
    pathAcrossSingleSignOn(`/oauth/authorize?${new URLSearchParams(REQUEST)}`)
    open('')
    await allow()
    expect(review).toHaveBeenCalledWith(REQUEST)
  })

  it('lets a person who sees the wrong account sign out of it', async () => {
    open()
    await allow()
    fireEvent.click(screen.getByRole('button', { name: 'Use another account' }))
    expect(signOut).toHaveBeenCalledTimes(1)
  })
})

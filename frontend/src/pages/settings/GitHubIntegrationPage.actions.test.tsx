/** GitHub integration: load outcomes, what Save sends, the connection test, and a project switch. */
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import toast from 'react-hot-toast'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { githubIntegrationService, type GitHubIntegrationRead } from '@/services/githubIntegrationService'
import { useAuthStore } from '@/store/authStore'
import { ALL_PROJECTS_ID, useProjectStore } from '@/store/projectStore'
import GitHubIntegrationPage from './GitHubIntegrationPage'

vi.mock('@/services/githubIntegrationService', () => ({
  githubIntegrationService: { get: vi.fn(), upsert: vi.fn(), test: vi.fn(), remove: vi.fn() },
}))
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))
const service = vi.mocked(githubIntegrationService)
vi.mock('@/services/prDraftSettingsService', () => ({
  prDraftSettingsService: { get: async () => ({
    enabled: false, target: null, max_cases: 8, acceptance_limit: 50, excluded_paths: [], excluded_bots: [],
    comment_enabled: false, blockers: [], can_edit: false, webhook_path: '/api/v1/webhooks/github/app',
  }) },
}))

const stored = (over: Partial<GitHubIntegrationRead> = {}): GitHubIntegrationRead => ({
  id: 'gh-1', project_id: 'proj-1', enabled: true, repo_owner: 'acme', repo_name: 'web', api_base_url: 'https://ghe.test/api/v3',
  has_pat: true, pr_comment_mode: 'always', last_posted_at: null, last_error: null, last_error_at: null,
  created_at: '2026-10-01T00:00:00Z', updated_at: '2026-10-01T00:00:00Z', ...over,
})
const notFound = { response: { status: 404 } }
/** What axios rejects with: its own message, and the server's sentence in the body. */
const refused = (status: number, detail: string) =>
  Object.assign(new Error(`Request failed with status code ${status}`), { response: { status, data: { detail } } })

const initialProject = useProjectStore.getState().activeProjectId
beforeEach(() => {
  vi.resetAllMocks()
  useAuthStore.setState({ user: { id: 'lead', role: 'QA_LEAD' } as never })
  useProjectStore.setState({ activeProjectId: 'proj-1' })
  service.get.mockResolvedValue(stored())
})
afterEach(() => {
  useAuthStore.setState({ user: null })
  useProjectStore.setState({ activeProjectId: initialProject })
})

const show = () => render(<MemoryRouter><GitHubIntegrationPage /></MemoryRouter>)
const owner = () => screen.findByLabelText('Owner / Organization')
const click = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }))

describe('GitHubIntegrationPage: loading', () => {
  it('a project with no integration (404) opens an empty form, without an error', async () => {
    service.get.mockRejectedValue(notFound)
    show()
    expect(await owner()).toHaveValue('')
    expect(toast.error).not.toHaveBeenCalled()
    expect(screen.queryByRole('button', { name: /Remove/ })).toBeNull()
  })

  it('any other failure is said, instead of an empty form that Save would store; Retry reads it', async () => {
    service.get.mockRejectedValueOnce({ response: { status: 500 } })
    show()
    expect(await screen.findByRole('alert')).toHaveTextContent('HTTP 500')
    expect(toast.error).toHaveBeenCalledWith('Could not load GitHub integration')
    expect(screen.queryByLabelText('Owner / Organization')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Save' })).toBeNull()
    click('Retry')
    expect(await owner()).toHaveValue('acme')
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('shows why the last post failed and that a token is stored', async () => {
    service.get.mockResolvedValue(stored({ enabled: false, last_error: 'Bad credentials', last_error_at: '2026-10-02T12:00:00Z' }))
    show()
    expect(await screen.findByText(/Bad credentials/)).toBeInTheDocument()
    expect(screen.getByText('DISABLED')).toBeInTheDocument()
    expect(screen.getByLabelText(/leave empty to keep the stored token/)).toHaveValue('')
  })

  it('below QA lead the form is read-only, with no actions', async () => {
    useAuthStore.setState({ user: { id: 'eng', role: 'QA_ENGINEER' } as never })
    show()
    expect(await owner()).toBeDisabled()
    expect(screen.queryByRole('button', { name: /^(Save|Test connection|Remove)$/ })).toBeNull()
  })

  it('All projects asks for one project', () => {
    useProjectStore.setState({ activeProjectId: ALL_PROJECTS_ID })
    show()
    expect(screen.getByText('GitHub integration settings are configured per project.')).toBeInTheDocument()
    expect(service.get).not.toHaveBeenCalled()
  })
})

describe('GitHubIntegrationPage: actions', () => {
  it('Save without a new token keeps the stored one: no pat is sent, and the rest is', async () => {
    service.upsert.mockResolvedValue(stored({ enabled: false }))
    show()
    await owner()
    fireEvent.click(screen.getByRole('checkbox', { name: /Post a check run/ }))
    fireEvent.change(screen.getByLabelText(/PR summary comment/), { target: { value: 'off' } })
    click('Save')
    expect(await screen.findByText('DISABLED')).toBeInTheDocument()
    expect(service.upsert).toHaveBeenCalledWith('proj-1', {
      enabled: false, repo_owner: 'acme', repo_name: 'web', api_base_url: 'https://ghe.test/api/v3',
      pr_comment_mode: 'off', auth_kind: 'pat', pat: undefined,
    })
  })

  it('a refused save keeps the typed token; a saved one clears it from the page', async () => {
    service.upsert.mockRejectedValueOnce(new Error('422')).mockResolvedValueOnce(stored())
    show()
    await owner()
    const token = screen.getByLabelText(/Personal Access Token/)
    fireEvent.change(token, { target: { value: 'dummy-token' } })
    click('Save')
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Failed to save: 422'))
    expect(token).toHaveValue('dummy-token')
    click('Save')
    await waitFor(() => expect(token).toHaveValue(''))
  })

  it.each([
    [{ success: true, message: 'Reached acme/web', repo_html_url: 'https://github.test/acme/web' }, 'Reached acme/web'],
    [{ success: false, message: 'Bad credentials', repo_html_url: null }, 'Bad credentials'],
  ])('the connection test answers in the page: %j', async (answer, text) => {
    service.test.mockResolvedValue(answer as never)
    show()
    await owner()
    click('Test connection')
    expect(screen.getByRole('button', { name: 'Testing…' })).toBeDisabled()
    expect(await screen.findByText(new RegExp(text))).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Open repo' }) !== null).toBe(answer.success)
    expect(screen.getByRole('button', { name: 'Test connection' })).toBeEnabled()
  })

  it.each([
    { what: 'save', says: 'Failed to save', send: () => { service.upsert.mockRejectedValue(refused(409, 'Another project posts to acme/web.')); click('Save') } },
    { what: 'test', says: 'Test failed', send: () => { service.test.mockRejectedValue(refused(409, 'Another project posts to acme/web.')); click('Test connection') } },
    { what: 'removal', says: 'Failed to remove', send: () => { service.remove.mockRejectedValue(refused(409, 'Another project posts to acme/web.')); click('Remove'); click('Delete') } },
  ])('a refused $what says what the server said, not the status code', async ({ says, send }) => {
    show()
    await owner()
    send()
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(`${says}: Another project posts to acme/web.`))
  })

  it('a failed removal keeps the integration', async () => {
    service.remove.mockRejectedValue(new Error('500'))
    show()
    await owner()
    click('Remove')
    click('Delete')
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Failed to remove: 500'))
    expect(await owner()).toHaveValue('acme')
  })
})

describe('GitHubIntegrationPage: switching project', () => {
  it('a configured project replaces the form', async () => {
    show()
    expect(await owner()).toHaveValue('acme')
    service.get.mockResolvedValue(stored({ project_id: 'proj-2', repo_owner: 'other' }))
    act(() => useProjectStore.setState({ activeProjectId: 'proj-2' }))
    await waitFor(async () => expect(await owner()).toHaveValue('other'))
  })

  it('a project with no integration does not inherit the last project’s repository', async () => {
    show()
    expect(await owner()).toHaveValue('acme')
    service.get.mockRejectedValue(notFound)
    act(() => useProjectStore.setState({ activeProjectId: 'proj-2' }))
    await waitFor(() => expect(service.get).toHaveBeenLastCalledWith('proj-2'))
    await waitFor(() => expect(screen.queryByText('ENABLED')).toBeNull())
    expect(await owner()).toHaveValue('')
  })

  it('a typed token, a test result and a question do not follow into the next project', async () => {
    service.test.mockResolvedValue({ success: true, message: 'Reached acme/web', repo_html_url: null } as never)
    service.upsert.mockResolvedValue(stored({ project_id: 'proj-2' }))
    show()
    await owner()
    fireEvent.change(screen.getByLabelText(/Personal Access Token/), { target: { value: 'dummy-token' } })
    click('Test connection')
    await screen.findByText(/Reached acme\/web/)
    click('Remove')
    service.get.mockResolvedValue(stored({ project_id: 'proj-2', repo_owner: 'other' }))
    act(() => useProjectStore.setState({ activeProjectId: 'proj-2' }))
    await waitFor(async () => expect(await owner()).toHaveValue('other'))
    expect(screen.queryByText(/Reached acme\/web/)).toBeNull()
    expect(screen.queryByText('Delete GitHub integration for this project?')).toBeNull()
    click('Save')
    await waitFor(() => expect(service.upsert).toHaveBeenCalledWith('proj-2', expect.objectContaining({ repo_owner: 'other', pat: undefined })))
  })

  it('a read that fails after the switch is not said about the next project', async () => {
    let fail: () => void = () => undefined
    service.get.mockReturnValueOnce(new Promise((_done, refuse) => { fail = () => refuse(refused(503, 'The database is starting.')) }))
    show()
    act(() => useProjectStore.setState({ activeProjectId: 'proj-2' }))
    expect(await owner()).toHaveValue('acme')
    await act(async () => fail())
    expect(toast.error).not.toHaveBeenCalled()
  })

  it('a save that is answered after the switch does not fill the next project’s form', async () => {
    let answer: () => void = () => undefined
    service.upsert.mockReturnValue(new Promise((done) => { answer = () => done(stored({ enabled: false })) }))
    show()
    await owner()
    click('Save')
    service.get.mockRejectedValue(notFound)
    act(() => useProjectStore.setState({ activeProjectId: 'proj-2' }))
    await waitFor(async () => expect(await owner()).toHaveValue(''))
    await act(async () => answer())
    expect(screen.queryByText('DISABLED')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Remove' })).toBeNull()
  })
})

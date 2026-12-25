/** Ownership: creating, switching off and deleting rules, and the CODEOWNERS import. The real rule hooks run. */
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import toast from 'react-hot-toast'
import { MemoryRouter } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import * as ownership from '@/services/ownershipService'
import { useProjectStore } from '@/store/projectStore'
import OwnershipEditorPage from './OwnershipEditorPage'

vi.mock('@/services/ownershipService', async (importOriginal) => ({
  ...await importOriginal<typeof import('@/services/ownershipService')>(),
  listOwnershipRules: vi.fn(), getCodeownersCoverage: vi.fn(), createOwnershipRule: vi.fn(), updateOwnershipRule: vi.fn(),
  deleteOwnershipRule: vi.fn(), importCodeowners: vi.fn(),
}))
vi.mock('@/hooks/useSourceRoots', () => ({
  useSourceRoots: () => ({ roots: [], maxRoots: 20, isLoading: false, isError: false, refresh: vi.fn(), save: vi.fn(), preview: vi.fn() }),
}))
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))
const service = vi.mocked(ownership)

const rule = (over: Partial<ownership.OwnershipRule> = {}) => ({
  id: 'r1', project_id: 'proj-1', match_type: 'suite_name', match_pattern: 'auth-*', service_name: 'auth-service', team_name: 'Identity',
  team_contact: null, priority: 5, is_active: true, created_by: null, created_at: '2026-10-01T00:00:00Z', updated_at: null, ...over,
}) as ownership.OwnershipRule
const coverage = (pct: number) => ({
  path_rules: 1, codeowners_rules: 0, sampled: 10, located: 10, matched: pct / 10, coverage_pct: pct, lookback_days: 30,
})

/** What axios rejects with: its own message, and the server's sentence in the body when it sent one. */
const refused = (status: number, detail?: string) =>
  Object.assign(new Error(`Request failed with status code ${status}`), { response: { status, data: { detail } } })

const initialProject = useProjectStore.getState().activeProjectId
beforeEach(() => {
  vi.resetAllMocks()
  useProjectStore.setState({ activeProjectId: 'proj-1' })
  service.listOwnershipRules.mockResolvedValue([rule()])
  service.getCodeownersCoverage.mockResolvedValue(coverage(10))
})
afterEach(() => useProjectStore.setState({ activeProjectId: initialProject }))

const show = () => render(
  <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
    <MemoryRouter><OwnershipEditorPage /></MemoryRouter>
  </SWRConfig>,
)
const type = (label: RegExp, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })
const click = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }))

describe('OwnershipEditorPage: a new rule', () => {
  async function fill() {
    show()
    await screen.findByText('auth-*')
    click('Add Rule')
    fireEvent.change(screen.getByLabelText(/Match Type/), { target: { value: 'package' } })
    type(/Match Pattern/, ' com.pay.* ')
    type(/Service Name/, ' pay ')
    type(/Team Name/, ' Payments ')
    type(/Priority/, '40')
  }
  const submit = () => fireEvent.submit(screen.getByRole('button', { name: 'Create Rule' }).closest('form') as HTMLElement)

  it('is sent trimmed, then the list and the coverage badge both move', async () => {
    service.createOwnershipRule.mockResolvedValue(rule())
    await fill()
    expect(screen.getByLabelText(/Priority/), 'room for what the CODEOWNERS import recommends').toHaveAttribute('max', '1000000')
    expect(await screen.findByText('10%')).toBeInTheDocument()
    service.listOwnershipRules.mockResolvedValue([rule(), rule({ id: 'r2', match_pattern: 'com.pay.*' })])
    service.getCodeownersCoverage.mockResolvedValue(coverage(60))
    submit()
    expect(await screen.findByText('com.pay.*')).toBeInTheDocument()
    expect(await screen.findByText('60%')).toBeInTheDocument()
    expect(service.createOwnershipRule).toHaveBeenCalledWith('proj-1', {
      match_type: 'package', match_pattern: 'com.pay.*', service_name: 'pay', team_name: 'Payments', team_contact: undefined, priority: 40,
    })
    expect(screen.queryByRole('button', { name: 'Create Rule' })).toBeNull()
  })

  it('spaces are not a pattern', async () => {
    await fill()
    type(/Match Pattern/, '   ')
    submit()
    expect(toast.error).toHaveBeenCalledWith('Fill in all required fields')
    expect(service.createOwnershipRule).not.toHaveBeenCalled()
  })

  it('a refusal keeps the form and what was typed', async () => {
    service.createOwnershipRule.mockRejectedValue(refused(409, 'Duplicate rule'))
    await fill()
    submit()
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Duplicate rule'))
    expect(screen.getByLabelText(/Team Name/)).toHaveValue(' Payments ')
  })

  it('a failure without a reason is said in words, not as a status code', async () => {
    service.createOwnershipRule.mockRejectedValue(refused(502))
    await fill()
    submit()
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Failed to create rule'))
  })
})

describe('OwnershipEditorPage: an existing rule', () => {
  it('Active switches it off, and the row shows the re-read state', async () => {
    service.updateOwnershipRule.mockResolvedValue(rule())
    show()
    const active = await screen.findByRole('button', { name: 'Active' })
    service.listOwnershipRules.mockResolvedValue([rule({ is_active: false })])
    fireEvent.click(active)
    expect(await screen.findByRole('button', { name: 'Disabled' })).toBeInTheDocument()
    expect(service.updateOwnershipRule).toHaveBeenCalledWith('proj-1', 'r1', { is_active: false })
  })

  it('a refused switch or delete is said and changes nothing', async () => {
    service.updateOwnershipRule.mockRejectedValue(new Error('403'))
    service.deleteOwnershipRule.mockRejectedValue(new Error('403'))
    show()
    fireEvent.click(await screen.findByRole('button', { name: 'Active' }))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Failed to toggle rule'))
    click('Delete')
    fireEvent.click(screen.getAllByRole('button', { name: 'Delete' }).slice(-1)[0])
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Failed to delete rule'))
    expect(screen.getByRole('button', { name: 'Active' })).toBeInTheDocument()
  })

  it('a rule imported from CODEOWNERS wears the badge, not its internal service name', async () => {
    service.listOwnershipRules.mockResolvedValue([rule({ service_name: ownership.CODEOWNERS_SERVICE })])
    show()
    expect(await screen.findByTitle('Imported from a CODEOWNERS file')).toHaveTextContent('CODEOWNERS')
  })

  it('a failed read does not also claim there are no rules', async () => {
    service.listOwnershipRules.mockRejectedValue(new Error('503'))
    show()
    await screen.findByText('Could not load ownership rules')
    expect(screen.queryByText(/No ownership rules configured/)).toBeNull()
    service.listOwnershipRules.mockResolvedValue([])
    click('Retry')
    expect(await screen.findByText(/No ownership rules configured/)).toBeInTheDocument()
    expect(screen.queryByText('Could not load ownership rules')).toBeNull()
  })
})

describe('OwnershipEditorPage: CODEOWNERS import', () => {
  const open = async () => {
    show()
    fireEvent.click(await screen.findByRole('button', { name: 'Import CODEOWNERS' }))
  }
  const box = () => screen.getByPlaceholderText(/src\/api/)
  const text = '# owners\n\nsrc/api/** @org/backend\ndocs/ @alice\norphan-line\n'

  it('counts only lines that name an owner', async () => {
    await open()
    expect(screen.getByRole('button', { name: 'Import' })).toBeDisabled()
    fireEvent.change(box(), { target: { value: text } })
    expect(screen.getByText('2 owner lines detected')).toBeInTheDocument()
    fireEvent.change(box(), { target: { value: 'docs/ @alice' } })
    expect(screen.getByText('1 owner line detected')).toBeInTheDocument()
  })

  it('imports pasted text, says what was replaced, and re-reads the rules', async () => {
    service.importCodeowners.mockResolvedValue({ imported: 2, rules_created: 2, rules_replaced: 1, source: 'text', coverage: coverage(50) })
    await open()
    fireEvent.change(box(), { target: { value: text } })
    service.listOwnershipRules.mockResolvedValue([rule({ match_pattern: 'src/api/**' })])
    click('Import')
    expect(await screen.findByText('src/api/**')).toBeInTheDocument()
    expect(service.importCodeowners).toHaveBeenCalledWith('proj-1', { source: 'text', text })
    expect(toast.success).toHaveBeenCalledWith('Imported 2 rules (replaced 1)')
    expect(screen.queryByRole('button', { name: 'Import' })).toBeNull()
  })

  it('from GitHub sends no text, and a refusal keeps the form open', async () => {
    service.importCodeowners.mockRejectedValue({ response: { data: { detail: 'Offline mode is on' } } })
    await open()
    fireEvent.change(box(), { target: { value: text } })
    fireEvent.click(screen.getByRole('radio', { name: 'Fetch from GitHub' }))
    click('Import')
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Offline mode is on'))
    expect(service.importCodeowners).toHaveBeenCalledWith('proj-1', { source: 'github', text: undefined })
    expect(screen.getByRole('button', { name: 'Import' })).toBeEnabled()
  })

  it('an import that failed without a reason is said in words, not as a status code', async () => {
    service.importCodeowners.mockRejectedValue(refused(502))
    await open()
    fireEvent.change(box(), { target: { value: text } })
    click('Import')
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Import failed'))
  })
})

describe('OwnershipEditorPage: another project is chosen in the top bar', () => {
  const switchProject = async () => {
    service.listOwnershipRules.mockResolvedValue([rule({ id: 'r9', project_id: 'proj-2', match_pattern: 'search-*' })])
    act(() => useProjectStore.setState({ activeProjectId: 'proj-2' }))
    await screen.findByText('search-*')
  }

  it('pasted CODEOWNERS text does not come along: an import replaces the rules of the project it is sent to', async () => {
    show()
    await screen.findByText('auth-*')
    click('Import CODEOWNERS')
    fireEvent.change(screen.getByPlaceholderText(/src\/api/), { target: { value: 'src/api/** @org/backend' } })
    await switchProject()
    expect(screen.queryByRole('button', { name: 'Import' })).toBeNull()
  })

  it('a half-typed rule does not come along either', async () => {
    show()
    await screen.findByText('auth-*')
    click('Add Rule')
    type(/Match Pattern/, 'com.pay.*')
    await switchProject()
    expect(screen.queryByRole('button', { name: 'Create Rule' })).toBeNull()
    click('Add Rule')
    expect(screen.getByLabelText(/Match Pattern/)).toHaveValue('')
  })
})

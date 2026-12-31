/**
 * PolicyEditorPage: opening, saving, creating and publishing one policy, over
 * the real reads (`usePolicies`, `usePolicy`) and a small fake server, so what
 * the page shows after a write is what a reader would see
 * (`PolicyEditorPage.test.tsx` covers the refused publish and the versions).
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { Link, MemoryRouter, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { SwrMutateBridge } from '@/components/SwrMutateBridge'
import {
  createPolicy, DEFAULT_HARD_CAPS, DEFAULT_KIND_RULES, DEFAULT_PASS_RATE_BANDS, DEFAULT_THRESHOLDS, DEFAULT_WEIGHTS,
  getPolicy, getPolicyHistory, listPolicies, publishPolicy, type PolicyDocument, type PolicySummary, updatePolicy,
} from '@/services/policyService'
import { useAuthStore } from '@/store/authStore'
import { useProjectStore } from '@/store/projectStore'
import PolicyEditorPage from './PolicyEditorPage'

vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))
vi.mock('@/components/runs/RunPicker', () => ({ default: () => null }))
vi.mock('@/services/policyService', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/policyService')>()),
  createPolicy: vi.fn(), getPolicy: vi.fn(), getPolicyHistory: vi.fn(), listPolicies: vi.fn(), publishPolicy: vi.fn(), updatePolicy: vi.fn(),
}))

const doc = (go: number): PolicyDocument => ({
  schema_version: 1, thresholds: { ...DEFAULT_THRESHOLDS, go_threshold: go }, dimension_weights: DEFAULT_WEIGHTS, rules: [],
  pass_rate_bands: DEFAULT_PASS_RATE_BANDS, hard_caps: DEFAULT_HARD_CAPS, kind_rules: DEFAULT_KIND_RULES,
})
const policy = (id: string, over: Partial<PolicySummary>): PolicySummary => ({
  id, project_id: 'proj-pay', version: 1, name: id, description: null, rules: doc(20), is_active: false, is_draft: true,
  created_by: 'admin', activated_by: null, activated_at: null, created_at: '2026-10-01T09:00:00Z', updated_at: null, ...over,
})
/** What the server holds; every write below changes it, every read answers from it. */
let stored: PolicySummary[]

function Bar() {
  const navigate = useNavigate()
  return (
    <nav>
      <output data-testid="where">{useLocation().pathname}</output>
      <button onClick={() => navigate(-1)}>Browser back</button>
      <Link to="/policies">All policies</Link>
      <Link to="/releases">Releases</Link>
      {stored.map((p) => <Link key={p.id} to={`/policies/${p.id}`}>open {p.id}</Link>)}
    </nav>
  )
}
/** The app's two policy routes (`App.tsx`), and another page to leave to. */
function open(...entries: string[]) {
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
      <SwrMutateBridge />
      <MemoryRouter initialEntries={entries}>
        <Bar />
        <Routes>
          <Route path="policies" element={<PolicyEditorPage />} />
          <Route path="policies/:policyId" element={<PolicyEditorPage />} />
          <Route path="releases" element={<p>The releases page</p>} />
        </Routes>
      </MemoryRouter>
    </SWRConfig>,
  )
}
const press = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }))
const go = (name: string) => fireEvent.click(screen.getByRole('link', { name }))
const set = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })
const valueOf = (label: string) => (screen.getByLabelText(label) as HTMLInputElement).value
const where = () => screen.getByTestId('where').textContent
const refusal = (status: number, detail: string) => Object.assign(new Error(`Request failed with status code ${status}`), { response: { status, data: { detail } } })
const settle = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)) })

beforeEach(() => {
  vi.resetAllMocks()
  stored = [
    policy('draft-a', { name: 'Payments gate', description: 'Nightly gate', version: 2 }),
    policy('draft-b', { name: 'Search gate', project_id: null, version: 3, rules: doc(33) }),
    policy('live', { name: 'Live gate', description: 'In force', is_draft: false, is_active: true, rules: doc(11) }),
  ]
  const read = (id: string) => {
    const found = stored.find((p) => p.id === id)
    if (!found) throw new Error('404')
    return found
  }
  vi.mocked(listPolicies).mockImplementation(async () => [...stored])
  vi.mocked(getPolicy).mockImplementation(async (id) => read(id))
  const change = (id: string, over: Partial<PolicySummary>) => { stored = stored.map((p) => (p.id === id ? { ...p, ...over } : p)); return read(id) }
  vi.mocked(updatePolicy).mockImplementation(async (id, payload) => change(id, payload))
  vi.mocked(publishPolicy).mockImplementation(async (id) => change(id, { is_draft: false, is_active: true }))
  vi.mocked(createPolicy).mockImplementation(async (payload) => {
    stored = [...stored, policy('made', { ...payload, rules: payload.rules, project_id: payload.project_id ?? null })]
    return read('made')
  })
  useAuthStore.setState({ user: { id: 'admin', role: 'ADMIN' } as never })
  useProjectStore.setState({ projects: [{ id: 'proj-pay', name: 'Payments' }, { id: 'proj-web', name: 'Website' }] as never })
})
afterEach(() => {
  useAuthStore.setState({ user: null })
  useProjectStore.setState({ projects: [] })
})

describe('PolicyEditorPage: saving a draft', () => {
  it('opens on the stored values and sends every one, changed or not; one save at a time', async () => {
    let answer: () => void = () => undefined
    vi.mocked(updatePolicy).mockReturnValueOnce(new Promise((resolve) => { answer = () => resolve(stored[0]) }))
    open('/policies/draft-a')
    expect(await screen.findByRole('heading', { name: 'Edit: Payments gate' })).toBeInTheDocument()
    expect(screen.getByText('Draft · v2 · Project: Payments')).toBeInTheDocument()
    expect(screen.getByText('Set when the policy was created. For another project, create a new policy.')).toBeInTheDocument()
    expect(valueOf('Description')).toBe('Nightly gate')
    set('Name', 'Payments gate 2')
    set('Description', 'Nightly and release')
    set('Go below risk score', '12')
    press('Save Draft')
    expect(screen.getByRole('button', { name: 'Saving...' })).toBeDisabled()
    await act(async () => answer())

    expect(vi.mocked(updatePolicy).mock.calls).toEqual([['draft-a', { name: 'Payments gate 2', description: 'Nightly and release', rules: doc(12) }]])
    expect(toast.success).toHaveBeenCalledWith('Policy saved')
    expect(where()).toBe('/policies/draft-a')
    expect(screen.getByRole('button', { name: 'Save Draft' })).toBeEnabled()
    expect(createPolicy).not.toHaveBeenCalled()
  })

  it('test plan runs block the release only once that is switched on (TM-5)', async () => {
    open('/policies/draft-a')
    await screen.findByDisplayValue('Payments gate')
    press(/Test plan runs/)
    const box = screen.getByLabelText('Test plan runs block the release')
    expect(box).not.toBeChecked()
    press('Save Draft')
    await waitFor(() => expect(updatePolicy).toHaveBeenCalledTimes(1))
    // A document that never had the setting is not given one.
    expect(vi.mocked(updatePolicy).mock.calls[0][1].rules).not.toHaveProperty('manual_runs')
    await screen.findByRole('button', { name: 'Save Draft' })
    fireEvent.click(screen.getByLabelText('Test plan runs block the release'))
    press('Save Draft')
    await waitFor(() => expect(updatePolicy).toHaveBeenCalledTimes(2))
    expect(vi.mocked(updatePolicy).mock.calls[1][1].rules).toHaveProperty('manual_runs', { blocking: true })
  })

  it('a refused save keeps what was typed and claims nothing', async () => {
    vi.mocked(updatePolicy).mockRejectedValueOnce(new Error('Network Error'))
    open('/policies/draft-a')
    await screen.findByDisplayValue('Payments gate')
    set('Go below risk score', '12')
    press('Save Draft')
    await waitFor(() => expect(toast.error).toHaveBeenCalledTimes(1))
    expect(toast.success).not.toHaveBeenCalled()
    expect(valueOf('Go below risk score')).toBe('12')
    expect(screen.getByRole('button', { name: 'Save Draft' })).toBeEnabled()
  })

  it('a refused save shows the server\'s sentence, never the status code', async () => {
    vi.mocked(updatePolicy).mockRejectedValueOnce(Object.assign(new Error('Request failed with status code 409'), {
      response: { status: 409, data: { detail: 'Cannot edit a published policy. Create a new version instead.' } },
    }))
    open('/policies/draft-a')
    await screen.findByDisplayValue('Payments gate')
    press('Save Draft')
    await waitFor(() => expect(toast.error).toHaveBeenCalledTimes(1))
    expect(toast.error).toHaveBeenCalledWith('Cannot edit a published policy. Create a new version instead.')
  })

  it('going from one draft to another shows the other one\'s values', async () => {
    open('/policies/draft-a')
    await screen.findByDisplayValue('Payments gate')
    go('open draft-b')
    expect(await screen.findByDisplayValue('Search gate')).toBeInTheDocument()
    expect(valueOf('Go below risk score')).toBe('33')
    // A policy with no description must not keep the last one's.
    expect(valueOf('Description')).toBe('')
    expect(screen.getByText('Draft · v3 · System default')).toBeInTheDocument()
  })

  it('a saved draft that is opened again shows what was saved', async () => {
    open('/policies/draft-a')
    await screen.findByDisplayValue('Payments gate')
    set('Go below risk score', '12')
    press('Save Draft')
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Policy saved'))
    go('Releases')
    expect(screen.getByText('The releases page')).toBeInTheDocument()
    go('open draft-a')
    await screen.findByDisplayValue('Payments gate')
    await settle()
    expect(valueOf('Go below risk score')).toBe('12')
  })

  it('and shows it at once, not the old values until the server answers', async () => {
    open('/policies/draft-a')
    await screen.findByDisplayValue('Payments gate')
    set('Go below risk score', '12')
    press('Save Draft')
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Policy saved'))
    go('Releases')
    vi.mocked(getPolicy).mockReturnValue(new Promise(() => undefined))
    go('open draft-a')
    expect(valueOf('Go below risk score')).toBe('12')
  })

  /** Opens the draft, leaves it, and lets `change` happen on the server before it is opened again. */
  const reopenAfter = async (change: () => void) => {
    open('/policies/draft-a')
    await screen.findByDisplayValue('Payments gate')
    go('Releases')
    change()
    go('open draft-a')
  }

  it('a draft that someone else saved meanwhile is opened on their values', async () => {
    await reopenAfter(() => { stored[0] = { ...stored[0], description: 'Changed by a colleague', rules: doc(44) } })
    await waitFor(() => expect(valueOf('Go below risk score')).toBe('44'))
    expect(valueOf('Description')).toBe('Changed by a colleague')
  })

  it.each([
    { field: 'Name', typed: 'Payments gate 2' },
    { field: 'Description', typed: 'Nightly and release' },
    { field: 'Go below risk score', typed: '12' },
  ])('an answer that arrives after $field was changed leaves the form alone', async ({ field, typed }) => {
    let answer: () => void = () => undefined
    await reopenAfter(() => {
      const theirs = { ...stored[0], version: 3, name: 'Theirs', description: 'Theirs', rules: doc(44) }
      vi.mocked(getPolicy).mockReturnValueOnce(new Promise((resolve) => { answer = () => resolve(theirs) }))
    })
    set(field, typed)
    await act(async () => answer())
    // It is in: the header names its version.
    expect(await screen.findByText('Draft · v3 · Project: Payments')).toBeInTheDocument()
    expect(valueOf(field)).toBe(typed)
    expect(screen.getByRole('button', { name: 'Save Draft' })).toBeEnabled()
  })

  // The API has no way to move a draft to another project.
  it('the project of a stored draft is either saved or cannot be changed', async () => {
    open('/policies/draft-a')
    await screen.findByDisplayValue('Payments gate')
    const project = screen.getByLabelText('Project') as HTMLSelectElement
    if (project.disabled) return
    set('Project', 'proj-web')
    press('Save Draft')
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Policy saved'))
    expect(vi.mocked(updatePolicy).mock.calls[0][1]).toMatchObject({ project_id: 'proj-web' })
  })

  // Its form would hold the built-in defaults: a name and one click would replace the stored rules with them.
  it('a policy that could not be read offers no Save Draft and no Publish', async () => {
    vi.mocked(getPolicy).mockRejectedValue(refusal(404, 'Policy not found'))
    open('/policies/draft-a')
    expect(await screen.findByText('Policy not found')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Save Draft' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Publish' })).toBeNull()
  })

  it('a server that failed is not "Policy not found": the page says so, and Retry opens the policy', async () => {
    vi.mocked(getPolicy).mockRejectedValueOnce(refusal(503, 'Database is busy'))
    open('/policies/draft-a')
    expect(await screen.findByText('Database is busy')).toBeInTheDocument()
    expect(screen.queryByText('Policy not found')).toBeNull()
    expect(screen.queryByLabelText('Name')).toBeNull()
    press('Retry')
    expect(await screen.findByDisplayValue('Payments gate')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Save Draft' })).toBeInTheDocument()
  })

  it('an open policy that cannot be read again keeps its form and says why', async () => {
    await reopenAfter(() => { vi.mocked(getPolicy).mockRejectedValue(refusal(503, 'Database is busy')) })
    expect(await screen.findByText('Database is busy')).toBeInTheDocument()
    expect(valueOf('Name')).toBe('Payments gate')
  })
})

describe('PolicyEditorPage: a new policy', () => {
  it('is created for the project chosen, then opens as a draft; Back does not return to the empty form', async () => {
    open('/policies')
    press(/New Policy/)
    expect(where()).toBe('/policies/new')
    expect(screen.getByText('New draft · System default')).toBeInTheDocument()
    set('Name', 'Website gate')
    set('Project', 'proj-web')
    expect(screen.getByText('New draft · Project: Website')).toBeInTheDocument()
    press('Save Draft')
    await waitFor(() => expect(where()).toBe('/policies/made'))
    expect(vi.mocked(createPolicy).mock.calls).toEqual([[{ project_id: 'proj-web', name: 'Website gate', description: '', rules: doc(20) }]])
    expect(toast.success).toHaveBeenCalledWith('Policy created')
    expect(await screen.findByText('Draft · v1 · Project: Website')).toBeInTheDocument()
    expect(updatePolicy).not.toHaveBeenCalled()

    press('Browser back')
    expect(where()).toBe('/policies')
  })

  it('back to System default is sent as no project', async () => {
    open('/policies/new')
    set('Name', 'Default gate')
    set('Project', 'proj-web')
    set('Project', '')
    press('Save Draft')
    await waitFor(() => expect(createPolicy).toHaveBeenCalledTimes(1))
    expect(vi.mocked(createPolicy).mock.calls[0][0].project_id).toBeNull()
  })

  it('New Policy after viewing a published one is empty and can be filled in', async () => {
    open('/policies/live')
    await screen.findByRole('heading', { name: 'View: Live gate' })
    go('All policies')
    press(/New Policy/)
    expect(screen.getByRole('heading', { name: 'New Policy' })).toBeInTheDocument()
    expect(valueOf('Name')).toBe('')
    expect(valueOf('Go below risk score')).toBe('20')
    expect(screen.getByRole('button', { name: 'Save Draft' })).toBeInTheDocument()
  })
})

describe('PolicyEditorPage: a new version of a published policy', () => {
  /** "New version from this", then the question's Create draft. */
  const branch = () => {
    press('New version from this')
    const question = screen.getByText(/^Create a draft copy of v1/).closest('[data-inline-confirm]') as HTMLElement
    fireEvent.click(within(question).getByRole('button', { name: 'Create draft' }))
  }

  it.each([
    { refusal: { response: { status: 409, data: { detail: 'A draft of this policy already exists' } } }, says: 'A draft of this policy already exists' },
    { refusal: { response: { status: 500, data: {} } }, says: 'Could not create the draft' },
  ])('a refusal says "$says" and stays on the published one, ready for another try', async ({ refusal, says }) => {
    vi.mocked(createPolicy).mockRejectedValueOnce(refusal)
    open('/policies/live')
    await screen.findByRole('heading', { name: 'View: Live gate' })
    branch()
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(says))
    expect(toast.success).not.toHaveBeenCalled()
    expect(where()).toBe('/policies/live')

    branch()
    await waitFor(() => expect(where()).toBe('/policies/made'))
    expect(vi.mocked(createPolicy).mock.calls[1]).toEqual([{ project_id: 'proj-pay', name: 'Live gate', description: 'In force', rules: doc(11) }])
  })

  it('another version opens from the list of versions, with its own values', async () => {
    vi.mocked(getPolicyHistory).mockImplementation(async (projectId) => stored.filter((p) => p.project_id === projectId))
    open('/policies/live')
    await screen.findByRole('heading', { name: 'View: Live gate' })
    press(/^Versions/)
    const versions = await screen.findByRole('list', { name: 'Policy versions' })
    expect(within(versions).getAllByRole('listitem').map((item) => item.textContent)).toEqual([
      expect.stringContaining('v2 · DraftPayments gate'), expect.stringContaining('v1 · ActiveLive gate'),
    ])
    fireEvent.click(within(versions).getByRole('button', { name: 'Open' }))
    expect(await screen.findByRole('heading', { name: 'Edit: Payments gate' })).toBeInTheDocument()
    expect(where()).toBe('/policies/draft-a')
    expect(valueOf('Go below risk score')).toBe('20')
  })
})

describe('PolicyEditorPage: publishing', () => {
  it('a published draft turns read-only at once and offers the next version', async () => {
    open('/policies/draft-a')
    await screen.findByDisplayValue('Payments gate')
    press('Publish')
    const question = screen.getByText(/It will become active and the previous version will be deactivated/).closest('[data-inline-confirm]') as HTMLElement
    fireEvent.click(within(question).getByRole('button', { name: 'Publish' }))
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Policy published and activated'))
    expect(vi.mocked(publishPolicy).mock.calls).toEqual([['draft-a']])
    expect(screen.getByRole('heading', { name: 'View: Payments gate' })).toBeInTheDocument()
    expect(screen.getByText('Published (read-only) · v2 · Project: Payments')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Save Draft' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Publish' })).toBeNull()
    for (const label of ['Name', 'Project', 'Description', 'Go below risk score', 'Conditional starts at (%)']) expect(screen.getByLabelText(label), label).toBeDisabled()
    expect(screen.queryByLabelText('Add rule')).toBeNull()
    expect(screen.getByRole('button', { name: 'New version from this' })).toBeInTheDocument()
  })

  // Publish sends the policy's id only.
  it('a published policy shows what was published, not changes that were never saved', async () => {
    open('/policies/draft-a')
    await screen.findByDisplayValue('Payments gate')
    set('Go below risk score', '12')
    press('Publish')
    fireEvent.click(within(document.querySelector('[data-inline-confirm]') as HTMLElement).getByRole('button', { name: 'Publish' }))
    await screen.findByRole('heading', { name: 'View: Payments gate' })
    expect(valueOf('Go below risk score')).toBe('20')
    // Opened again before the server answers, it is still the published one.
    go('Releases')
    vi.mocked(getPolicy).mockReturnValue(new Promise(() => undefined))
    go('open draft-a')
    expect(screen.getByText('Published (read-only) · v2 · Project: Payments')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Save Draft' })).toBeNull()
  })
})

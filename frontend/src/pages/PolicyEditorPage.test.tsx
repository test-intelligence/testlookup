/**
 * PolicyEditorPage — release-gate policy authoring.
 *
 * This page had **zero** test coverage (backlog: "zero-coverage surfaces the
 * loop never reached"), and writing the coverage immediately found a defect:
 * **you could not create a policy at all.**
 *
 * `/policies/new` was registered as a STATIC route beside
 * `policies/:policyId`. React Router ranks a static segment above a dynamic
 * one, so that route won and `useParams().policyId` was `undefined`. The page
 * derives `listMode = isNew && !policyId`, which is then true — so
 * `/policies/new` rendered the LIST. The "New Policy" button on that list
 * navigates to `/policies/new`, i.e. straight back to the list it was clicked
 * from. The editor's own `isNew ? 'New Policy' : ...` heading was unreachable
 * code.
 *
 * Measured before the fix, rendering the real route table at `/policies/new`::
 *
 *     headings: ["Release Gate Policies"]   buttons: ["New Policy"]  inputs: []
 *
 * and after::
 *
 *     headings: ["New Policy", "Metadata", "Thresholds", ...]
 *     buttons:  ["Back to policies", "Save Draft", "Simulate"]
 *
 * The routes are therefore exercised through a real `<Routes>` here rather
 * than by mocking `useParams`: mocking the param would have hard-coded the
 * very thing that was broken, and the tests would have passed against the bug.
 *
 * The rest of the file guards the save-time validations, because what this
 * page writes decides whether a release reads GO / CONDITIONAL_GO / NO_GO, and
 * a broken validation fails *open* — it saves the incoherent policy.
 *
 * Threshold semantics read backwards until you know the composite is a RISK
 * score (higher = worse). From `criticality_service.evaluate`:
 *
 *     composite >= no_go_threshold  -> NO_GO
 *     composite >= go_threshold     -> CONDITIONAL_GO
 *     composite <  go_threshold     -> GO
 *
 * so `go_threshold` (20) sits BELOW `no_go_threshold` (55). The hint text is
 * pinned against those boundaries: the NO_GO hint read "Composite above this
 * → NO_GO", which is wrong at exactly the threshold — the backend returns
 * NO_GO there, so an operator setting 55 was told 55 would not trip it.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import PolicyEditorPage from './PolicyEditorPage'
import { useProjectStore } from '@/store/projectStore'
import { useAuthStore } from '@/store/authStore'

const mockCreatePolicy = vi.fn()
const mockPublishPolicy = vi.fn()
const mockToastError = vi.fn()
const mockToastSuccess = vi.fn()
const mockAppMutate = vi.fn()
const mockDeactivatePolicy = vi.fn()
const mockRefreshPolicies = vi.fn()
const mockDeletePolicy = vi.fn()
/** Every `usePolicies(enabled)` call, so a test can see the list asked for after a refused publish;
 *  `policies` is what the list shows (empty unless a test lists some). */
const listHook = vi.hoisted(() => ({ enabledCalls: [] as boolean[], policies: [] as unknown[], isError: false }))

vi.mock('react-hot-toast', () => ({
  default: { error: (m: string) => mockToastError(m), success: (m: string) => mockToastSuccess(m) },
}))

/** W11 GATE-02 (set-up only): the loaded policy, `null` (as every older case saw) unless a case sets one. */
const policyHook = vi.hoisted(() => ({ policy: null as unknown }))

vi.mock('@/hooks/usePolicyEditor', () => ({
  usePolicies: (enabled: boolean) => {
    listHook.enabledCalls.push(enabled)
    return { policies: listHook.policies, isLoading: false, isError: listHook.isError, mutate: mockRefreshPolicies }
  },
  usePolicy: () => ({ policy: policyHook.policy, isLoading: false, isError: false }),
}))

// W11 GATE-02 (set-up only): the simulator's run picker, a stand-in that
// records what the page binds it to and answers like the old typed field.
const runPicker = vi.hoisted(() => ({ props: [] as Record<string, unknown>[] }))
vi.mock('@/components/runs/RunPicker', () => ({
  default: (props: { label: string; value: string; onChange: (id: string) => void; projectId?: string | null }) => {
    runPicker.props.push(props)
    return <input aria-label={props.label} value={props.value} onChange={(e) => props.onChange(e.target.value)} />
  },
}))
// W11 GATE-02 (set-up only): the Versions history, read only once the disclosure opens.
const history = vi.hoisted(() => ({ rows: [] as unknown[], calls: [] as unknown[][] }))
vi.mock('@/hooks/usePolicyHistory', () => ({
  usePolicyHistory: (projectId: unknown, enabled: unknown) => {
    history.calls.push([projectId, enabled])
    return { data: history.rows, error: undefined, isLoading: false }
  },
}))

vi.mock('@/utils/swrCacheMutate', () => ({
  appMutate: (...a: unknown[]) => mockAppMutate(...a),
}))

vi.mock('../services/policyService', async () => {
  const actual = await vi.importActual<typeof import('../services/policyService')>(
    '../services/policyService',
  )
  return {
    ...actual,
    createPolicy: (...a: unknown[]) => mockCreatePolicy(...a),
    updatePolicy: vi.fn(),
    publishPolicy: (...a: unknown[]) => mockPublishPolicy(...a),
    deactivatePolicy: (...a: unknown[]) => mockDeactivatePolicy(...a),
    deletePolicy: (...a: unknown[]) => mockDeletePolicy(...a),
    simulatePolicy: vi.fn(),
  }
})

/**
 * Mirrors the App.tsx registration for the policy routes. If App.tsx regains a
 * static `policies/new` entry, this table must be updated with it — and the
 * first test below then fails, which is the point.
 */
function renderAt(path: string) {
  return render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="policies" element={<PolicyEditorPage />} />
          <Route path="policies/:policyId" element={<PolicyEditorPage />} />
        </Routes>
      </MemoryRouter>
    </SWRConfig>,
  )
}

const nameBox = () => screen.getByPlaceholderText(/policy name/i)
const saveButton = () => screen.getByRole('button', { name: /save draft/i })

/**
 * Numeric inputs, in DOM order. Selecting by displayed value is not safe here:
 * the defaults contain `20` twice (GO threshold and a hard cap) and `90`
 * twice, so `getByDisplayValue` throws on multiple matches.
 *
 * Order, verified by rendering the page: [0] GO threshold, [1] NO_GO
 * threshold, [2] pass-rate minimum, [3] hard-floor factor, [4..6] bands. The
 * hard caps and the dimension weights are in collapsed disclosures (UX
 * redesign P5), so they are not rendered until opened.
 */
const numbers = () => screen.getAllByRole('spinbutton') as HTMLInputElement[]
const goThreshold = () => numbers()[0]

const DIMENSION_LABELS = [
  'User impact', 'Environment sensitivity', 'Reproducibility', 'Likely regression',
  'Historical recurrence', 'Blast radius', 'Diagnosis uncertainty',
]
const disclosure = (title: string) => screen.getByRole('button', { name: new RegExp(`^${title}`) })
/** The seven weights, by their labels, after opening their disclosure. */
function weightInputs(): HTMLInputElement[] {
  const toggle = disclosure('Dimension weights')
  if (toggle.getAttribute('aria-expanded') !== 'true') fireEvent.click(toggle)
  return DIMENSION_LABELS.map(label => screen.getByLabelText(label) as HTMLInputElement)
}

function nameIt(value = 'Release gate') {
  fireEvent.change(nameBox(), { target: { value } })
}

beforeEach(() => {
  vi.clearAllMocks()
  listHook.enabledCalls.length = 0
  listHook.policies = []
  listHook.isError = false
  // Every write on this page is ADMIN on the API; these tests author policies.
  // What a QA lead sees is PolicyEditorPage.roles.test.tsx.
  useAuthStore.setState({ user: { id: 'admin', role: 'ADMIN' } as never })
})

describe('creating a policy is reachable', () => {
  it('renders the editor at /policies/new, not the list', () => {
    renderAt('/policies/new')

    // The bug: this route rendered "Release Gate Policies" with no inputs, so
    // the New Policy button was a loop back to its own list.
    expect(screen.getByRole('heading', { name: /^new policy$/i })).toBeInTheDocument()
    expect(nameBox()).toBeInTheDocument()
    expect(saveButton()).toBeInTheDocument()
  })

  it('still renders the list at /policies', () => {
    renderAt('/policies')

    expect(screen.getByRole('heading', { level: 1, name: 'Gate policies' })).toBeInTheDocument()
    expect(screen.queryByPlaceholderText(/policy name/i)).not.toBeInTheDocument()
  })

  it('still renders the editor for an existing policy id', () => {
    renderAt('/policies/abc123')

    // Distinct from the new-policy heading, so the two branches cannot be
    // confused by a selector that matches both.
    expect(screen.getByRole('heading', { name: /^edit:/i })).toBeInTheDocument()
    expect(nameBox()).toBeInTheDocument()
  })
})

describe('threshold semantics are described accurately', () => {
  it('says NO_GO triggers AT the threshold, not only above it', () => {
    renderAt('/policies/new')
    expect(screen.getByText('A risk score at or above this is a No-Go.')).toBeInTheDocument()
  })

  it('says a hard cap forces No-Go and which verdict each cap applies to (D-132, D-136)', () => {
    renderAt('/policies/new')
    fireEvent.click(disclosure('Hard caps'))
    // The classifier pins a breached cap to red / NO_GO; the editor said it stepped down one band.
    const caps = screen.getByText(/Exceeding any cap forces No-Go, whatever the pass rate/)
    expect(caps.textContent).not.toMatch(/one step/i)
    expect(caps.textContent).toMatch(/flaky and new-failure caps apply to the project readiness verdict on Home/)
  })

  it('says GO applies strictly below the GO threshold', () => {
    renderAt('/policies/new')
    // `composite < go_threshold -> GO`; AT the value it is CONDITIONAL_GO, so
    // "below this" is the correct word for this one.
    expect(screen.getByText('A risk score under this can be a Go (lower is better).')).toBeInTheDocument()
  })

  it('ships defaults that satisfy its own ordering rule', () => {
    renderAt('/policies/new')
    // 20 and 55: go below no_go. A default set that violates the validation
    // would make every fresh policy unsaveable.
    expect(goThreshold().value).toBe('20')
    expect(numbers()[1].value).toBe('55')
    expect(Number(goThreshold().value)).toBeLessThan(Number(numbers()[1].value))
  })
})

describe('save-time validation refuses incoherent policies', () => {
  it('requires a name', () => {
    renderAt('/policies/new')

    fireEvent.click(saveButton())

    expect(mockToastError).toHaveBeenCalledWith(expect.stringMatching(/name is required/i))
    expect(mockCreatePolicy).not.toHaveBeenCalled()
  })

  it('refuses a GO threshold that is not below the NO_GO threshold', async () => {
    renderAt('/policies/new')
    nameIt()

    // Inverted, the CONDITIONAL_GO band collapses and the two branches
    // overlap, so the verdict depends on evaluation order rather than policy.
    fireEvent.change(goThreshold(), { target: { value: '90' } })
    fireEvent.click(saveButton())

    await waitFor(() =>
      expect(mockToastError).toHaveBeenCalledWith(
        '"Go below risk score" must be less than "No-Go from risk score"',
      ),
    )
    expect(mockCreatePolicy).not.toHaveBeenCalled()
  })

  it('refuses dimension weights that do not sum to 1.0', async () => {
    renderAt('/policies/new')
    nameIt()

    // Weights form a weighted mean; off-sum silently rescales the composite
    // and shifts every verdict.
    // Must be an actual WEIGHT, not merely the first fractional input on the
    // page — that one is the hard-floor factor (0.7), and changing it leaves
    // the weight sum at 1.0, so the test would pass while asserting nothing.
    const weights = weightInputs()
    expect(weights.reduce((sum, el) => sum + Number(el.value), 0)).toBeCloseTo(1.0, 2)
    fireEvent.change(weights[0], { target: { value: '0.99' } })
    fireEvent.click(saveButton())

    await waitFor(() =>
      expect(mockToastError).toHaveBeenCalledWith(
        expect.stringMatching(/weights must sum to 1\.0/i),
      ),
    )
    expect(mockCreatePolicy).not.toHaveBeenCalled()
  })
})

describe('the editor layout (UX redesign P5 item 6)', () => {
  it('keeps the decision rules open and collapses the tuning behind them', () => {
    renderAt('/policies/new')

    for (const heading of ['Metadata', 'Thresholds', 'Pass-Rate Bands', 'Rules']) {
      expect(screen.getByRole('heading', { name: heading, level: 2 })).toBeInTheDocument()
    }
    // The old open sections are gone as headings: each is a disclosure now.
    for (const old of ['Hard Caps', 'Failure-Kind Weighting', 'Dimension Weights']) {
      expect(screen.queryByRole('heading', { name: old })).not.toBeInTheDocument()
    }
    for (const title of ['Hard caps', 'Failure-kind weighting', 'Dimension weights']) {
      expect(disclosure(title)).toHaveAttribute('aria-expanded', 'false')
    }
    // Collapsed means not rendered: the caps' and weights' fields are absent.
    expect(screen.queryByLabelText('P0 defects allowed')).not.toBeInTheDocument()
    expect(screen.queryByLabelText('User impact')).not.toBeInTheDocument()
    expect(numbers()).toHaveLength(7) // four thresholds, three bands

    fireEvent.click(disclosure('Hard caps'))
    expect(screen.getByLabelText('P0 defects allowed')).toHaveValue(0)
  })

  it('puts the open sections before the disclosures, inside the primary content', () => {
    const { container } = renderAt('/policies/new')
    const primary = container.querySelector('[data-primary]') as HTMLElement
    expect(primary).not.toBeNull()
    const rules = screen.getByRole('heading', { name: 'Rules', level: 2 })
    const firstDisclosure = container.querySelector('[data-disclosure]') as HTMLElement
    expect(primary.contains(rules)).toBe(true)
    expect(primary.contains(firstDisclosure)).toBe(true)
    expect(rules.compareDocumentPosition(firstDisclosure) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('states each collapsed section in its summary line', () => {
    renderAt('/policies/new')
    expect(disclosure('Hard caps')).toHaveTextContent('P0 defects ≤ 0 · flaky ≤ 10 · new failures (24h) ≤ 20')
    expect(disclosure('Failure-kind weighting')).toHaveTextContent('Off (opt-in)')
    expect(disclosure('Dimension weights')).toHaveTextContent('Sum: 1.00')
    expect(disclosure('Dimension weights')).not.toHaveTextContent('must be 1.00')
  })

  it('says an off-sum weight set is invalid while its section is closed', () => {
    renderAt('/policies/new')
    fireEvent.change(weightInputs()[0], { target: { value: '0.5' } })
    fireEvent.click(disclosure('Dimension weights')) // close it again
    expect(screen.queryByLabelText('User impact')).not.toBeInTheDocument()
    expect(disclosure('Dimension weights')).toHaveTextContent('Sum: 1.25 (must be 1.00)')
  })

  it('puts the simulator in its own right-hand column at >= 1280 px, after the form', () => {
    const { container } = renderAt('/policies/new')
    const layout = container.querySelector('[data-policy-layout]') as HTMLElement
    expect(layout.className).toContain('xl:grid-cols-[minmax(0,1fr)_360px]')
    const simulator = container.querySelector('[data-policy-simulator]') as HTMLElement
    expect(simulator.parentElement).toBe(layout)
    expect(simulator.className).toContain('xl:sticky')
    expect(screen.getByRole('heading', { name: 'Policy Simulator' })).toBeInTheDocument()
    const form = container.querySelector('[data-policy-form]') as HTMLElement
    expect(form.compareDocumentPosition(simulator) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('labels every metadata field, two side by side and the description full width', () => {
    renderAt('/policies/new')
    expect(screen.getByLabelText('Name')).toBe(nameBox())
    expect(screen.getByLabelText('Project')).toBeInTheDocument()
    const description = screen.getByLabelText('Description')
    expect(description.tagName).toBe('TEXTAREA')
    // The two short fields share one row; the textarea is outside that grid.
    const row = nameBox().closest('.grid') as HTMLElement
    expect(row.className).toContain('grid-cols-2')
    expect(row.contains(screen.getByLabelText('Project'))).toBe(true)
    expect(row.contains(description)).toBe(false)
  })

  // Browser E2E pass (2026-10-08): the project was a free-text "Project ID"
  // a person had to paste a UUID into.
  it('picks the project from a list, the system default first', () => {
    useProjectStore.setState({
      projects: [
        { id: 'p-1', name: 'Checkout' },
        { id: 'p-2', name: 'Payments' },
      ] as never,
    })
    renderAt('/policies/new')
    const picker = screen.getByLabelText('Project') as HTMLSelectElement
    expect(picker.tagName).toBe('SELECT')
    expect(Array.from(picker.options).map(o => o.textContent)).toEqual([
      'System default (every project)', 'Checkout', 'Payments',
    ])
    expect(picker.value).toBe('')
    fireEvent.change(picker, { target: { value: 'p-2' } })
    expect(picker.value).toBe('p-2')
    expect(screen.getByText('Project: Payments')).toBeInTheDocument()
  })

  it('has a compact header with the help topic, and "Back to policies" in the overflow menu', () => {
    const { container } = renderAt('/policies/new')
    expect(container.querySelector('[data-page-header]')).toHaveAttribute('data-compact', 'true')
    expect(screen.getByRole('button', { name: 'Help: New Policy' })).toHaveAttribute('data-help-topic', 'releases')
    expect(screen.queryByRole('button', { name: 'Back to policies' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'More actions' }))
    expect(screen.getByRole('menuitem', { name: 'Back to policies' })).toHaveAttribute('href', '/policies')
  })

  it('simulates the policy as edited, not as saved', async () => {
    const { simulatePolicy } = await import('../services/policyService')
    ;(simulatePolicy as ReturnType<typeof vi.fn>).mockResolvedValue({
      original_recommendation: 'NO_GO',
      simulated_recommendation: 'CONDITIONAL_GO',
      original_composite: 61.2,
      simulated_composite: 48.0,
      rule_evaluations: [],
      diff_summary: 'The lower NO_GO threshold changes the verdict.',
    })
    renderAt('/policies/new')
    fireEvent.change(goThreshold(), { target: { value: '15' } })
    fireEvent.change(screen.getByLabelText('Past run'), { target: { value: 'run-42' } })
    fireEvent.click(screen.getByRole('button', { name: 'Simulate' }))

    // Issue 998: the server's sentence keeps its meaning; its stored verdict reads as the verdict's word.
    await waitFor(() => expect(screen.getByText('The lower No-Go threshold changes the verdict.')).toBeInTheDocument())
    expect(simulatePolicy).toHaveBeenCalledWith(
      'run-42',
      expect.objectContaining({ thresholds: expect.objectContaining({ go_threshold: 15 }) }),
    )
    expect(screen.getByText('Conditional')).toHaveAttribute('data-decision', 'conditional')
    expect(screen.queryByText(/NO_GO|CONDITIONAL_GO|Composite:/)).toBeNull()
  })

  // D-139: the toast read Axios's "Request failed with status code 404" and dropped the server's sentence.
  it('a refused simulation shows the server sentence, not the status code', async () => {
    const { simulatePolicy } = await import('../services/policyService')
    const detail = 'No release decision found for this run. Trigger deep investigation first.'
    ;(simulatePolicy as ReturnType<typeof vi.fn>).mockRejectedValue(
      Object.assign(new Error('Request failed with status code 404'), { response: { status: 404, data: { detail } } }),
    )
    mockToastError.mockClear()
    renderAt('/policies/new')
    fireEvent.change(screen.getByLabelText('Past run'), { target: { value: 'run-54' } })
    fireEvent.click(screen.getByRole('button', { name: 'Simulate' }))
    await waitFor(() => expect(mockToastError).toHaveBeenCalledWith(detail))
    expect(mockToastError).not.toHaveBeenCalledWith(expect.stringMatching(/status code/))
  })
})

describe('the list (UX redesign P5)', () => {
  it('has a compact header with the help topic and New Policy as its one action', () => {
    const { container } = renderAt('/policies')
    expect(container.querySelector('[data-page-header]')).toHaveAttribute('data-compact', 'true')
    expect(screen.getByRole('button', { name: 'Help: Gate policies' })).toHaveAttribute(
      'data-help-anchor',
      'the-decision-rules-in-order',
    )
    expect(screen.getByRole('button', { name: /new policy/i })).toBeInTheDocument()
  })
})

describe('a valid policy is saved', () => {
  it('creates the policy when every validation passes', async () => {
    mockCreatePolicy.mockResolvedValue({ id: 'pol-1' })
    renderAt('/policies/new')
    nameIt('Nightly gate')

    fireEvent.click(saveButton())

    await waitFor(() => expect(mockCreatePolicy).toHaveBeenCalledTimes(1))
    // The validations must not reject the page's own defaults — a gate that
    // refuses its shipped configuration is worse than no gate.
    expect(mockToastError).not.toHaveBeenCalled()
    expect(mockCreatePolicy).toHaveBeenCalledWith(
      expect.objectContaining({ name: 'Nightly gate' }),
    )
  })
})

/**
 * EXEC-05 (owner decision D44): a slowdown blocks a release only through the
 * opt-in "Performance regression" rule. A new policy does not have it; adding
 * it saves a `perf_regression` rule with its thresholds.
 */
describe('the Performance regression rule is opt-in', () => {
  it('is offered, absent from a new policy, and saved with its thresholds when added', async () => {
    mockCreatePolicy.mockResolvedValue({ id: 'pol-1' })
    const { container } = renderAt('/policies/new')
    expect(container.querySelector('[data-policy-rule="perf_regression"]')).toBeNull()
    const add = screen.getByLabelText('Add rule') as HTMLSelectElement
    expect([...add.options].map(o => o.textContent)).toContain('Performance regression')

    fireEvent.change(add, { target: { value: 'perf_regression' } })
    const rule = container.querySelector('[data-policy-rule="perf_regression"]') as HTMLElement
    expect(rule).not.toBeNull()
    expect((screen.getByLabelText('Max slower tests') as HTMLInputElement).value).toBe('0')
    expect((screen.getByLabelText('Min σ above baseline') as HTMLInputElement).value).toBe('3')
    expect((screen.getByLabelText('Suite slower by (×)') as HTMLInputElement).value).toBe('1.5')
    fireEvent.change(screen.getByLabelText('Max slower tests'), { target: { value: '2' } })

    nameIt('Perf gate')
    fireEvent.click(saveButton())
    await waitFor(() => expect(mockCreatePolicy).toHaveBeenCalledTimes(1))
    const created = mockCreatePolicy.mock.calls[0][0] as { rules: { rules: { type: string; enabled: boolean; params: Record<string, unknown> }[] } }
    const [saved] = created.rules.rules.filter(r => r.type === 'perf_regression')
    expect(saved.enabled).toBe(true)
    expect(saved.params).toEqual({ max_spikes: 2, min_sigma: 3, suite_ratio: 1.5, max_suite_regressions: 0, action: 'BLOCK' })
  })
})

/**
 * GATE-03: two admins publishing two drafts of one scope at once. The database
 * now keeps one active policy per scope, and the loser gets a 409 with a
 * sentence. The page showed TWO toasts: the interceptor's (the server's detail)
 * and its own `err.message`, Axios's "Request failed with status code 409".
 * The request now suppresses the interceptor's toast (`policyService`); the
 * page shows one, carrying the detail, and reloads the list so the winner's
 * Active badge is what the reader sees next.
 */
/** The header's Publish, then the strip's Publish (W27b: the question is asked in the page). */
function publishThroughTheStrip() {
  fireEvent.click(screen.getByRole('button', { name: 'Publish' }))
  const asked = document.querySelector('[data-inline-confirm]') as HTMLElement
  fireEvent.click(within(asked).getByRole('button', { name: 'Publish' }))
}

describe('a refused publish', () => {
  const RACE =
    'Another policy was published for this scope at the same moment. Reload the policies and publish again if you still want this version.'

  function refuse(status: number, detail: unknown) {
    mockPublishPolicy.mockRejectedValue(
      Object.assign(new Error(`Request failed with status code ${status}`), { response: { status, data: { detail } } }),
    )
  }

  it('shows exactly one toast, the server sentence, and reloads the policy list', async () => {
    refuse(409, RACE)
    renderAt('/policies/pol-9')
    expect(listHook.enabledCalls.every((enabled) => !enabled)).toBe(true)

    publishThroughTheStrip()

    await waitFor(() => expect(mockToastError).toHaveBeenCalledTimes(1))
    expect(mockPublishPolicy).toHaveBeenCalledWith('pol-9')
    expect(mockToastError).toHaveBeenCalledWith(RACE)
    expect(mockToastError).not.toHaveBeenCalledWith(expect.stringMatching(/status code/))
    // The list is revalidated and shown: the winner's Active badge, not this draft's stale editor.
    expect(mockAppMutate).toHaveBeenCalledWith(['release-gate-policies'])
    await waitFor(() => expect(screen.getByRole('heading', { level: 1, name: 'Gate policies' })).toBeInTheDocument())
    expect(listHook.enabledCalls[listHook.enabledCalls.length - 1]).toBe(true)
  })

  it('says "Policy is already published" for the same draft published twice', async () => {
    refuse(409, 'Policy is already published')
    renderAt('/policies/pol-9')
    publishThroughTheStrip()
    await waitFor(() => expect(mockToastError).toHaveBeenCalledTimes(1))
    expect(mockToastError).toHaveBeenCalledWith('Policy is already published')
  })

  it('stays on the editor for a failure that is not a conflict, still with one toast', async () => {
    mockPublishPolicy.mockRejectedValue(new Error('Network Error'))
    renderAt('/policies/pol-9')
    publishThroughTheStrip()
    await waitFor(() => expect(mockToastError).toHaveBeenCalledTimes(1))
    expect(mockToastError).toHaveBeenCalledWith('Publish failed')
    expect(screen.getByRole('heading', { name: /^edit:/i })).toBeInTheDocument()
  })
})

/**
 * W27b PAN-05 (Y1, Y2): Publish and Deactivate ask in the page, not with the
 * browser's prompt. The first click sends nothing; the strip's own button is
 * the only sender, once; Cancel and Escape send nothing; the sentence is the
 * old prompt's, word for word.
 */
const ACTIVE_POLICY = {
  id: 'p-active', name: 'Checkout gate', version: 2, is_active: true, is_draft: false,
  project_id: null, created_at: '2026-10-01T00:00:00Z', description: '', rules: {},
}
const PUBLISH_SENTENCE = 'Publish this policy? It will become active and the previous version will be deactivated.'

const strip = () => document.querySelector('[data-inline-confirm]') as HTMLElement | null

describe('Publish and Deactivate ask in the page', () => {
  it('Publish: the header button only asks, right under the page header; the strip sends once', async () => {
    const confirmSpy = vi.spyOn(window, 'confirm')
    mockPublishPolicy.mockResolvedValue(undefined)
    const { container } = renderAt('/policies/pol-9')

    fireEvent.click(screen.getByRole('button', { name: 'Publish' }))
    expect(mockPublishPolicy).not.toHaveBeenCalled()
    const asked = strip() as HTMLElement
    expect(asked).not.toBeNull()
    expect(asked.querySelector('p')?.textContent).toBe(PUBLISH_SENTENCE)
    // Right under the page header, in the page (no overlay).
    expect(container.querySelector('[data-page-header]')?.nextElementSibling).toBe(asked)
    expect(container.querySelector('[aria-modal], [role="dialog"]')).toBeNull()

    fireEvent.click(within(asked).getByRole('button', { name: 'Publish' }))
    expect(strip()).toBeNull()
    await waitFor(() => expect(mockToastSuccess).toHaveBeenCalledWith('Policy published and activated'))
    expect(mockPublishPolicy).toHaveBeenCalledTimes(1)
    expect(mockPublishPolicy).toHaveBeenCalledWith('pol-9')
    expect(confirmSpy).not.toHaveBeenCalled()
    confirmSpy.mockRestore()
  })

  it('Publish: Cancel and Escape close the strip and send nothing', () => {
    renderAt('/policies/pol-9')
    fireEvent.click(screen.getByRole('button', { name: 'Publish' }))
    fireEvent.click(within(strip() as HTMLElement).getByRole('button', { name: 'Cancel' }))
    expect(strip()).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'Publish' }))
    fireEvent.keyDown(within(strip() as HTMLElement).getByRole('button', { name: 'Cancel' }), { key: 'Escape' })
    expect(strip()).toBeNull()
    expect(mockPublishPolicy).not.toHaveBeenCalled()
  })

  it('Deactivate: asks right under its policy card; the strip sends once and re-reads the list', async () => {
    const confirmSpy = vi.spyOn(window, 'confirm')
    listHook.policies = [ACTIVE_POLICY]
    mockDeactivatePolicy.mockResolvedValue(undefined)
    renderAt('/policies')

    fireEvent.click(screen.getByRole('button', { name: 'Deactivate' }))
    expect(mockDeactivatePolicy).not.toHaveBeenCalled()
    const asked = strip() as HTMLElement
    expect(asked.querySelector('p')?.textContent).toBe('Deactivate this policy?')
    const card = screen.getByText('Checkout gate').closest('.card') as HTMLElement
    expect(card.nextElementSibling).toBe(asked.closest('[data-in-page-row]'))
    expect(card.contains(asked)).toBe(false)

    fireEvent.click(within(asked).getByRole('button', { name: 'Deactivate' }))
    expect(strip()).toBeNull()
    await waitFor(() => expect(mockToastSuccess).toHaveBeenCalledWith('Policy deactivated'))
    expect(mockDeactivatePolicy).toHaveBeenCalledTimes(1)
    expect(mockDeactivatePolicy).toHaveBeenCalledWith('p-active')
    expect(mockRefreshPolicies).toHaveBeenCalledTimes(1)
    expect(confirmSpy).not.toHaveBeenCalled()
    confirmSpy.mockRestore()
  })

  it('Deactivate: Escape in the strip is Cancel', () => {
    listHook.policies = [ACTIVE_POLICY]
    renderAt('/policies')
    fireEvent.click(screen.getByRole('button', { name: 'Deactivate' }))
    fireEvent.keyDown(within(strip() as HTMLElement).getByRole('button', { name: 'Cancel' }), { key: 'Escape' })
    expect(strip()).toBeNull()
    expect(mockDeactivatePolicy).not.toHaveBeenCalled()
  })
})

// ── W11 GATE-02: versions, New version from this, the run picker (cases ADDED) ──
describe('a published policy: its versions, a new version from it, the simulator picker (W11 GATE-02)', () => {
  const DOC_V3 = {
    schema_version: 1,
    thresholds: { go_threshold: 20, no_go_threshold: 55, pass_rate_minimum: 90, pass_rate_hard_floor_factor: 0.7 },
    dimension_weights: {
      user_impact: 0.25, env_sensitivity: 0.1, reproducibility: 0.15, regression_likely: 0.2,
      hist_recurrence: 0.1, blast_radius: 0.15, diagnosis_conf: 0.05,
    },
    rules: [],
    pass_rate_bands: { orange_min: 90, yellow_min: 95, green_min: 99 },
    hard_caps: { max_p0_defects: 0, max_flaky_count: 10, max_new_failures_24h: 20 },
    kind_rules: { enabled: false },
  }
  const DOC_V4 = { ...DOC_V3, pass_rate_bands: { orange_min: 92, yellow_min: 97, green_min: 99 } }
  const row = (version: number, over: Record<string, unknown> = {}) => ({
    id: `pol-v${version}`, project_id: 'proj-pay', version, name: 'Payments gate', description: 'Nightly gate',
    rules: version === 4 ? DOC_V4 : DOC_V3, is_active: false, is_draft: false,
    created_by: 'u-priya', created_by_name: 'priya', activated_by: null, activated_by_name: null,
    activated_at: null, created_at: '2026-10-01T09:00:00Z', updated_at: null, ...over,
  })
  const V4 = row(4, { is_active: true, activated_by: 'u-omar', activated_by_name: 'omar', activated_at: '2026-10-02T10:00:00Z' })
  const V3 = row(3)

  function Where() {
    return <p data-testid="where">{useLocation().pathname}</p>
  }
  function renderPolicy(path = '/policies/pol-v4') {
    return render(
      <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
        <MemoryRouter initialEntries={[path]}>
          <Where />
          <Routes>
            <Route path="policies/:policyId" element={<PolicyEditorPage />} />
          </Routes>
        </MemoryRouter>
      </SWRConfig>,
    )
  }

  beforeEach(() => {
    policyHook.policy = V4
    history.rows = [V3, V4]
    history.calls.length = 0
    runPicker.props.length = 0
    mockCreatePolicy.mockReset()
    mockToastSuccess.mockReset()
  })
  afterEach(() => {
    policyHook.policy = null
    history.rows = []
  })

  it('D-13: the failure-kind rules say where kinds come from, without calling them AI-classified', () => {
    renderPolicy()
    fireEvent.click(screen.getByRole('button', { name: /Failure-kind weighting/ }))
    expect(screen.getByText(/Failure kinds come from the analysis/)).toBeInTheDocument()
    expect(screen.queryByText(/AI-classified/)).toBeNull()
  })

  it('as ADMIN, New version from this posts the loaded version and opens the draft', async () => {
    mockCreatePolicy.mockResolvedValue({ ...row(5, { is_draft: true }), id: 'pol-v5' })
    renderPolicy()
    expect(screen.getByRole('heading', { name: 'View: Payments gate' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'New version from this' }))
    // D-140: the header button only asks; the strip's Create draft sends.
    fireEvent.click(within(strip() as HTMLElement).getByRole('button', { name: 'Create draft' }))
    await waitFor(() => expect(mockCreatePolicy).toHaveBeenCalledTimes(1))
    expect(mockCreatePolicy).toHaveBeenCalledWith({
      project_id: 'proj-pay', name: 'Payments gate', description: 'Nightly gate', rules: DOC_V4,
    })
    await waitFor(() => expect(screen.getByTestId('where')).toHaveTextContent('/policies/pol-v5'))
    expect(mockToastSuccess).toHaveBeenCalledWith('Draft v5 created from v4.')
  })

  it('D-140: New version from this asks under the header first; Cancel and Escape create nothing', () => {
    const { container } = renderPolicy()
    fireEvent.click(screen.getByRole('button', { name: 'New version from this' }))
    expect(mockCreatePolicy).not.toHaveBeenCalled()
    const asked = strip() as HTMLElement
    expect(asked.querySelector('p')?.textContent).toBe(
      'Create a draft copy of v4? It opens in the editor and changes nothing until you publish it.',
    )
    expect(container.querySelector('[data-page-header]')?.nextElementSibling).toBe(asked)

    fireEvent.click(within(asked).getByRole('button', { name: 'Cancel' }))
    expect(strip()).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'New version from this' }))
    fireEvent.keyDown(within(strip() as HTMLElement).getByRole('button', { name: 'Cancel' }), { key: 'Escape' })
    expect(strip()).toBeNull()
    expect(mockCreatePolicy).not.toHaveBeenCalled()
  })

  it('as a QA lead: no New version from this, but Versions and Compare read', () => {
    useAuthStore.setState({ user: { id: 'lead', role: 'QA_LEAD' } as never })
    renderPolicy()
    expect(screen.queryByRole('button', { name: 'New version from this' })).not.toBeInTheDocument()
    // Closed on load: the history is not read until it is opened.
    expect(history.calls).toEqual([])
    fireEvent.click(screen.getByRole('button', { name: /^Versions/ }))
    expect(history.calls[0]).toEqual(['proj-pay', true])
    const list = screen.getByRole('list', { name: 'Policy versions' })
    expect(within(list).getByText('v4 · Active')).toBeInTheDocument()
    expect(within(list).getByText('v3 · Published')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('checkbox', { name: 'Compare v3' }))
    fireEvent.click(screen.getByRole('checkbox', { name: 'Compare v4' }))
    fireEvent.click(screen.getByRole('button', { name: 'Compare v3 → v4' }))
    expect(screen.getByRole('list', { name: 'Changed settings' })).toHaveTextContent('Go starts at: 95% → 97%')
  })

  it('the simulator picks a run of the POLICY\'s project', () => {
    renderPolicy()
    const last = runPicker.props[runPicker.props.length - 1]
    expect(last.projectId).toBe('proj-pay')
  })

  it('the system default simulates against the top bar scope (no project bound)', () => {
    policyHook.policy = { ...V4, project_id: null }
    renderPolicy()
    expect(runPicker.props[runPicker.props.length - 1].projectId).toBeNull()
  })
})

// ── D-141: the list puts the active policy and the drafts first; a draft can be deleted ──
describe('D-141: active and drafts first, past versions closed, a draft can be deleted', () => {
  const listRow = (id: string, name: string, over: Record<string, unknown>) => ({
    id, name, version: 1, project_id: null, created_at: '2026-10-01T00:00:00Z', description: '', rules: {},
    is_active: false, is_draft: false, ...over,
  })
  const ACTIVE = listRow('p-on', 'Live gate', { version: 4, is_active: true })
  const DRAFT = listRow('p-draft', 'Next gate', { version: 5, is_draft: true })
  const PAST = listRow('p-old', 'Old gate', { version: 3 })
  const NO_ACTIVE = 'No active policy: the built-in rule applies.'
  const past = () => document.querySelector('[data-policy-past-versions]') as HTMLElement | null
  const primary = () => document.querySelector('[data-primary]') as HTMLElement | null

  it('with only a past version: says the built-in rule applies, and the version is under a closed Past versions', () => {
    listHook.policies = [PAST]
    renderAt('/policies')
    expect(screen.getByText(NO_ACTIVE)).toBeInTheDocument()
    expect(primary()).toBeNull()
    const toggle = within(past() as HTMLElement).getByRole('button', { name: /^Past versions/ })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    expect(toggle).toHaveTextContent('1 version')
    expect(screen.queryByText('Old gate')).toBeNull()
    fireEvent.click(toggle)
    expect(within(past() as HTMLElement).getByText('Old gate')).toBeInTheDocument()
    expect(within(past() as HTMLElement).getByText('Inactive')).toBeInTheDocument()
    // Kept: a past version offers View, not Delete or Deactivate.
    expect(within(past() as HTMLElement).getByRole('button', { name: 'View' })).toBeInTheDocument()
    expect(within(past() as HTMLElement).queryByRole('button', { name: /Delete|Deactivate/ })).toBeNull()
  })

  it('with an active policy: active first, then the draft; the past version waits behind the section; no built-in sentence', () => {
    listHook.policies = [DRAFT, PAST, ACTIVE]
    renderAt('/policies')
    expect(screen.queryByText(NO_ACTIVE)).toBeNull()
    const names = Array.from((primary() as HTMLElement).querySelectorAll('.card .font-medium')).map(n => n.textContent)
    expect(names).toEqual(['Live gate', 'Next gate'])
    expect(within(past() as HTMLElement).getByRole('button', { name: /^Past versions/ })).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByText('Old gate')).toBeNull()
  })

  it('a failed list read does not claim that nothing is active', () => {
    listHook.isError = true
    renderAt('/policies')
    expect(screen.getByText('Could not load policies')).toBeInTheDocument()
    expect(screen.queryByText(NO_ACTIVE)).toBeNull()
  })

  it('a draft\'s Delete asks under its card; the strip deletes once, toasts, re-reads the list', async () => {
    listHook.policies = [ACTIVE, DRAFT]
    mockDeletePolicy.mockResolvedValue(undefined)
    renderAt('/policies')
    // Only the draft offers Delete; only the active policy offers Deactivate.
    expect(screen.getAllByRole('button', { name: 'Delete' })).toHaveLength(1)
    expect(screen.getAllByRole('button', { name: 'Deactivate' })).toHaveLength(1)

    fireEvent.click(screen.getByRole('button', { name: 'Delete' }))
    expect(mockDeletePolicy).not.toHaveBeenCalled()
    const asked = strip() as HTMLElement
    expect(asked.querySelector('p')?.textContent).toBe(
      'Delete this draft? It was never published, so no verdict used it. This cannot be undone.',
    )
    const card = screen.getByText('Next gate').closest('.card') as HTMLElement
    expect(card.nextElementSibling).toBe(asked.closest('[data-in-page-row]'))

    fireEvent.click(within(asked).getByRole('button', { name: 'Delete' }))
    expect(strip()).toBeNull()
    await waitFor(() => expect(mockToastSuccess).toHaveBeenCalledWith('Draft deleted'))
    expect(mockDeletePolicy).toHaveBeenCalledTimes(1)
    expect(mockDeletePolicy).toHaveBeenCalledWith('p-draft')
    expect(mockRefreshPolicies).toHaveBeenCalledTimes(1)
  })

  it('a refused delete toasts the server sentence and re-reads the list', async () => {
    listHook.policies = [DRAFT]
    mockDeletePolicy.mockRejectedValue({
      response: { status: 409, data: { detail: 'This draft is named by a stored release decision, so it is kept.' } },
    })
    renderAt('/policies')
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }))
    fireEvent.click(within(strip() as HTMLElement).getByRole('button', { name: 'Delete' }))
    await waitFor(() => expect(mockToastError).toHaveBeenCalledWith('This draft is named by a stored release decision, so it is kept.'))
    expect(mockRefreshPolicies).toHaveBeenCalledTimes(1)
  })

  it('Cancel on the Delete question deletes nothing', () => {
    listHook.policies = [DRAFT]
    renderAt('/policies')
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }))
    fireEvent.click(within(strip() as HTMLElement).getByRole('button', { name: 'Cancel' }))
    expect(strip()).toBeNull()
    expect(mockDeletePolicy).not.toHaveBeenCalled()
  })

  it('a QA lead sees the draft with no Delete', () => {
    useAuthStore.setState({ user: { id: 'lead', role: 'QA_LEAD' } as never })
    listHook.policies = [DRAFT]
    renderAt('/policies')
    expect(screen.getByText('Next gate')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Delete' })).toBeNull()
  })
})

/**
 * TM-4 A5: in a project that requires electronic signatures, what each
 * decision sends, what it is signed on, and what a refusal leaves on the
 * screen. The form's own parts: components/testManagement/signing.test.tsx.
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { MemoryRouter } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { ReactNode } from 'react'

vi.mock('react-hot-toast', () => ({ default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }))
vi.mock('@/hooks/useMfaStatus', () => ({ useMfaStatus: () => ({ data: { enabled: false } }) }))
vi.mock('@/hooks/usePermissions', () => ({ usePermissions: () => ({ hasRole: () => true, isQaLead: true, isQaEngineer: true }) }))
vi.mock('@/hooks/useReleases', () => ({ useReleases: () => ({ data: { items: [] } }) }))
vi.mock('@/hooks/useTestLibrary', () => ({ useLibraryHealth: () => ({ data: { suite_names: [] } }) }))
vi.mock('@/hooks/useFeatureFlags', () => ({ useFeatureEnabled: (key: string) => !['test_case_folders', 'test_case_custom_fields'].includes(key), useFeatureFlagStatus: () => true }))
vi.mock('@/components/testManagement/SignatureList', () => ({ default: () => null }))
vi.mock('@/services/ragGenerationService', () => ({ ragService: { rejectCase: vi.fn(), acceptCase: vi.fn() } }))
vi.mock('@/services/pullRequests', () => ({ pullRequests: { rejectDraft: vi.fn(), acceptDraft: vi.fn(), acceptDrafts: vi.fn() } }))
vi.mock('@/services/testManagementService', async (importOriginal) => ({
  ...await importOriginal<typeof import('@/services/testManagementService')>(),
  testManagementService: {
    transitionCase: vi.fn(), reviewAction: vi.fn(), getAllowedTransitions: vi.fn(), listCases: vi.fn(), previewBaseline: vi.fn(), createBaseline: vi.fn(),
    listBaselines: vi.fn(), listPlans: vi.fn(), closePlanRun: vi.fn(), getPlanRunSignOff: vi.fn(), updateStrategy: vi.fn(), listStrategies: vi.fn(),
  },
}))

import GenerationReviewPanel from '@/components/rag/GenerationReviewPanel'
import LifecyclePanel from '@/components/testManagement/LifecyclePanel'
import CaseApprovals from '@/pages/inbox/CaseApprovals'
import { pullRequests } from '@/services/pullRequests'
import { ragService } from '@/services/ragGenerationService'
import { testManagementService } from '@/services/testManagementService'
import { useAuthStore } from '@/store/authStore'
import { useProjectStore } from '@/store/projectStore'
import { RUN_ID, counts, planRun } from '@/test/planRunMocks'
import type { ManagedTestCase, TestStrategy } from '@/types/test-management'
import ApprovalsTab from './ApprovalsTab'
import BaselineCreateForm from './BaselineCreateForm'
import CaseStatusControl from './CaseStatusControl'
import PullRequestDecisions from './PullRequestDecisions'
import RunCloseForm from './RunCloseForm'
import StrategyTab, { STRATEGY_STALE } from './StrategyTab'

const service = vi.mocked(testManagementService)
const P = 'project-1'
const WRONG = 'The password is not correct. Nothing was signed.'
const refusal = (status: number, detail: unknown) => ({ response: { status, data: { detail } } })
const SIGNED = { meaning: 'verified', method: 'password', proof: 'pw' }

const show = (ui: ReactNode) => render(
  <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}><MemoryRouter>{ui}</MemoryRouter></SWRConfig>,
)
const press = (name: string) => fireEvent.click(screen.getByRole('button', { name }))
const last = (name: string) => screen.getAllByRole('button', { name }).slice(-1)[0] as HTMLButtonElement
function sign() {
  fireEvent.change(screen.getByLabelText('Meaning'), { target: { value: 'verified' } })
  fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'pw' } })
}
const testCase = (over: Partial<ManagedTestCase> = {}): ManagedTestCase => ({
  id: 'c-1', project_id: P, title: 'Verify refund email', test_type: 'functional', priority: 'high', severity: 'major', test_suite_id: null,
  status: 'under_review', version: 4, is_automated: false, automation_status: 'not_automated', ai_generated: false,
  allowed_actions: ['approve', 'reject', 'request_changes'], created_at: '2026-10-01T15:00:00Z', updated_at: '2026-10-05T15:00:00Z', ...over,
})

beforeEach(() => {
  vi.resetAllMocks()
  act(() => {
    useProjectStore.setState({ activeProjectId: P, projects: [{ id: P, name: 'Shop', require_electronic_signatures: true }] as never })
    useAuthStore.setState({ user: { id: 'lead', username: 'lea', full_name: 'Lea Lead', role: 'QA_LEAD' } as never })
  })
  service.listCases.mockImplementation(async (_project, params) => {
    const items = params?.status === 'under_review' ? [testCase()] : []
    return { items, total: items.length, page: 1, size: 50, pages: 1 }
  })
  service.listBaselines.mockResolvedValue({ items: [], total: 0, page: 1, size: 200, pages: 0 })
  service.listPlans.mockResolvedValue({ items: [], total: 0, page: 1, size: 100, pages: 0 } as never)
})
afterEach(() => act(() => {
  useProjectStore.setState({ activeProjectId: 'all', projects: [] })
  useAuthStore.setState({ user: null })
}))

describe('approving and rejecting a test case', () => {
  const approve = async (notes: string) => {
    fireEvent.click(await screen.findByRole('button', { name: 'Approve' }))
    fireEvent.change(screen.getByRole('textbox', { name: /Review notes/ }), { target: { value: notes } })
    expect(last('Approve')).toBeDisabled()
    sign()
    fireEvent.click(last('Approve'))
  }
  const sent = { action: 'approve', expected_version: 4, notes: 'Read it', signature: SIGNED }

  it.each([
    ['the Approvals tab', () => <ApprovalsTab projectId={P} lifecycleV2 />],
    ['the Inbox', () => <CaseApprovals />],
  ])('%s sends the signature with the version shown, and says why it was refused', async (_where, ui) => {
    service.transitionCase.mockRejectedValueOnce(refusal(400, WRONG)).mockResolvedValue(testCase({ status: 'approved', version: 5 }))
    show(ui())
    await approve('Read it')
    await waitFor(() => expect(vi.mocked(toast.error).mock.calls).toEqual([[WRONG]]))
    // The notes stay, the password does not.
    expect(screen.getByRole('textbox', { name: /Review notes/ })).toHaveValue('Read it')
    await waitFor(() => expect(screen.getByLabelText('Password')).toHaveValue(''))
    sign()
    fireEvent.click(last('Approve'))
    await waitFor(() => expect(toast.success).toHaveBeenCalled())
    expect(service.transitionCase.mock.calls).toEqual([['c-1', sent], ['c-1', sent]])
  })

  it('without the governed lifecycle the older review call carries it too', async () => {
    service.reviewAction.mockResolvedValue(testCase({ status: 'approved', version: 5 }))
    show(<ApprovalsTab projectId={P} lifecycleV2={false} />)
    await approve('Read it')
    await waitFor(() => expect(service.reviewAction.mock.calls).toEqual([['c-1', 'approve', 'Read it', { expected_version: 4, signature: SIGNED }]]))
  })

  it('the Lifecycle tab', async () => {
    service.getAllowedTransitions.mockResolvedValue([{ action: 'approve', allowed: true }] as never)
    service.transitionCase.mockResolvedValue(testCase({ status: 'approved', version: 5 }))
    show(<LifecyclePanel caseItem={testCase()} onChanged={() => undefined} />)
    await approve('Read it')
    await waitFor(() => expect(service.transitionCase.mock.calls).toEqual([['c-1', sent]]))
  })

  it('a lead approving their own case from its details', async () => {
    service.transitionCase.mockResolvedValue(testCase({ status: 'approved', version: 5 }))
    show(
      <CaseStatusControl
        caseItem={testCase({ status: 'review_requested', author_id: 'lead', allowed_actions: ['approve'] })} currentUserId="lead" onChanged={() => undefined}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: /^Approve/ }))
    fireEvent.change(screen.getByRole('textbox', { name: /Reason/ }), { target: { value: 'Mine' } })
    sign()
    fireEvent.click(screen.getAllByRole('button', { name: /^Approve/ }).slice(-1)[0])
    await waitFor(() => expect(service.transitionCase).toHaveBeenCalledWith('c-1', expect.objectContaining({ action: 'approve', signature: SIGNED })))
  })
})

describe('rejecting a draft', () => {
  it('a generated one: signed under its card, on the version that was generated', async () => {
    const reject = vi.mocked(ragService.rejectCase).mockRejectedValueOnce(refusal(400, WRONG)).mockResolvedValue(undefined)
    const tc = { title: 'Pay by card', steps: [], test_type: 'functional', priority: 'high', severity: 'major' }
    show(
      <GenerationReviewPanel
        projectId={P}
        result={{ batch_id: 'b', generation_mode: 'raw', test_cases: [tc, { ...tc, title: 'Other' }], citations: [], coverage_summary: null, gaps_noted: [], created_ids: ['c-1', 'c-2'] } as never}
      />,
    )
    fireEvent.click(screen.getAllByRole('button', { name: 'Reject draft' })[1])
    expect(reject).not.toHaveBeenCalled()
    expect(last('Sign and reject')).toBeDisabled()
    sign()
    press('Sign and reject')
    await waitFor(() => expect(vi.mocked(toast.error).mock.calls).toEqual([[WRONG]]))
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'pw' } })
    press('Sign and reject')
    await screen.findByText('Rejected')
    expect(reject.mock.calls).toEqual([['b', 'c-2', SIGNED], ['b', 'c-2', SIGNED]])
    expect(screen.queryByLabelText('Password')).not.toBeInTheDocument()
  })

  it('a pull request one', async () => {
    const draft = { id: 'c-1', version: 1, disposition: 'pending', evidence: [], title: 'Pay by card' }
    const data = { project_id: P, batch_id: 'b', can_decide: true, cases: [draft], rejection_reasons: ['too vague'] }
    vi.mocked(pullRequests.rejectDraft).mockResolvedValue(undefined)
    show(<PullRequestDecisions data={data as never} draft={draft as never} refresh={async () => undefined} busy={false} setBusy={() => undefined} notify={() => undefined} />)
    press('Reject')
    fireEvent.change(screen.getByLabelText('Rejection reason'), { target: { value: 'too vague' } })
    expect(screen.getByRole('button', { name: 'Confirm rejection' })).toBeDisabled()
    sign()
    press('Confirm rejection')
    await waitFor(() => expect(pullRequests.rejectDraft).toHaveBeenCalledWith('b', draft, 'too vague', '', SIGNED))
  })
})

describe('creating a baseline', () => {
  it('signs the cases that were counted; when they changed, the new number is shown before the next signature', async () => {
    const CHANGED = 'The test cases changed after they were counted.'
    service.previewBaseline
      .mockResolvedValueOnce({ count: 2, by_status: { approved: 2 }, source_label: 'x', content_digest: 'd1' })
      .mockResolvedValue({ count: 3, by_status: { approved: 3 }, source_label: 'x', content_digest: 'd2' })
    service.createBaseline.mockRejectedValueOnce(refusal(409, CHANGED)).mockResolvedValue({ id: 'b-1', name: 'R1', item_count: 3 } as never)
    const onCreated = vi.fn()
    show(<BaselineCreateForm projectId={P} onClose={() => undefined} onCreated={onCreated} />)
    const status = () => document.querySelector('[data-baseline-preview]') as HTMLElement
    await waitFor(() => expect(status()).toHaveTextContent(/^2 test cases/))
    fireEvent.change(screen.getByLabelText('Name *'), { target: { value: 'R1' } })
    expect(last('Create baseline')).toBeDisabled()
    sign()
    press('Create baseline')
    expect(await screen.findByText(CHANGED)).toBeInTheDocument()
    await waitFor(() => expect(status()).toHaveTextContent(/^3 test cases/))
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'pw' } })
    press('Create baseline')
    await waitFor(() => expect(onCreated).toHaveBeenCalled())
    expect(service.createBaseline.mock.calls.map(([body]) => [body.expected_digest, body.signature])).toEqual([['d1', SIGNED], ['d2', SIGNED]])
  })
})

describe('closing a run', () => {
  const form = (over = {}) => {
    const on = { onCancel: vi.fn(), onClosed: vi.fn(), onRefused: vi.fn(async () => undefined) }
    show(<RunCloseForm run={planRun({ project_id: P, ...over })} {...on} />)
    return on
  }

  it('signs the results it read when it opened; results recorded since are read again and shown', async () => {
    const RECORDED = 'Results were recorded after you opened this form.'
    service.getPlanRunSignOff
      .mockResolvedValueOnce({ ...counts({ total: 3, passed: 1, not_run: 2 }), content_digest: 'd1' })
      .mockResolvedValue({ ...counts({ total: 3, passed: 2, not_run: 1 }), content_digest: 'd2' })
    service.closePlanRun.mockRejectedValueOnce(refusal(409, RECORDED)).mockResolvedValue(planRun({ state: 'closed' }))
    const on = form()
    expect(last('Sign and close run')).toBeDisabled()
    await screen.findByText(/You are signing: 1 of 3 run/)
    sign()
    press('Sign and close run')
    expect(await screen.findByRole('alert')).toHaveTextContent(RECORDED)
    expect(on.onRefused).toHaveBeenCalledWith(RECORDED)
    await screen.findByText(/You are signing: 2 of 3 run/)
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'pw' } })
    press('Sign and close run')
    await waitFor(() => expect(on.onClosed).toHaveBeenCalled())
    expect(service.closePlanRun.mock.calls).toEqual([
      [RUN_ID, { expected_digest: 'd1', signature: SIGNED }], [RUN_ID, { expected_digest: 'd2', signature: SIGNED }],
    ])
  })

  it('cannot be signed while the results are not read, and offers to read them again', async () => {
    service.getPlanRunSignOff.mockRejectedValueOnce(refusal(500, null)).mockResolvedValue({ ...counts(), content_digest: 'd1' })
    form()
    const again = await screen.findByRole('button', { name: 'Try again' })
    sign()
    expect(last('Sign and close run')).toBeDisabled()
    fireEvent.click(again)
    await waitFor(() => expect(last('Sign and close run')).toBeEnabled())
  })
})

describe('approving a strategy', () => {
  const strategy = (over: Partial<TestStrategy> = {}): TestStrategy => ({
    id: 's-1', project_id: P, name: 'Checkout strategy', version: 3, version_label: '1.0', status: 'draft', ai_generated: false,
    created_at: '2026-09-01T12:00:00Z', updated_at: '2026-09-01T12:00:00Z', ...over,
  })
  const choose = async (status: string) => fireEvent.change(await screen.findByLabelText('Strategy status'), { target: { value: status } })

  it('asks for the signature first, on the version shown; another status is not signed', async () => {
    service.listStrategies.mockResolvedValue([strategy()])
    service.updateStrategy.mockResolvedValue(strategy({ version: 4 }))
    show(<StrategyTab projectId={P} followAiTask={() => undefined} />)
    await choose('active')
    await waitFor(() => expect(service.updateStrategy.mock.calls).toEqual([['s-1', { status: 'active', expected_version: 3 }]]))
    await waitFor(() => expect(screen.getByLabelText('Strategy status')).toBeEnabled())
    await choose('approved')
    expect(service.updateStrategy).toHaveBeenCalledTimes(1)
    const box = document.querySelector('[data-strategy-approve]') as HTMLElement
    expect(box).toHaveTextContent('Approve Checkout strategy, version 3?')
    sign()
    fireEvent.click(within(box).getByRole('button', { name: 'Sign and approve' }))
    await waitFor(() => expect(service.updateStrategy).toHaveBeenLastCalledWith('s-1', { status: 'approved', expected_version: 3, signature: SIGNED }))
    await waitFor(() => expect(document.querySelector('[data-strategy-approve]')).toBeNull())
  })

  it('a refusal about the account is said as it is, not as a changed strategy', async () => {
    const NO_PASSWORD = 'Your account signs in through your identity provider.'
    service.listStrategies.mockResolvedValue([strategy()])
    service.updateStrategy
      .mockRejectedValueOnce(refusal(409, NO_PASSWORD)).mockRejectedValueOnce(refusal(409, { current_version: 4, message: 'x' }))
    show(<StrategyTab projectId={P} followAiTask={() => undefined} />)
    await choose('approved')
    sign()
    press('Sign and approve')
    await waitFor(() => expect(vi.mocked(toast.error).mock.calls[0]).toEqual([NO_PASSWORD]))
    // The form is still open for another way to sign.
    await waitFor(() => expect(screen.getByLabelText('Password')).toBeEnabled())
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'pw' } })
    press('Sign and approve')
    await waitFor(() => expect(vi.mocked(toast.error).mock.calls[1][0]).toBe(STRATEGY_STALE))
  })
})

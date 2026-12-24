/**
 * DefectPromotionModal: what Promote sends, what its answer and its refusal
 * look like, and what the draft says about the cluster
 * (`DefectPromotionModal.test.tsx` covers the approval hand-over and where the
 * form opens). The real hooks and permissions; only the service is stubbed.
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { AxiosError } from 'axios'
import { useState } from 'react'
import { MemoryRouter } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { defectPromotionService } from '@/services/defectPromotionService'
import { useAuthStore } from '@/store/authStore'
import type { DefectCandidateResponse, DefectPromotionResponse } from '@/types/defect-promotion'
import DefectPromotionModal from './DefectPromotionModal'

vi.mock('@/services/defectPromotionService', () => ({ defectPromotionService: { getCandidate: vi.fn(), promote: vi.fn() } }))
const service = vi.mocked(defectPromotionService)

const draft = (over: Partial<DefectCandidateResponse> = {}): DefectCandidateResponse => ({
  cluster_id: 'c-1', run_id: 'r-1', title: 'NPE in checkout', description: 'What failed…', severity: 'CRITICAL', component: 'checkout', owner_team: 'payments',
  labels: ['regression', 'automated-test'], duplicate_hint: '', duplicate_detected: false, duplicate_defect_id: null, criticality_scores: {}, composite_score: 0,
  evidence_bundle: { stack_traces: [], log_anomalies: [], data_sources: [] }, failure_category: 'PRODUCT_BUG', member_count: 3, ...over,
})
const stored = (over: Partial<DefectPromotionResponse> = {}): DefectPromotionResponse => ({
  defect_id: 'd-1', cluster_id: 'c-1', severity: 'CRITICAL', title: 'NPE in checkout', owner_team: 'payments', component: 'checkout', duplicate_detected: false,
  duplicate_defect_id: null, jira_ticket: null, jira_url: null, approval_status: 'approved', requires_approval: false, policy_reasons: null, ...over,
})
/** What axios rejects with: its own message, and the server's sentence in the body. */
const refused = (status: number, detail: string) =>
  new AxiosError(`Request failed with status code ${status}`, 'ERR_BAD_REQUEST', undefined, undefined, { status, data: { detail } } as never)

const onSuccess = vi.fn()
/** The failure block that files the defect: the form opens and closes in it. */
function Host() {
  const [isOpen, setOpen] = useState(true)
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>File defect</button>
      {isOpen && <DefectPromotionModal runId="r-1" clusterId="c-1" clusterLabel="NPE cluster" onClose={() => setOpen(false)} onSuccess={onSuccess} />}
    </>
  )
}
const open = () => render(
  <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}><MemoryRouter><Host /></MemoryRouter></SWRConfig>,
)
const openDrafted = async () => { open(); await screen.findByDisplayValue('NPE in checkout') }
const field = (label: string | RegExp) => screen.getByLabelText(label)
const type = (label: string | RegExp, value: string) => fireEvent.change(field(label), { target: { value } })
const promote = () => screen.getByRole('button', { name: /Promote to Defect|Promoting…/ })
const formClosed = () => expect(screen.queryByRole('region', { name: 'Promote to Defect' })).toBeNull()

beforeEach(() => {
  vi.resetAllMocks()
  useAuthStore.setState({ user: { id: 'eng', role: 'QA_ENGINEER' } as never })
  service.getCandidate.mockResolvedValue(draft())
  service.promote.mockResolvedValue(stored())
})
afterEach(() => act(() => useAuthStore.setState({ user: null })))

describe('DefectPromotionModal: what is sent', () => {
  it('the draft as the server wrote it, and no Jira project unless one is typed', async () => {
    open()
    expect(screen.getByText('Assembling defect candidate…')).toBeInTheDocument()
    await screen.findByDisplayValue('NPE in checkout')
    expect(screen.queryByText('Assembling defect candidate…')).toBeNull()
    fireEvent.click(promote())
    await screen.findByText('Defect promoted successfully')
    expect(service.getCandidate.mock.calls).toEqual([['r-1', 'c-1']])
    expect(service.promote.mock.calls).toEqual([['r-1', 'c-1', {
      title: 'NPE in checkout', severity: 'CRITICAL', component: 'checkout', owner_team: 'payments', labels: ['regression', 'automated-test'],
      description: 'What failed…', project_key: undefined,
    }]])
  })

  it('every change, trimmed; the labels one by one, the Jira key in capitals', async () => {
    await openDrafted()
    type(/^Title/, '  Checkout fails on gift cards ')
    fireEvent.click(within(screen.getByRole('group', { name: 'Severity' })).getByRole('button', { name: 'LOW' }))
    type('Component', ' cart ')
    type('Owner Team', ' web ')
    type(/^Labels/, ' gift-card,, checkout , ')
    type('Description', '  Steps: pay with a gift card  ')
    type(/^Jira Project Key/, ' shop ')
    expect(field(/^Jira Project Key/)).toHaveValue(' SHOP ')
    fireEvent.click(promote())
    await screen.findByText('Defect promoted successfully')
    expect(service.promote.mock.calls[0][2]).toEqual({
      title: 'Checkout fails on gift cards', severity: 'LOW', component: 'cart', owner_team: 'web', labels: ['gift-card', 'checkout'],
      description: 'Steps: pay with a gift card', project_key: 'SHOP',
    })
  })

  it('nothing without a title', async () => {
    await openDrafted()
    type(/^Title/, '   ')
    expect(promote()).toBeDisabled()
  })

  it('a draft that could not be made is said, and the form still files what is typed', async () => {
    service.getCandidate.mockRejectedValue(refused(404, 'Cluster c-1 not found for run r-1'))
    open()
    expect(await screen.findByText(/Could not load defect candidate/)).toBeInTheDocument()
    type(/^Title/, 'Checkout fails')
    fireEvent.click(promote())
    await waitFor(() => expect(service.promote.mock.calls[0]?.[2]).toEqual({
      title: 'Checkout fails', severity: 'HIGH', component: '', owner_team: '', labels: [], description: '', project_key: undefined,
    }))
    await screen.findByText('Defect promoted successfully')
  })
})

describe('DefectPromotionModal: while it is sent and afterwards', () => {
  it('cannot be sent twice nor closed until the answer is in; then Close is all it offers', async () => {
    let answer: () => void = () => undefined
    service.promote.mockReturnValueOnce(new Promise((done) => { answer = () => done(stored()) }))
    await openDrafted()
    fireEvent.click(promote())
    expect(promote()).toHaveTextContent('Promoting…')
    expect(promote()).toBeDisabled()
    fireEvent.keyDown(field(/^Title/), { key: 'Escape' })
    expect(screen.getByRole('region', { name: 'Promote to Defect' })).toBeInTheDocument()
    await act(async () => answer())
    expect(screen.getByText('d-1')).toBeInTheDocument()
    expect(onSuccess.mock.calls).toEqual([['d-1', null, 'approved']])
    expect(screen.queryByLabelText(/^Title/)).toBeNull()
    fireEvent.click(screen.getByText('Close', { selector: 'button' }))
    formClosed()
  })

  it('names the defect it may repeat, and links the Jira ticket', async () => {
    service.promote.mockResolvedValueOnce(stored({ duplicate_detected: true, duplicate_defect_id: 'd-0', jira_url: 'https://jira.example.test/browse/SHOP-7' }))
    await openDrafted()
    fireEvent.click(promote())
    expect(await screen.findByText(/^Possible duplicate detected/)).toHaveTextContent('Possible duplicate detected — defect ID: d-0')
    expect(screen.getByRole('link', { name: 'View Jira ticket' })).toHaveAttribute('href', 'https://jira.example.test/browse/SHOP-7')
  })

  it('a ticket address that is no web address is not offered as a link', async () => {
    service.promote.mockResolvedValueOnce(stored({ jira_url: 'javascript:alert(1)' }))
    await openDrafted()
    fireEvent.click(promote())
    await screen.findByText('Defect promoted successfully')
    expect(screen.queryByRole('link')).toBeNull()
  })

  it('a refusal keeps what was typed, and the next try takes the old message away', async () => {
    service.promote.mockRejectedValueOnce(new AxiosError('Network Error', 'ERR_NETWORK'))
    await openDrafted()
    type(/^Title/, 'Checkout fails')
    fireEvent.click(promote())
    const message = await screen.findByText(/Network Error|Failed to promote/)
    expect(field(/^Title/)).toHaveValue('Checkout fails')
    expect(onSuccess).not.toHaveBeenCalled()
    let answer: () => void = () => undefined
    service.promote.mockReturnValueOnce(new Promise((done) => { answer = () => done(stored()) }))
    fireEvent.click(promote())
    expect(message).not.toBeInTheDocument()
    await act(async () => answer())
    expect(screen.getByText('Defect promoted successfully')).toBeInTheDocument()
  })

  // For a 404 (the run was analysed again and the cluster is gone) nothing else says it: the shared toast leaves 404 out.
  it('a refusal says what the server said', async () => {
    service.promote.mockRejectedValueOnce(refused(404, 'Cluster c-1 not found for run r-1'))
    await openDrafted()
    fireEvent.click(promote())
    await waitFor(() => expect(promote()).toBeEnabled())
    expect(screen.getByText(/Cluster c-1 not found for run r-1/)).toBeInTheDocument()
  })

  it('a cluster that already has an open defect is refused in the form, which stays', async () => {
    service.promote.mockRejectedValueOnce(refused(409, 'An open defect already covers this cluster.'))
    await openDrafted()
    fireEvent.click(promote())
    expect(await screen.findByText('An open defect already covers this cluster.')).toBeInTheDocument()
    expect(field(/^Title/)).toHaveValue('NPE in checkout')
    expect(onSuccess).not.toHaveBeenCalled()
  })
})

describe('DefectPromotionModal: typing while the draft is on its way', () => {
  const TYPED = 'Checkout fails on gift cards'
  /** Whether the title that was typed is taken away once the draft is in. */
  const replaced = () => waitFor(() => expect(field(/^Title/)).not.toHaveValue(TYPED), { timeout: 2000 }).then(() => true, () => false)

  // The form is open while the server (an LLM, on every read) writes the draft.
  it('what was typed first is kept', async () => {
    let answer: () => void = () => undefined
    service.getCandidate.mockReturnValue(new Promise((done) => { answer = () => done(draft()) }))
    open()
    type(/^Title/, TYPED)
    await act(async () => answer())
    expect(await replaced()).toBe(false)
    // The rest comes from the draft.
    expect(field('Component')).toHaveValue('checkout')
    expect(field('Description')).toHaveValue('What failed…')
  })

  it('every field that was filled in first is kept, the severity too', async () => {
    let answer: () => void = () => undefined
    service.getCandidate.mockReturnValue(new Promise((done) => { answer = () => done(draft()) }))
    open()
    fireEvent.click(within(screen.getByRole('group', { name: 'Severity' })).getByRole('button', { name: 'HIGH' }))
    type('Component', 'cart')
    type('Owner Team', 'web')
    type(/^Labels/, 'gift-card')
    type('Description', 'Steps')
    await act(async () => answer())
    await waitFor(() => expect(field(/^Title/)).toHaveValue('NPE in checkout'))
    fireEvent.click(promote())
    await screen.findByText('Defect promoted successfully')
    expect(service.promote.mock.calls[0][2]).toMatchObject({
      title: 'NPE in checkout', severity: 'HIGH', component: 'cart', owner_team: 'web', labels: ['gift-card'], description: 'Steps',
    })
  })

  // A form that is opened again shows the first draft at once and asks for another behind it, in other words.
  it('what was typed after reopening is kept', async () => {
    await openDrafted()
    service.getCandidate.mockResolvedValue(draft({ title: 'Null pointer in the checkout' }))
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    formClosed()
    fireEvent.click(screen.getByRole('button', { name: 'File defect' }))
    type(/^Title/, TYPED)
    expect(await replaced()).toBe(false)
  })
})

describe('DefectPromotionModal: what the draft says about the cluster', () => {
  it('warns of the open defect it may repeat', async () => {
    service.getCandidate.mockResolvedValue(draft({ duplicate_detected: true, duplicate_defect_id: 'abcdef12-3456-7890' }))
    await openDrafted()
    expect(screen.getByText(/A similar open defect may already exist/)).toHaveTextContent('(ID: abcdef12…). Review before submitting.')
  })

  it.each([
    { composite_score: 72.46, member_count: 1, says: 'Criticality score:72.5/100·1 test in cluster' },
    { composite_score: 30, member_count: 4, says: 'Criticality score:30.0/100·4 tests in cluster' },
  ])('says how critical it is, from 0 to 100, over how many tests: $says', async ({ says, ...over }) => {
    service.getCandidate.mockResolvedValue(draft(over))
    await openDrafted()
    expect(screen.getByText('Criticality score:').parentElement).toHaveTextContent(says)
  })

  it('claims no score for a cluster that has none', async () => {
    await openDrafted()
    expect(screen.queryByText('Criticality score:')).toBeNull()
    expect(screen.queryByText(/Possible duplicate/)).toBeNull()
  })

  it('Evidence Preview shows the sources and the first three traces and anomalies, and hides them again', async () => {
    const n = (what: string) => [1, 2, 3, 4].map((i) => `${what} ${i}`)
    service.getCandidate.mockResolvedValue(draft({ evidence_bundle: { data_sources: ['splunk', 'allure'], stack_traces: n('trace'), log_anomalies: n('anomaly') } }))
    await openDrafted()
    const toggle = screen.getByRole('button', { name: 'Evidence Preview' })
    expect(screen.queryByText('splunk')).toBeNull()
    fireEvent.click(toggle)
    for (const source of ['splunk', 'allure']) expect(screen.getByText(source)).toBeInTheDocument()
    expect(screen.getAllByText(/^trace/).map((el) => el.textContent)).toEqual(['trace 1', 'trace 2', 'trace 3'])
    expect(screen.getAllByText(/^anomaly/).map((el) => el.textContent)).toEqual(['anomaly 1', 'anomaly 2', 'anomaly 3'])
    fireEvent.click(toggle)
    expect(screen.queryByText('splunk')).toBeNull()
  })

  it('names no kind of evidence the cluster has none of', async () => {
    service.getCandidate.mockResolvedValue(draft({ evidence_bundle: { data_sources: ['splunk'], stack_traces: [], log_anomalies: [] } }))
    await openDrafted()
    fireEvent.click(screen.getByRole('button', { name: 'Evidence Preview' }))
    expect(screen.getByText('Data sources')).toBeInTheDocument()
    expect(screen.queryByText('Stack traces')).toBeNull()
    expect(screen.queryByText('Log anomalies')).toBeNull()
  })
})

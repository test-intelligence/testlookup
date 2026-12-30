/**
 * TM-4 A4 — the "Check of the audit records" card through the REAL service, hook and SWR: only `services/http` is
 * mocked. What it says in each state, that a check at work is read until it has an answer while the one before stays,
 * and that a refusal is the server's sentence in the card.
 */
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { SWRConfig } from 'swr'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import {
  AUDIT_INTEGRITY_API,
  INTEGRITY_NEVER,
  integrityBroken,
  integrityGood,
  integrityTable,
  integrityChecked,
  MISSING,
} from '@/test/auditIntegrityMocks'
import type { AuditIntegrity } from '@/types/auditIntegrity'

const http = vi.hoisted(() => ({ getData: vi.fn(), postData: vi.fn() }))
vi.mock('@/services/http', () => ({ getData: http.getData, postData: http.postData }))

import { AUDIT_INTEGRITY_POLL_MS } from '@/hooks/useAuditIntegrity'
import AuditIntegrityCard from './AuditIntegrityCard'
import { INTEGRITY_TEXT, integrityLine, problemPeriod, runningText } from './auditIntegrityModel'

const AT = '2026-09-18T10:12:00Z'
let now: AuditIntegrity = INTEGRITY_NEVER

const renderCard = () =>
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
      <AuditIntegrityCard />
    </SWRConfig>,
  )
const line = () => document.querySelector('[data-integrity-state]')
const table = (name: string) => document.querySelector(`[data-integrity-table="${name}"]`)

beforeEach(() => {
  now = INTEGRITY_NEVER
  http.getData.mockReset().mockImplementation((url: string) =>
    url === AUDIT_INTEGRITY_API ? Promise.resolve(now) : Promise.reject(new Error(`unexpected GET ${url}`)))
  http.postData.mockReset()
})

describe('what it says', () => {
  it('before the first check', async () => {
    renderCard()
    await waitFor(() => expect(line()).toHaveTextContent(INTEGRITY_TEXT.never))
    expect(document.querySelectorAll('[data-integrity-table]')).toHaveLength(0)
  })

  it('when every record matches, table by table', async () => {
    now = integrityGood(AT)
    renderCard()
    await waitFor(() => expect(line()).toHaveTextContent(/^All records match their checkpoints\. Checked Sep 18, \d\d:12\.$/))
    expect(table('test_case_audit_logs')).toHaveTextContent('Changes in test management: 18,240 records match, 3 newer ones not covered yet')
    expect(table('access_audit_logs')).toHaveTextContent(/: 88 records match$/)
    expect(table('test_signatures')).toHaveTextContent('No records yet')
  })

  it('that there is nothing to compare, and never that everything matches, without a checkpoint', async () => {
    const empty = { checkpoints: 0, entries_covered: 0, entries_not_yet_covered: 40 }
    now = { ...integrityChecked(AT, [integrityTable('settings_audit_log', empty), integrityTable('identity_events', empty)]), sealing: false }
    renderCard()
    await waitFor(() => expect(line()).toHaveTextContent(INTEGRITY_TEXT.none))
    expect(line()).toHaveAttribute('data-integrity-state', 'plain')
    expect(screen.getByText(INTEGRITY_TEXT.off)).toBeInTheDocument()
    expect(screen.queryByText(INTEGRITY_TEXT.explainer)).toBeNull()
    expect(table('identity_events')).toHaveTextContent('40 records, no checkpoint yet')
  })

  it('what the check compares, while checkpoints are made', async () => {
    now = integrityGood(AT)
    renderCard()
    expect(await screen.findByText(INTEGRITY_TEXT.explainer)).toBeInTheDocument()
    expect(screen.queryByText(INTEGRITY_TEXT.off)).toBeNull()
  })

  it('each period in which a record was changed, removed or added', async () => {
    now = integrityBroken(AT)
    renderCard()
    await waitFor(() => expect(line()).toHaveTextContent('1 problem found: some records no longer match their checkpoints.'))
    expect(line()).toHaveAttribute('data-integrity-state', 'warning')
    expect(table('test_case_audit_logs')).toHaveTextContent(/18,240 records checked, 1 problem/)
    expect(table('test_case_audit_logs')).toHaveTextContent(/Sep 17, \d\d:00 to Sep 17, \d\d:00: 2 of 418 entries are missing\./)
    expect(table('test_case_audit_logs')).not.toHaveTextContent('more')
    expect(table('settings_audit_log')).toHaveTextContent('1,204 records match')
  })

  it('how many problems are not listed', async () => {
    now = integrityChecked(AT, [integrityTable('identity_events', { problems: [{ ...MISSING, from: null }], problem_count: 240 })])
    renderCard()
    await waitFor(() => expect(line()).toHaveTextContent('240 problems found'))
    expect(table('identity_events')).toHaveTextContent('And 239 more.')
    expect(table('identity_events')).toHaveTextContent(/Until Sep 17, \d\d:00: /)
  })

  it('names a period without a date by its checkpoint, and never hides a problem behind a missing checkpoint', () => {
    expect(problemPeriod({ ...MISSING, from: null, to: null })).toBe('Checkpoint 7')
    const lost = integrityChecked(AT, [integrityTable('identity_events', { checkpoints: 0, problems: [MISSING] })])
    expect(integrityLine(lost)).toMatchObject({ tone: 'warning', text: expect.stringContaining('1 problem found') })
  })

  it('that a check is taking long, with the worker as the thing to look at', () => {
    const started = Date.parse(AT)
    expect(runningText(AT, started + 60_000)).toBe(INTEGRITY_TEXT.running)
    expect(runningText(AT, started + 121_000)).toBe(INTEGRITY_TEXT.slow)
    expect(runningText(null, started)).toBe(INTEGRITY_TEXT.running)
  })
})

describe('Check now', () => {
  it('starts a check, keeps the answer before while it runs, and shows the new one', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      now = integrityGood(AT)
      http.postData.mockResolvedValue({ ...now, running: true, started_at: new Date().toISOString() })
      renderCard()
      fireEvent.click(await screen.findByRole('button', { name: INTEGRITY_TEXT.check }))
      expect(http.postData).toHaveBeenCalledWith(`${AUDIT_INTEGRITY_API}/check`, {}, { suppressToast: true })
      await waitFor(() => expect(screen.getByText(INTEGRITY_TEXT.running)).toBeInTheDocument())
      expect(screen.getByRole('button', { name: INTEGRITY_TEXT.checking })).toBeDisabled()
      expect(line()).toHaveTextContent('All records match')

      now = integrityBroken('2026-09-18T11:00:00Z')
      await act(() => vi.advanceTimersByTimeAsync(AUDIT_INTEGRITY_POLL_MS + 100))
      await waitFor(() => expect(line()).toHaveTextContent('1 problem found'))
      expect(screen.getByRole('button', { name: INTEGRITY_TEXT.check })).toBeEnabled()
      const reads = http.getData.mock.calls.length
      await act(() => vi.advanceTimersByTimeAsync(AUDIT_INTEGRITY_POLL_MS * 3))
      expect(http.getData.mock.calls.length).toBe(reads)
    } finally {
      vi.useRealTimers()
    }
  })

  it('shows the refusal of the server', async () => {
    const detail = 'The task queue is unavailable, so the check was not started.'
    http.postData.mockRejectedValue(Object.assign(new Error('Request failed with status code 503'), {
      isAxiosError: true, response: { status: 503, data: { detail } },
    }))
    renderCard()
    fireEvent.click(await screen.findByRole('button', { name: INTEGRITY_TEXT.check }))
    const reads = http.getData.mock.calls.length
    expect(await screen.findByRole('alert')).toHaveTextContent(detail)
    // The server may know more than the refusal says, such as a check that somebody else started.
    await waitFor(() => expect(http.getData.mock.calls.length).toBe(reads + 1))
  })

  it('leaves out why an earlier check has no answer while another one runs', async () => {
    now = { ...integrityGood(AT), running: true, started_at: new Date().toISOString(), error: 'The check stopped with an error (OSError).' }
    renderCard()
    expect(await screen.findByText(INTEGRITY_TEXT.running)).toBeInTheDocument()
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('says why the newest check has no answer, beside the one before', async () => {
    now = { ...integrityGood(AT), error: 'The check stopped with an error (OSError). Start it again.' }
    renderCard()
    expect(await screen.findByRole('alert')).toHaveTextContent('The check stopped with an error (OSError).')
    expect(line()).toHaveTextContent('All records match')
  })
})

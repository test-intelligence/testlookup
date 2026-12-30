/**
 * TM-4 A1 / A2: the Audit tab — every filter narrows the server read, a range
 * the server would refuse is not sent, and the export (QA lead or higher, one
 * project) states what its file holds or the server's refusal; more entries
 * than a direct file holds are written in the background. A row opens the old
 * and new values, and its name opens the case, plan or run.
 */
import { fireEvent, render as renderBare, screen, waitFor, within } from '@testing-library/react'
import type { ReactElement } from 'react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { AuditLogEntry } from '@/types/test-management'

const useAuditLog = vi.fn()
const useProjectMembers = vi.fn()
const exportAuditLog = vi.fn()
const downloadBlob = vi.fn()
const jobs = { start: vi.fn(), get: vi.fn(), list: vi.fn(), download: vi.fn() }
const toastSuccess = vi.fn()
let role = 'QA_LEAD'

vi.mock('@/hooks/useTestManagement', () => ({ useAuditLog: (...args: unknown[]) => useAuditLog(...args) }))
vi.mock('@/hooks/useUserManagement', () => ({ useProjectMembers: (...args: unknown[]) => useProjectMembers(...args) }))
vi.mock('@/hooks/usePermissions', () => ({
  usePermissions: () => ({
    hasRole: (min: string) => {
      const order = ['VIEWER', 'TESTER', 'QA_ENGINEER', 'QA_LEAD', 'ADMIN']
      return order.indexOf(role) >= order.indexOf(min)
    },
  }),
}))
vi.mock('@/services/testManagementService', async (original) => ({
  ...(await original<typeof import('@/services/testManagementService')>()),
  testManagementService: { exportAuditLog: (...args: unknown[]) => exportAuditLog(...args) },
}))
vi.mock('@/services/caseExportJobService', () => ({
  caseExportJobService: {
    start: (...args: unknown[]) => jobs.start(...args),
    get: (...args: unknown[]) => jobs.get(...args),
    list: (...args: unknown[]) => jobs.list(...args),
    download: (...args: unknown[]) => jobs.download(...args),
  },
}))
// A queued export is read again after 5 ms here, not 2 s.
vi.mock('./caseExportJobModel', async (original) => ({
  ...(await original<typeof import('./caseExportJobModel')>()),
  CASE_EXPORT_POLL_MS: 5,
}))
vi.mock('react-hot-toast', () => ({
  default: Object.assign(vi.fn(), { success: (...args: unknown[]) => toastSuccess(...args), error: vi.fn() }),
}))
vi.mock('@/utils/download', () => ({ downloadBlob: (...args: unknown[]) => downloadBlob(...args) }))

import type { CaseExportJob } from '@/services/caseExportJobService'
import AuditTab from './AuditTab'
import { AUDIT_EXPORT_NEEDS_PROJECT, AUDIT_NO_VALUES, AUDIT_RANGE_TEXT } from './auditTabModel'
import { BACKGROUND_PREPARING } from './caseExportJobModel'

const ENTRY: AuditLogEntry = {
  id: 'a-1', entity_type: 'test_case', entity_id: 'c-1', project_id: 'project-1', action: 'updated',
  actor_id: 'user-2', actor_name: 'Riya Shah', details: 'Imported from cases.csv (row 4)', created_at: '2026-12-24T10:00:00Z',
}

function page(items: AuditLogEntry[] = [ENTRY]) {
  return { data: { items, total: items.length, page: 1, pages: 1, size: 25 }, isLoading: false }
}

const render = (ui: ReactElement) => renderBare(<MemoryRouter>{ui}</MemoryRouter>)
const lastParams = () => useAuditLog.mock.calls[useAuditLog.mock.calls.length - 1]?.[0] as Record<string, unknown>
const exportButton = (format: string) => document.querySelector(`[data-audit-export-format="${format}"]`) as HTMLButtonElement | null

beforeEach(() => {
  role = 'QA_LEAD'
  useAuditLog.mockReset().mockReturnValue(page())
  useProjectMembers.mockReset().mockReturnValue({
    data: [
      { user_id: 'user-2', full_name: 'Riya Shah', username: 'riya' },
      { user_id: 'user-1', full_name: '', username: 'arjun' },
    ],
  })
  exportAuditLog.mockReset()
  downloadBlob.mockReset()
  toastSuccess.mockReset()
  Object.values(jobs).forEach((fn) => fn.mockReset())
  jobs.list.mockResolvedValue([])
})

describe('AuditTab filters (TM-4 A1)', () => {
  it('identifies records and changed fields when the audit entry has no prose details', () => {
    useAuditLog.mockReturnValue(page([
      { ...ENTRY, details: undefined, new_values: { title: 'Updated case', estimated_duration_minutes: 2 } },
      { ...ENTRY, id: 'a-2', entity_type: 'test_plan_item', entity_id: 'item-2', details: undefined, new_values: { test_case_id: 'c-1' } },
      { ...ENTRY, id: 'a-3', entity_type: 'automation_case', entity_id: 'canonical-3', details: undefined },
    ]))
    render(<AuditTab projectId="project-1" />)
    expect(screen.getByText('c-1', { selector: 'code' })).toBeInTheDocument()
    expect(screen.getByText('item-2', { selector: 'code' })).toBeInTheDocument()
    expect(screen.getByText('canonical-3', { selector: 'code' })).toBeInTheDocument()
    expect(screen.getByText('Changed fields: title, estimated duration minutes')).toBeInTheDocument()
    expect(screen.getByText('Changed fields: test case id')).toBeInTheDocument()
    expect(screen.getByText('No change details recorded')).toBeInTheDocument()
  })

  it('reads the first page unfiltered and lists the entries', () => {
    render(<AuditTab projectId="project-1" />)
    expect(lastParams()).toEqual({ page: 1, size: 25 })
    expect(useProjectMembers).toHaveBeenCalledWith('project-1')
    expect(screen.getByText('Riya Shah', { selector: 'div' })).toBeInTheDocument()
    expect(screen.getByText('Imported from cases.csv (row 4)')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Clear filters' })).toBeNull()
  })

  it('sends the entity type, the actions, the actor and the day range', () => {
    render(<AuditTab projectId="project-1" />)
    fireEvent.change(screen.getByLabelText('Entity type'), { target: { value: 'test_case' } })
    fireEvent.click(screen.getByRole('button', { name: /^Action/ }))
    fireEvent.click(screen.getByRole('option', { name: /^Updated/ }))
    fireEvent.click(screen.getByRole('option', { name: /^Imported/ }))
    // Members sorted by the name shown; a member with no full name by username.
    const actor = screen.getByLabelText('Actor') as HTMLSelectElement
    expect(Array.from(actor.options).map((o) => o.textContent)).toEqual(['Anyone', 'arjun', 'Riya Shah'])
    fireEvent.change(actor, { target: { value: 'user-2' } })
    fireEvent.change(screen.getByLabelText('From'), { target: { value: '2026-12-01' } })
    fireEvent.change(screen.getByLabelText('To'), { target: { value: '2026-12-24' } })
    expect(lastParams()).toEqual({
      page: 1, size: 25, entity_type: 'test_case', action: ['updated', 'imported'], actor_id: 'user-2',
      from: new Date(2026, 11, 1).toISOString(), to: new Date(2026, 11, 25).toISOString(),
    })
    fireEvent.click(screen.getByRole('button', { name: 'Clear filters' }))
    expect(lastParams()).toEqual({ page: 1, size: 25 })
  })

  it('does not send a range the server would refuse, and says why', () => {
    render(<AuditTab projectId="project-1" />)
    fireEvent.change(screen.getByLabelText('From'), { target: { value: '2026-12-25' } })
    fireEvent.change(screen.getByLabelText('To'), { target: { value: '2026-12-24' } })
    expect(screen.getByRole('alert')).toHaveTextContent(AUDIT_RANGE_TEXT)
    expect(lastParams()).not.toHaveProperty('from')
    expect(lastParams()).not.toHaveProperty('to')
    expect(exportButton('csv')).toBeDisabled()
  })

  it('filters review comments, generated test requests and delivery approvals by their stored actions', () => {
    render(<AuditTab projectId="project-1" />)
    fireEvent.click(screen.getByRole('button', { name: /^Action/ }))
    const filter = screen.getByRole('combobox', { name: 'Filter Action' })
    for (const name of ['Commented', 'Generated test requested', 'Pytest delivery authorized']) {
      fireEvent.change(filter, { target: { value: name } })
      fireEvent.click(screen.getByRole('option', { name }))
    }
    expect(lastParams().action).toEqual(['commented', 'generated_test_requested', 'pytest_delivery_authorized'])
  })

  it('says the filters match nothing, not that the trail is empty', () => {
    useAuditLog.mockReturnValue(page([]))
    render(<AuditTab projectId="project-1" />)
    expect(screen.getByText('No audit log entries')).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Entity type'), { target: { value: 'test_plan' } })
    expect(screen.getByText('No entries match the filters')).toBeInTheDocument()
  })

  it('All Projects has no actor list and asks for no members', () => {
    render(<AuditTab projectId={null} />)
    expect(screen.queryByLabelText('Actor')).toBeNull()
    expect(useProjectMembers).toHaveBeenCalledWith(null)
  })
})

describe('AuditTab export (TM-4 A2)', () => {
  it.each(['VIEWER', 'TESTER', 'QA_ENGINEER'])('%s is not offered the export', (lower) => {
    role = lower
    render(<AuditTab projectId="project-1" />)
    expect(document.querySelector('[data-audit-export]')).toBeNull()
    expect(screen.queryByText(AUDIT_EXPORT_NEEDS_PROJECT)).toBeNull()
  })

  it('needs one project', () => {
    render(<AuditTab projectId={null} />)
    expect(exportButton('csv')).toBeDisabled()
    expect(exportButton('json')).toBeDisabled()
    expect(screen.getByText(AUDIT_EXPORT_NEEDS_PROJECT)).toBeInTheDocument()
  })

  it('exports what the filters select and states what the file holds', async () => {
    const blob = new Blob(['id,action\n'])
    exportAuditLog.mockResolvedValueOnce({
      blob, fileName: 'test-management-audit.csv',
      manifest: { rows: 1204, sha256: 'ab'.repeat(32), sealSeq: '17', sealHash: 'cd'.repeat(32) },
    })
    render(<AuditTab projectId="project-1" />)
    fireEvent.change(screen.getByLabelText('Entity type'), { target: { value: 'test_case' } })
    fireEvent.click(exportButton('csv') as HTMLButtonElement)
    expect(exportAuditLog).toHaveBeenCalledWith('project-1', 'csv', { entity_type: 'test_case' })
    const status = await screen.findByRole('status')
    expect(within(status).getByText('1,204 entries exported to test-management-audit.csv.')).toBeInTheDocument()
    expect(status.querySelector('[data-audit-sha256]')).toHaveTextContent('ab'.repeat(32))
    expect(status.querySelector('[data-audit-checkpoint]')).toHaveTextContent(`Newest signed checkpoint: 17 (${'cd'.repeat(32)})`)
    const [saved, name] = downloadBlob.mock.calls[0] as [Blob, string]
    expect(name).toBe('test-management-audit.csv')
    expect(saved.type).toBe('text/csv;charset=utf-8')
    // A changed filter is a different list: the earlier file's statement goes.
    fireEvent.change(screen.getByLabelText('Entity type'), { target: { value: '' } })
    expect(screen.queryByRole('status')).toBeNull()
  })

  it('shows the server refusal in place and saves nothing', async () => {
    const sentence = '61,210 entries match: an export holds at most 50,000. Narrow the dates and export each part.'
    exportAuditLog.mockRejectedValueOnce({ response: { status: 422, data: new Blob([JSON.stringify({ detail: sentence })]) } })
    render(<AuditTab projectId="project-1" />)
    fireEvent.click(exportButton('json') as HTMLButtonElement)
    expect(await screen.findByRole('alert')).toHaveTextContent(sentence)
    expect(downloadBlob).not.toHaveBeenCalled()
    await waitFor(() => expect(exportButton('json')).toBeEnabled())
  })

  it('goes on in the background only for a selection that is too large', async () => {
    const detail = { code: 'project_required', message: 'Choose one project.' }
    exportAuditLog.mockRejectedValueOnce({ response: { status: 422, data: new Blob([JSON.stringify({ detail })]) } })
    render(<AuditTab projectId="project-1" />)
    fireEvent.click(exportButton('csv') as HTMLButtonElement)
    expect(await screen.findByRole('alert')).toHaveTextContent('Choose one project.')
    expect(jobs.start).not.toHaveBeenCalled()
  })

  it('says only that the file was written when the manifest headers were not readable', async () => {
    exportAuditLog.mockResolvedValueOnce({
      blob: new Blob(['{}']), fileName: 'test-management-audit.json',
      manifest: { rows: null, sha256: null, sealSeq: null, sealHash: null },
    })
    render(<AuditTab projectId="project-1" />)
    fireEvent.click(exportButton('json') as HTMLButtonElement)
    const status = await screen.findByRole('status')
    expect(status).toHaveTextContent('The audit trail was exported to test-management-audit.json.')
    expect(status.querySelector('[data-audit-sha256]')).toBeNull()
    expect(status.querySelector('[data-audit-checkpoint]')).toBeNull()
  })
})

const JOB: CaseExportJob = {
  id: 'job-1', project_id: 'project-1', kind: 'audit', format: 'json', status: 'queued',
  row_count: null, bytes: null, file_name: null, manifest: null, error_code: null, error: null,
  requested_at: '2026-12-24T10:00:00Z', finished_at: null, expires_at: null,
}
const DONE: CaseExportJob = {
  ...JOB, status: 'succeeded', row_count: 61210, bytes: 9, file_name: 'test-management-audit-20261224.json',
  manifest: { sha256: 'ef'.repeat(32), seal: { seq: 21, hash: '12'.repeat(32) } },
}
const TOO_LARGE = {
  response: { status: 422, data: new Blob([JSON.stringify({ detail: { code: 'export_too_large', message: 'Too many.', rows: 61210, limit: 50000 } })]) },
}
const box = () => document.querySelector('[data-audit-background]') as HTMLElement | null

describe('AuditTab background export (TM-4 A2)', () => {
  it('writes more entries than a direct file holds in the background, and downloads them when they are ready', async () => {
    exportAuditLog.mockRejectedValueOnce(TOO_LARGE)
    jobs.start.mockResolvedValueOnce(JOB)
    jobs.get.mockResolvedValueOnce({ ...JOB, status: 'running' }).mockResolvedValueOnce(DONE)
    jobs.download.mockResolvedValue(undefined)
    render(<AuditTab projectId="project-1" />)
    fireEvent.change(screen.getByLabelText('Entity type'), { target: { value: 'test_case' } })
    fireEvent.change(screen.getByLabelText('From'), { target: { value: '2026-12-01' } })
    fireEvent.click(exportButton('json') as HTMLButtonElement)
    await waitFor(() => expect(box()).toHaveTextContent(BACKGROUND_PREPARING))
    expect(jobs.start).toHaveBeenCalledWith('project-1', 'audit', 'json', {
      entity_type: 'test_case', from: new Date(2026, 11, 1).toISOString(),
    })
    expect(screen.queryByRole('alert')).toBeNull()
    expect(exportButton('csv')).toBeDisabled()

    await waitFor(() => expect(jobs.download).toHaveBeenCalledWith('job-1'))
    expect(box()).toHaveTextContent('61,210 audit entries')
    expect(box()?.querySelector('[data-audit-sha256]')).toHaveTextContent('ef'.repeat(32))
    expect(box()?.querySelector('[data-audit-checkpoint]')).toHaveTextContent(`Newest signed checkpoint: 21 (${'12'.repeat(32)})`)
    await waitFor(() => expect(toastSuccess).toHaveBeenCalledWith('The export is ready: 61,210 audit entries. The download has started.'))
    expect(exportButton('csv')).toBeEnabled()
  })

  it('offers an export finished earlier again, and leaves the exports of the Cases page alone', async () => {
    jobs.list.mockResolvedValue([{ ...DONE, id: 'job-9', kind: 'cases' }, DONE])
    jobs.download.mockResolvedValue(undefined)
    render(<AuditTab projectId="project-1" />)
    fireEvent.click(await screen.findByRole('button', { name: 'Download' }))
    await waitFor(() => expect(jobs.download).toHaveBeenCalledWith('job-1'))
    expect(jobs.start).not.toHaveBeenCalled()
  })

  it('shows nothing of a running export of cases', async () => {
    jobs.list.mockResolvedValue([{ ...JOB, id: 'job-9', kind: 'cases', status: 'running' }])
    render(<AuditTab projectId="project-1" />)
    await waitFor(() => expect(jobs.list).toHaveBeenCalledWith('project-1'))
    await Promise.resolve()
    expect(box()).toBeNull()
    expect(exportButton('csv')).toBeEnabled()
  })

  it('does not ask for exports as someone who cannot export', () => {
    role = 'QA_ENGINEER'
    render(<AuditTab projectId="project-1" />)
    expect(jobs.list).not.toHaveBeenCalled()
  })
})

describe('AuditTab entry (TM-4 A1)', () => {
  const EDIT: AuditLogEntry = {
    ...ENTRY, subject_name: 'Pay by debit card', link_kind: 'case', link_id: 'c-1', actor_credential_kind: 'api_key',
    old_values: { title: 'Pay by card', priority: 'high' }, new_values: { title: 'Pay by debit card', priority: 'high', tags: ['smoke'] },
    reason: 'The card changed', details: 'Edited the case', transition_from: 'draft', transition_to: 'active',
  }

  it('opens the old and new values under the row, and closes them', () => {
    useAuditLog.mockReturnValue(page([EDIT]))
    render(<AuditTab projectId="project-1" />)
    const detail = () => document.querySelector('[data-audit-detail="a-1"]')
    expect(detail()).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Show old and new values' }))
    const changes = detail()?.querySelector('[data-audit-changes]')
    expect(changes).toHaveTextContent(/Title.*Pay by card.*Pay by debit card/)
    expect(changes).toHaveTextContent(/Tags.*smoke/)
    expect(changes).not.toHaveTextContent('Priority')
    expect(detail()).toHaveTextContent(/Status\s*Draft to Active/)
    expect(detail()).toHaveTextContent('The card changed')
    expect(detail()).toHaveTextContent('Edited the case')
    expect(detail()).toHaveTextContent('An API key')
    fireEvent.click(document.querySelector('[data-audit-entry="a-1"]') as HTMLElement)
    expect(detail()).toBeNull()
  })

  it('shows a value that only one side keeps as removed or as added', () => {
    useAuditLog.mockReturnValue(page([{ ...EDIT, old_values: { suite_name: 'Checkout' }, new_values: { tags: ['smoke'] } }]))
    render(<AuditTab projectId="project-1" />)
    fireEvent.click(screen.getByRole('button', { name: 'Show old and new values' }))
    expect(screen.getByText('Checkout')).toHaveClass('line-through')
    expect(screen.getByText('smoke')).not.toHaveClass('line-through')
  })

  it('names what the entry is about and opens it without opening the row', () => {
    useAuditLog.mockReturnValue(page([EDIT]))
    render(<AuditTab projectId="project-1" />)
    const link = screen.getByRole('link', { name: 'Pay by debit card' })
    expect(link).toHaveAttribute('href', '/test-management?tab=cases&case=c-1')
    fireEvent.click(link)
    expect(document.querySelector('[data-audit-detail]')).toBeNull()
  })

  it('has no link for something that is gone, and says when an entry keeps no values', () => {
    render(<AuditTab projectId="project-1" />)
    expect(document.querySelector('[data-audit-subject]')).toHaveTextContent(/^c-1$/)
    expect(screen.queryByRole('link')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Show old and new values' }))
    expect(screen.getByText(AUDIT_NO_VALUES)).toBeInTheDocument()
  })
})

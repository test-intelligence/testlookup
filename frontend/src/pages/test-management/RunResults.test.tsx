/**
 * TM-5 X4, X7 on the run's screen: files that go on with a result and after
 * it, what each person is offered, a picture that is read only when it is
 * opened, a defect raised or linked from a failed result, and refusals in the
 * server's own sentence.
 */
import { createEvent, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { MemoryRouter } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('react-hot-toast', () => ({ default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }))
vi.mock('@/services/testManagementService', () => ({
  testManagementService: {
    getPlanRunItem: vi.fn(), recordPlanRunResult: vi.fn(), attachPlanRunFile: vi.fn(), getPlanRunFile: vi.fn(), removePlanRunFile: vi.fn(),
    getPlanRunDefectDraft: vi.fn(), listLinkableDefects: vi.fn(), createPlanRunDefect: vi.fn(), linkPlanRunDefect: vi.fn(), unlinkPlanRunDefect: vi.fn(),
  },
}))
vi.mock('@/utils/download', () => ({ downloadBlob: vi.fn() }))

import { SwrMutateBridge } from '@/components/SwrMutateBridge'
import { useInlineSlot } from '@/components/ui/inPage/useInlineSlot'
import { testManagementService } from '@/services/testManagementService'
import { RUN_ID, refused, runDefect, runFile, runItemDetail, runResult } from '@/test/planRunMocks'
import type { TestPlanRunItemDetail } from '@/types/test-management'
import { downloadBlob } from '@/utils/download'
import RunExecution from './RunExecution'

const service = vi.mocked(testManagementService)
const onNext = vi.fn()
const onClose = vi.fn()
const DRAFT = {
  title: 'Pay by card: step 2 failed', description: 'Test case: Pay by card (version 3)', severity: 'P2' as const, component: 'Payments',
  jira_project_key: 'PAY', jira_refusal: null, always_reviewed: false,
}

function Pane({ canExecute }: { canExecute: boolean }) {
  const slot = useInlineSlot()
  return (
    <RunExecution
      runId={RUN_ID} itemId="item-1" canExecute={canExecute} slot={slot} title="Pay by card" onClose={onClose} onNext={onNext}
      expanded={false} onToggleExpand={() => {}}
    />
  )
}
async function show(over: Partial<TestPlanRunItemDetail> = {}, canExecute = true) {
  service.getPlanRunItem.mockResolvedValue(runItemDetail(1, 'Pay by card', over))
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <SwrMutateBridge />
      <MemoryRouter><Pane canExecute={canExecute} /></MemoryRouter>
    </SWRConfig>,
  )
  await screen.findByRole('heading', { name: 'Steps' })
}
const result = (n: number) => document.querySelector(`[data-run-result="${n}"]`) as HTMLElement
const form = () => document.querySelector('[data-run-result-form]') as HTMLElement
const choose = (where: HTMLElement, ...files: File[]) => fireEvent.change(within(where).getByLabelText('Files to attach', { selector: 'input' }), { target: { files } })
const png = (name = 'shot.png') => new File(['png'], name, { type: 'image/png' })
const dragged = (...files: File[]) => ({ dataTransfer: { types: ['Files'], files } })
const offers = (where: HTMLElement) => within(where).queryAllByRole('button').map((one) => one.textContent?.trim()).filter(Boolean)

beforeEach(() => {
  vi.resetAllMocks()
  service.attachPlanRunFile.mockImplementation(async (_run, _result, file) => runFile(9, file.name))
  service.getPlanRunDefectDraft.mockResolvedValue(DRAFT)
})

describe('files', () => {
  it('go on with the result that is recorded: chosen, dropped and pasted', async () => {
    await show()
    choose(form(), png(), new File(['x'], 'run.exe'))
    expect(form()).toHaveTextContent('"run.exe" cannot be attached.')
    fireEvent.drop(form(), dragged(new File(['log'], 'server.log')))
    fireEvent.paste(form(), { clipboardData: { types: ['Files'], files: [png('image.png')] } })
    const chosen = () => within(within(form()).getByRole('list', { name: 'Files to attach' })).getAllByRole('listitem').map((one) => one.querySelector('span')?.textContent)
    expect(chosen()).toEqual(['shot.png', 'server.log', 'screenshot-3.png'])
    fireEvent.click(within(form()).getByRole('button', { name: 'Leave out server.log' }))
    expect(chosen()).toEqual(['shot.png', 'screenshot-3.png'])

    service.recordPlanRunResult.mockResolvedValue(runItemDetail(1, 'Pay by card', { status: 'failed', results: [runResult(1, 'failed')], next_not_run_id: 'item-2' }))
    fireEvent.click(within(screen.getByRole('group', { name: 'Result' })).getByRole('button', { name: 'Failed' }))
    fireEvent.click(screen.getByRole('button', { name: 'Save and next' }))
    await waitFor(() => expect(onNext).toHaveBeenCalledWith('item-2'))
    expect(service.attachPlanRunFile.mock.calls.map(([run, id, file]) => [run, id, file.name])).toEqual([[RUN_ID, 'r1', 'shot.png'], [RUN_ID, 'r1', 'screenshot-3.png']])
  })

  it('a file that is refused keeps the pane at its result, with the reason', async () => {
    await show()
    choose(form(), png(), png('two.png'))
    const saved = { status: 'failed' as const, results: [runResult(1, 'failed', { files: [runFile(2, 'two.png')] })], next_not_run_id: 'item-2' }
    service.recordPlanRunResult.mockImplementation(async () => {
      service.getPlanRunItem.mockResolvedValue(runItemDetail(1, 'Pay by card', saved))
      return runItemDetail(1, 'Pay by card', saved)
    })
    service.attachPlanRunFile.mockRejectedValueOnce(refused(422, 'The malware scanner found Eicar in "shot.png", so it was not attached.'))
    fireEvent.click(within(screen.getByRole('group', { name: 'Result' })).getByRole('button', { name: 'Failed' }))
    fireEvent.click(screen.getByRole('button', { name: 'Save and next' }))
    await waitFor(() => expect(result(1)).toHaveTextContent('The malware scanner found Eicar in "shot.png", so it was not attached.'))
    expect(result(1)).toHaveTextContent('two.png')
    expect(onNext).not.toHaveBeenCalled()
    expect(within(form()).queryByRole('list', { name: 'Files to attach' })).toBeNull()
  })

  it('text copied from a document is pasted as text', async () => {
    await show()
    const paste = createEvent.paste(form(), { clipboardData: { types: ['text/plain', 'Files'], files: [png('image.png')] } })
    fireEvent(form(), paste)
    expect(paste.defaultPrevented).toBe(false)
    expect(within(form()).queryByRole('list', { name: 'Files to attach' })).toBeNull()
  })

  it('a chosen file is asked about before the pane closes', async () => {
    await show()
    choose(form(), png())
    fireEvent.click(screen.getByRole('button', { name: 'Close test case' }))
    expect(screen.getByTestId('run-result-discard')).toHaveTextContent('Discard the result you have not saved?')
    expect(onClose).not.toHaveBeenCalled()
  })

  it('go on an earlier result: dropped on it, up to the limit', async () => {
    await show({ results: [runResult(1, 'passed', { files: [runFile(1, 'a.png'), runFile(2, 'b.png')] })] })
    fireEvent.dragEnter(result(1), dragged())
    expect(result(1)).toHaveTextContent('Drop the files to attach them')
    fireEvent.drop(result(1), dragged(png('c.png'), png('d.png')))
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('c.png attached'))
    expect(service.attachPlanRunFile).toHaveBeenCalledTimes(1)
    expect(result(1)).toHaveTextContent('A result can have 3 files.')
  })

  it('a file dropped beside a result does not take the page away', async () => {
    await show()
    const drop = createEvent.drop(document.body, dragged(png()))
    fireEvent(document.body, drop)
    expect(drop.defaultPrevented).toBe(true)
    expect(service.attachPlanRunFile).not.toHaveBeenCalled()
  })

  it('a picture is read when it is opened, another file is downloaded', async () => {
    URL.createObjectURL = vi.fn(() => 'blob:shot')
    URL.revokeObjectURL = vi.fn()
    const log = new Blob(['log'])
    service.getPlanRunFile.mockImplementation(async (_run, id) => (id === 'file-1' ? new Blob(['png']) : log))
    await show({ results: [runResult(1, 'failed', { files: [runFile(1, 'shot.png'), runFile(2, 'server.log', { scan_status: 'not_scanned' })] })] })
    expect(service.getPlanRunFile).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'shot.png' }))
    expect(await screen.findByRole('img', { name: 'shot.png' })).toHaveAttribute('src', 'blob:shot')
    fireEvent.click(screen.getByRole('button', { name: 'shot.png' }))
    expect(screen.queryByRole('img', { name: 'shot.png' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'shot.png' }))
    expect(screen.getByRole('img', { name: 'shot.png' })).toBeInTheDocument()
    expect(service.getPlanRunFile, 'opened twice, read once').toHaveBeenCalledTimes(1)
    fireEvent.click(screen.getByRole('button', { name: 'server.log' }))
    await waitFor(() => expect(downloadBlob).toHaveBeenCalledWith(log, 'server.log'))
    expect(result(1).querySelector('[data-run-file="file-1"]')).not.toHaveTextContent('Not scanned')
    expect(result(1).querySelector('[data-run-file="file-2"]')).toHaveTextContent('120 KB· Not scanned')
  })

  it('a download that fails says why, in the sentence of the server', async () => {
    const sentence = 'The file could not be read from storage. Try again later.'
    service.getPlanRunFile.mockRejectedValue({ response: { status: 502, data: new Blob([JSON.stringify({ detail: sentence })]) } })
    await show({ results: [runResult(1, 'failed', { files: [runFile(2, 'server.log'), runFile(1, 'shot.png')] })] })
    fireEvent.click(screen.getByRole('button', { name: 'Download server.log' }))
    await waitFor(() => expect(vi.mocked(toast.error).mock.calls).toEqual([[sentence]]))
    fireEvent.click(screen.getByRole('button', { name: 'shot.png' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(sentence)
  })

  it('removing asks first, and is offered where the server allows it', async () => {
    await show({ results: [runResult(1, 'failed', { files: [runFile(1, 'mine.png'), runFile(2, 'theirs.png', { can_remove: false })] })] })
    expect(screen.queryByRole('button', { name: 'Remove theirs.png' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Remove mine.png' }))
    expect(service.removePlanRunFile).not.toHaveBeenCalled()
    fireEvent.click(within(screen.getByTestId('run-file-remove')).getByRole('button', { name: 'Remove' }))
    await waitFor(() => expect(service.removePlanRunFile).toHaveBeenCalledWith(RUN_ID, 'file-1'))
  })
})

describe('what a result offers', () => {
  const results = [
    runResult(2, 'failed', { files: [runFile(1, 'shot.png')], defects: [runDefect(1, 'Card is refused')] }), runResult(1, 'passed'),
  ]
  it.each([
    ['an open run', { }, true, ['Attach files', 'Create defect', 'Link a defect'], ['Attach files'], 1, 1],
    ['a closed run', { run_state: 'closed' as const }, true, ['Create defect', 'Link a defect'], [], 0, 1],
    ["somebody else's test case", { record_refusal: 'Assigned to Tom.' }, true, ['Create defect', 'Link a defect'], [], 0, 1],
    ['a reader', { }, false, [], [], 0, 0],
  ] as const)('%s', async (_name, over, canExecute, onFailed, onPassed, removals, unlinks) => {
    await show({ results, ...over }, canExecute)
    expect(offers(result(2)).filter((one) => one !== 'shot.png')).toEqual(onFailed)
    expect(offers(result(1))).toEqual(onPassed)
    expect(screen.queryAllByRole('button', { name: 'Remove shot.png' })).toHaveLength(removals)
    expect(screen.queryAllByRole('button', { name: 'Take Card is refused off the result' })).toHaveLength(unlinks)
    // Everyone reads: the file can be downloaded and the defect opened.
    expect(screen.getByRole('button', { name: 'Download shot.png' })).toBeEnabled()
    expect(screen.getByRole('link', { name: 'Card is refused' })).toHaveAttribute('href', '/defects?defect=defect-1')
  })
})

describe('defects', () => {
  const failed = { results: [runResult(1, 'failed')] }

  it('the form starts with what the result says, and posts what was changed', async () => {
    service.createPlanRunDefect.mockResolvedValue(runDefect(1, 'x', { waits_for_review: true }))
    await show(failed)
    fireEvent.click(screen.getByRole('button', { name: 'Create defect' }))
    const box = within(await screen.findByTestId('run-defect-form'))
    expect(box.getByLabelText('Title')).toHaveValue(DRAFT.title)
    expect(box.getByLabelText('Description')).toHaveValue(DRAFT.description)
    expect(box.getByLabelText('Component')).toHaveValue('Payments')
    fireEvent.change(box.getByLabelText('Severity'), { target: { value: 'P1' } })
    expect(box.getByText('P0 and P1 defects are approved by a QA lead in Inbox › Approvals first.')).toBeInTheDocument()
    fireEvent.click(box.getByLabelText('File it in Jira too (project PAY)'))
    fireEvent.click(box.getByRole('button', { name: 'Create defect' }))
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Defect created. It waits for a QA lead to approve it.'))
    expect(service.createPlanRunDefect).toHaveBeenCalledWith(RUN_ID, 'r1', {
      title: DRAFT.title, description: DRAFT.description, component: 'Payments', severity: 'P1', file_in_jira: true,
    })
    expect(screen.queryByTestId('run-defect-form')).toBeNull()
  })

  it('without a Jira project the form says so and offers no issue', async () => {
    const sentence = 'This project has no Jira project, so no Jira issue can be created.'
    service.getPlanRunDefectDraft.mockResolvedValue({ ...DRAFT, jira_project_key: null, jira_refusal: sentence, always_reviewed: true })
    await show(failed)
    fireEvent.click(screen.getByRole('button', { name: 'Create defect' }))
    const box = within(await screen.findByTestId('run-defect-form'))
    expect(box.queryByRole('checkbox')).toBeNull()
    expect(box.getByText(sentence)).toBeInTheDocument()
    expect(box.getByText('A QA lead approves it in Inbox › Approvals first.')).toBeInTheDocument()
  })

  it('a refusal keeps what was typed, and typed text is asked about before the pane closes', async () => {
    service.createPlanRunDefect.mockRejectedValue(refused(409, 'This result already has an open defect with this title.'))
    await show({ results: [runResult(2, 'failed'), runResult(1, 'failed')] })
    fireEvent.click(within(result(2)).getByRole('button', { name: 'Create defect' }))
    const box = within(await screen.findByTestId('run-defect-form'))
    expect(offers(result(1))).toEqual(['Attach files'])
    fireEvent.change(box.getByLabelText('Title'), { target: { value: 'Card is refused' } })
    fireEvent.click(box.getByRole('button', { name: 'Create defect' }))
    expect(await box.findByRole('alert')).toHaveTextContent('This result already has an open defect with this title.')
    expect(box.getByLabelText('Title')).toHaveValue('Card is refused')
    fireEvent.click(screen.getByRole('button', { name: 'Close test case' }))
    expect(screen.getByTestId('run-result-discard')).toHaveTextContent('Discard the defect you have not created?')
    fireEvent.click(within(screen.getByTestId('run-result-discard')).getByRole('button', { name: 'Keep editing' }))
    fireEvent.click(box.getByRole('button', { name: 'Cancel' }))
    fireEvent.click(screen.getByRole('button', { name: 'Close test case' }))
    expect(onClose).toHaveBeenCalled()
  })

  it('links an open defect, found by title or Jira key', async () => {
    service.listLinkableDefects.mockResolvedValue({ items: [{ ...runDefect(5, 'Card is refused'), same_case: true }, { ...runDefect(6, 'Slow page'), same_case: false }] })
    service.linkPlanRunDefect.mockResolvedValue(runDefect(6, 'Slow page'))
    await show(failed)
    fireEvent.click(screen.getByRole('button', { name: 'Link a defect' }))
    const box = within(screen.getByTestId('run-defect-link'))
    const list = await box.findByRole('list', { name: 'Open defects' })
    expect(within(list).getAllByRole('listitem').map((one) => one.textContent?.includes('Linked to another result of this test case'))).toEqual([true, false])
    fireEvent.change(box.getByRole('searchbox', { name: 'Search open defects' }), { target: { value: ' PAY-1 ' } })
    fireEvent.click(box.getByRole('button', { name: 'Search' }))
    await waitFor(() => expect(service.listLinkableDefects).toHaveBeenLastCalledWith(RUN_ID, 'r1', 'PAY-1'))
    fireEvent.click(within(document.querySelector('[data-run-linkable="defect-6"]') as HTMLElement).getByRole('button', { name: 'Link' }))
    await waitFor(() => expect(service.linkPlanRunDefect).toHaveBeenCalledWith(RUN_ID, 'r1', 'defect-6'))
    await waitFor(() => expect(screen.queryByTestId('run-defect-link')).toBeNull())
  })

  it('where a defect stands, and its Jira issue only as a web link', async () => {
    await show({
      results: [runResult(1, 'failed', {
        defects: [
          runDefect(1, 'Waits', { waits_for_review: true }), runDefect(2, 'Rejected', { status: 'INVALID' }),
          runDefect(3, 'Filed', { jira_key: 'PAY-3', jira_url: 'https://jira.example/browse/PAY-3' }),
          runDefect(4, 'Odd', { jira_key: 'PAY-4', jira_url: 'javascript:alert(1)' }),
        ],
      })],
    })
    const row = (n: number) => document.querySelector(`[data-run-defect="defect-${n}"]`) as HTMLElement
    expect(row(1)).toHaveTextContent('Waiting for approval')
    expect(row(2)).toHaveTextContent('Invalid')
    expect(within(row(3)).getByRole('link', { name: 'PAY-3' })).toHaveAttribute('href', 'https://jira.example/browse/PAY-3')
    expect(row(4)).toHaveTextContent('Open · PAY-4')
    expect(within(row(4)).queryByRole('link', { name: 'PAY-4' })).toBeNull()
  })

  it('taking a defect off asks first', async () => {
    service.unlinkPlanRunDefect.mockRejectedValue(refused(403, 'Only the person who linked this defect, a QA engineer or a QA lead can remove the link.'))
    await show({ results: [runResult(1, 'failed', { defects: [runDefect(1, 'Card is refused')] })] })
    fireEvent.click(screen.getByRole('button', { name: 'Take Card is refused off the result' }))
    const ask = screen.getByTestId('run-defect-unlink')
    expect(ask).toHaveTextContent('Take Card is refused off this result? The defect stays on the Defects page.')
    fireEvent.click(within(ask).getByRole('button', { name: 'Take off' }))
    await waitFor(() => expect(vi.mocked(toast.error).mock.calls).toEqual([['Only the person who linked this defect, a QA engineer or a QA lead can remove the link.']]))
    expect(service.unlinkPlanRunDefect).toHaveBeenCalledWith(RUN_ID, 'r1', 'defect-1')
  })
})

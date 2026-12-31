/**
 * Upload report: how files get in (drop, click, keyboard) and are refused,
 * where the report goes, and what a refusal or a lost connection does to the
 * next try and to the wait for the result. The size limit is 2 KB here.
 */
import { act, fireEvent, render, screen } from '@testing-library/react'
import { unzipSync, type AsyncZippable, type FlateCallback } from 'fflate'
import toast from 'react-hot-toast'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { reportUploadService } from '@/services/reportUploadService'
import { useProjectStore } from '@/store/projectStore'
import UploadReportModal from './UploadReportModal'

vi.mock('@/services/reportUploadService', async (original) => ({
  ...(await original<object>()), MAX_UPLOAD_BYTES: 2048, reportUploadService: { upload: vi.fn(), getStatus: vi.fn() },
}))
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))
/** The worker that zips is refused, as by a page whose policy allows none. */
const worker = vi.hoisted(() => ({ refused: false }))
vi.mock('fflate', async (original) => {
  const real = await original<typeof import('fflate')>()
  const zip = (files: AsyncZippable, done: FlateCallback) => { if (worker.refused) throw new Error('Refused to create a worker'); return real.zip(files, done) }
  return { ...real, zip }
})

const service = vi.mocked(reportUploadService)
const initialProject = useProjectStore.getState()
/** Bytes that do not get smaller in a zip (a fixed pseudo-random run). */
const noise = (size: number) => { let x = 7; return Uint8Array.from({ length: size }, () => (x = (x * 16_807) % 2_147_483_647) & 255) }
const file = (name: string, content: BlobPart = '<testsuite/>') => {
  const made = new File([content], name)
  // jsdom's File cannot read itself.
  made.arrayBuffer ??= async () => (typeof content === 'string' ? new TextEncoder().encode(content) : (content as Uint8Array)).slice().buffer as ArrayBuffer
  return made
}

beforeEach(() => {
  vi.resetAllMocks()
  vi.useFakeTimers()
  service.upload.mockResolvedValue({ run_id: 'run-1', task_id: 't1', total_results: 0 })
  service.getStatus.mockResolvedValue({ task_id: 't1', run_id: 'run-1', state: 'parsing' })
})
afterEach(() => {
  worker.refused = false
  vi.restoreAllMocks()
  vi.useRealTimers()
  useProjectStore.setState(initialProject)
})

const show = (projectId: string | null = 'p1') => render(<UploadReportModal projectId={projectId} onClose={vi.fn()} onSuccess={vi.fn()} />)
const zone = () => screen.getByRole('button', { name: /Drop report file|\.xml|files selected/ })
const drop = (...files: File[]) => fireEvent.drop(zone(), { dataTransfer: { files } })
const uploadButton = () => screen.getByRole('button', { name: /^Upload(ing…)?$/ })
/** Press Upload and let the request answer. */
const send = () => act(async () => { fireEvent.click(uploadButton()); await vi.advanceTimersByTimeAsync(50) })
const pass = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms) })
const lit = () => zone().className.includes('bg-[var(--color-accent)]/5')

describe('choosing files', () => {
  it('takes a dropped file; the zone is lit only while one is held over it; an empty drop changes nothing', () => {
    show()
    fireEvent.dragOver(zone())
    expect(lit()).toBe(true)
    fireEvent.dragLeave(zone())
    expect(lit()).toBe(false)
    fireEvent.dragOver(zone())
    drop(file('junit.xml'))
    expect(lit()).toBe(false)
    expect(screen.getByText('junit.xml')).toBeInTheDocument()
    expect(uploadButton()).toBeEnabled()
    drop()
    expect(screen.getByText('junit.xml')).toBeInTheDocument()
  })

  it('opens the file chooser on a click, Enter or Space, and on no other key', () => {
    const chooser = vi.spyOn(HTMLInputElement.prototype, 'click').mockImplementation(() => {})
    show()
    fireEvent.keyDown(zone(), { key: 'Tab' })
    expect(chooser).not.toHaveBeenCalled()
    fireEvent.click(zone())
    fireEvent.keyDown(zone(), { key: 'Enter' })
    fireEvent.keyDown(zone(), { key: ' ' })
    expect(chooser).toHaveBeenCalledTimes(3)
  })

  it('takes nothing while a report is on its way, and shows how far it is', async () => {
    const chooser = vi.spyOn(HTMLInputElement.prototype, 'click').mockImplementation(() => {})
    let report!: (percent: number) => void
    service.upload.mockImplementation(({ onProgress }) => { report = onProgress as never; return new Promise(() => {}) })
    show()
    drop(file('junit.xml'))
    await send()
    act(() => report(42))
    expect(screen.getByText('42%')).toBeInTheDocument()
    fireEvent.dragOver(zone())
    expect(lit()).toBe(false)
    drop(file('other.xml'))
    fireEvent.click(zone())
    fireEvent.keyDown(zone(), { key: 'Enter' })
    expect(chooser).not.toHaveBeenCalled()
    expect(screen.getByText('junit.xml')).toBeInTheDocument()
    expect(uploadButton()).toBeDisabled()
  })

  it('refuses a selection too big to bundle, and drops the one before it', () => {
    show()
    drop(file('junit.xml'))
    drop(...['a', 'b', 'c', 'd', 'e'].map((name) => file(`${name}.xml`, noise(2000))))
    expect(screen.getByText('Selection is too large to bundle in the browser (9.8 KB).')).toBeInTheDocument()
    expect(uploadButton()).toBeDisabled()
  })

  it('refuses a bundle still too big once zipped, and sends nothing', async () => {
    show()
    drop(file('a.xml', noise(1500)), file('b.xml', noise(1500)))
    expect(screen.getByText('2 files selected')).toBeInTheDocument()
    await send()
    expect(screen.getByText(/^The zipped bundle is 3\.\d KB — the limit is 2\.0 KB\.$/)).toBeInTheDocument()
    expect(service.upload).not.toHaveBeenCalled()
  })
})

describe('sending it', () => {
  it('several files go in one zip also where the browser refuses a worker to make it', async () => {
    worker.refused = true
    show()
    drop(file('a.xml', '<a/>'), file('b.xml', '<b/>'))
    await send()
    expect(service.upload).toHaveBeenCalledTimes(1)
    vi.useRealTimers()
    const zipped = await new Promise<ArrayBuffer>((resolve) => {
      const reader = new FileReader()
      reader.onload = () => resolve(reader.result as ArrayBuffer)
      reader.readAsArrayBuffer(service.upload.mock.calls[0][0].file)
    })
    const inside = Object.entries(unzipSync(new Uint8Array(zipped))).map(([name, bytes]) => [name, new TextDecoder().decode(bytes)])
    expect(inside).toEqual([['a.xml', '<a/>'], ['b.xml', '<b/>']])
  })

  it('from All projects goes to the project picked, with everything typed', async () => {
    useProjectStore.setState({ projects: [{ id: 'p1', name: 'Checkout' }, { id: 'p2', name: 'Search' }] as never })
    show(null)
    drop(file('junit.xml'))
    expect(uploadButton()).toBeDisabled()
    expect(screen.getByText('Choose which project this report belongs to.')).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText(/^Project/), { target: { value: 'p2' } })
    fireEvent.change(screen.getByLabelText('Format'), { target: { value: 'junit' } })
    fireEvent.click(screen.getByRole('button', { name: 'Optional metadata' }))
    for (const [label, value] of [['Build label', ' nightly-7 '], ['Release', 'v2'], ['Branch', 'main'], ['Commit', 'abc123']]) {
      fireEvent.change(screen.getByLabelText(label), { target: { value } })
    }
    await send()
    expect(service.upload).toHaveBeenCalledWith(expect.objectContaining({
      projectId: 'p2', format: 'junit', buildNumber: 'nightly-7', releaseName: 'v2', branch: 'main', commitHash: 'abc123', runAi: true,
    }))
    expect(screen.getByText('Processing report…')).toBeInTheDocument()
  })

  it.each([
    [400, 'is over: the next try is a new upload', false],
    [429, 'may be tried again as the same upload', true],
    [500, 'may be tried again as the same upload', true],
  ])('one answered %i %s', async (status, _meaning, same) => {
    service.upload.mockRejectedValue({ response: { status, data: { detail: 'Not taken.' } } })
    show()
    drop(file('junit.xml'))
    await send()
    expect(screen.getByText('Not taken.')).toBeInTheDocument()
    await send()
    const [first, second] = service.upload.mock.calls.map(([request]) => request.idempotencyKey)
    expect(second === first).toBe(same)
  })

  it('a refusal in parts is put into words', async () => {
    service.upload.mockRejectedValue({ response: { status: 422, data: { detail: [{ loc: ['body', 'build_number'], msg: 'Field required' }] } } })
    show()
    drop(file('junit.xml'))
    await send()
    expect(screen.getByText(/Field required/)).toBeInTheDocument()
  })
})

describe('waiting for the result', () => {
  const upload = async () => {
    const page = show()
    drop(file('junit.xml'))
    await send()
    return page
  }

  it('losing access ends it and says so', async () => {
    service.getStatus.mockRejectedValue({ response: { status: 403 } })
    await upload()
    await pass(1500)
    expect(screen.getByText('You no longer have access to this upload.')).toBeInTheDocument()
    await pass(10_000)
    expect(service.getStatus).toHaveBeenCalledTimes(1)
    expect(toast.success).not.toHaveBeenCalled()
  })

  it('a status not written yet or a server hiccup is asked again, and the counts are shown', async () => {
    service.getStatus.mockRejectedValueOnce({ response: { status: 404 } }).mockRejectedValueOnce(new Error('Network Error'))
      .mockResolvedValue({ task_id: 't1', run_id: 'run-1', state: 'succeeded', result: { total: 1, passed: 0, failed: 0, broken: 1, skipped: 2 } })
    await upload()
    await pass(3000)
    expect(screen.getByText('Processing report…')).toBeInTheDocument()
    await pass(1500)
    expect(screen.getByText('Processed 1 test')).toBeInTheDocument()
    expect(screen.getByText('0 passed · 0 failed · 1 broken · 2 skipped')).toBeInTheDocument()
    expect(toast.success).toHaveBeenCalledWith('Report processed')
  })

  it.each([
    [{ unreadable: 1, unreadable_files: ['shard-2.xml'], rejected: 0 }, '1 file could not be read: shard-2.xml. The run is marked incomplete.'],
    [{ unreadable: 5, unreadable_files: ['a.xml', 'b.xml', 'c.xml', 'd.xml'] }, '5 files could not be read: a.xml, b.xml, c.xml and 2 more. The run is marked incomplete.'],
    [{ rejected: 2 }, '2 tests could not be stored. The run is marked incomplete.'],
    [{ unreadable: 1, unreadable_files: ['a.xml'], rejected: 1 }, '1 file could not be read: a.xml. 1 test could not be stored. The run is marked incomplete.'],
    [{ rejected: 0 }, null],
  ])('says what of the report did not arrive: %j', async (lost, sentence) => {
    service.getStatus.mockResolvedValue({ task_id: 't1', run_id: 'run-1', state: 'succeeded', result: { total: 4, passed: 4, failed: 0, ...lost } })
    await upload()
    await pass(1500)
    expect(screen.getByText('Processed 4 tests')).toBeInTheDocument()
    expect(screen.queryByText(/could not be|incomplete/)?.textContent ?? null).toBe(sentence)
    expect(document.querySelectorAll('.lucide-triangle-alert'), 'a warning, not a tick').toHaveLength(sentence ? 1 : 0)
  })

  it.each([
    [1, '1 test name held what looks like a credential and is stored with [REDACTED] in its place.'],
    [5, '5 test names held what looks like a credential and are stored with [REDACTED] in its place.'],
    [undefined, null],
  ])('says how many names were not stored as sent: %s (issue 1011)', async (names_changed, sentence) => {
    service.getStatus.mockResolvedValue({ task_id: 't1', run_id: 'run-1', state: 'succeeded', result: { total: 8, passed: 8, failed: 0, names_changed } })
    await upload()
    await pass(1500)
    expect(screen.getByText('Processed 8 tests')).toBeInTheDocument()
    expect(screen.queryByText(/REDACTED/)?.textContent ?? null).toBe(sentence)
    expect(document.querySelectorAll('.lucide-triangle-alert'), 'nothing was lost: a tick, not a warning').toHaveLength(0)
  })

  it('leaving stops the asking', async () => {
    const page = await upload()
    await pass(1500)
    page.unmount()
    await pass(10_000)
    expect(service.getStatus).toHaveBeenCalledTimes(1)
  })
})

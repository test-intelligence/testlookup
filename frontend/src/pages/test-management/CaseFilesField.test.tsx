/** TM-6 L4: files in the form of a test case, and to read. The real service and SWR hook run; only `services/http` is mocked. */
import { useState } from 'react'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { SWRConfig } from 'swr'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { downloadBlob } from '@/utils/download'
import type { TestCaseFile } from '@/types/test-library'
import CaseFiles from './CaseFiles'
import CaseFilesField from './CaseFilesField'
import { CaseContentContext } from './caseContent'

const { http } = vi.hoisted(() => ({ http: { getData: vi.fn(), postData: vi.fn() } }))
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))
vi.mock('@/utils/download', () => ({ downloadBlob: vi.fn() }))
vi.mock('@/services/http', () => ({
  getData: (...a: unknown[]) => http.getData(...a), postData: (...a: unknown[]) => http.postData(...a), patchData: vi.fn(), deleteData: vi.fn(), putData: vi.fn(),
}))

const PATH = '/api/v1/test-management/case-files'
const RULES = { extensions: ['png', 'csv'], max_bytes: 100, per_case: 3 }
const caseFile = (n: number, file_name: string, over: Partial<TestCaseFile> = {}): TestCaseFile => ({
  id: `file-${n}`, file_name, media_type: 'text/csv', size_bytes: 2048, scan_status: 'clean', uploaded_by_name: 'Priya Shah', uploaded_at: '2026-12-01T10:00:00Z', ...over,
})
const file = (name: string, content = 'x') => new File([content], name)
const refused = (detail: string) => ({ isAxiosError: true, response: { status: 422, data: { detail } } })
const onSending = vi.fn()

function Form({ start, projectId = 'project-1' }: { start: TestCaseFile[]; projectId?: string | null }) {
  const [files, setFiles] = useState(start)
  return <CaseFilesField projectId={projectId} files={files} onChange={setFiles} onSending={onSending} labelClassName="" />
}
async function show(start: TestCaseFile[] = [], on = true, projectId: string | null = 'project-1') {
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
      <CaseContentContext.Provider value={{ sharedSteps: false, files: on }}><Form start={start} projectId={projectId} /></CaseContentContext.Provider>
    </SWRConfig>,
  )
  await act(async () => {})
}
const field = () => document.querySelector('[data-case-files-field]') as HTMLElement
const names = () => Array.from(field().querySelectorAll('[data-file]')).map((row) => row.querySelector('button')?.textContent)
const choose = (...files: File[]) => fireEvent.change(screen.getByLabelText('Files to attach', { selector: 'input' }), { target: { files } })
const problems = () => screen.queryAllByRole('alert').map((one) => one.textContent)

beforeEach(() => {
  vi.resetAllMocks()
  http.getData.mockImplementation((url: string) => (url === `${PATH}/rules` ? Promise.resolve(RULES) : Promise.resolve(new Blob(['x']))))
  http.postData.mockImplementation((_url: string, form: FormData) => Promise.resolve(caseFile(http.postData.mock.calls.length, (form.get('file') as File).name)))
})

describe('the files of a test case in its form', () => {
  it('are sent when they are chosen, and the form waits for them', async () => {
    await show()
    expect(http.getData.mock.calls).toEqual([[`${PATH}/rules`, { params: { project_id: 'project-1' } }]])
    choose(file('basket.png'), file('cards.csv'))
    expect(onSending.mock.calls).toEqual([[true]])
    expect(screen.getByRole('button', { name: 'Attaching 1 of 2…' })).toBeDisabled()
    await waitFor(() => expect(names()).toEqual(['basket.png', 'cards.csv']))
    expect(onSending.mock.calls).toEqual([[true], [false]])
    const [url, form, options] = http.postData.mock.calls[0]
    expect([url, form.get('project_id'), form.get('file').name]).toEqual([PATH, 'project-1', 'basket.png'])
    expect(options).toMatchObject({ suppressToast: true, headers: { 'Content-Type': undefined } })
  })

  it('can be dropped, up to the limit; what is not sent says why', async () => {
    await show([caseFile(8, 'one.png')])
    const drop = (...files: File[]) => ({ dataTransfer: { types: ['Files'], files } })
    fireEvent.dragEnter(field(), drop())
    fireEvent.dragEnter(field(), drop())          // a child of it
    fireEvent.dragLeave(field(), drop())
    expect(field()).toHaveTextContent('Drop the files to attach them')
    fireEvent.dragLeave(field(), drop())
    expect(field()).not.toHaveTextContent('Drop the files to attach them')
    fireEvent.drop(field(), drop(file('run.exe'), file('big.csv', 'x'.repeat(101)), file('a.png'), file('b.png'), file('c.png')))
    await waitFor(() => expect(names()).toEqual(['one.png', 'a.png', 'b.png']))
    expect(problems()).toEqual([expect.stringContaining('"run.exe"'), expect.stringContaining('"big.csv"'), 'A test case can have 3 files.'])
    expect(screen.queryByRole('button', { name: 'Attach files' })).toBeNull()       // full
  })

  it('a refused one keeps the others, with the sentence of the server', async () => {
    await show()
    http.postData.mockRejectedValueOnce(refused('The malware scanner found Eicar in "a.png", so it was not attached.'))
    choose(file('a.png'), file('b.png'))
    await waitFor(() => expect(names()).toEqual(['b.png']))
    expect(problems()).toEqual(['The malware scanner found Eicar in "a.png", so it was not attached.'])
    expect(onSending).toHaveBeenLastCalledWith(false)
  })

  it('are taken out at once, without a request', async () => {
    await show([caseFile(1, 'one.png'), caseFile(2, 'two.csv')])
    fireEvent.click(screen.getByRole('button', { name: 'Remove one.png' }))
    await waitFor(() => expect(names()).toEqual(['two.csv']))
    expect(http.postData).not.toHaveBeenCalled()
  })

  it('stay while another one is sent', async () => {
    await show([caseFile(8, 'one.png')])
    choose(file('two.png'))
    expect(screen.getByRole('button', { name: 'Remove one.png' })).toBeDisabled()
    await waitFor(() => expect(screen.getByRole('button', { name: 'Remove one.png' })).toBeEnabled())
  })

  it('while files are off: the ones there can go, no other can come', async () => {
    await show([caseFile(1, 'one.png')], false)
    expect(http.getData).not.toHaveBeenCalled()
    expect(screen.queryByRole('button', { name: 'Attach files' })).toBeNull()
    expect(screen.getByRole('button', { name: 'Remove one.png' })).toBeEnabled()
  })

  it('are not there at all while files are off and the test case has none', async () => {
    await show([], false)
    expect(field()).toBeNull()
  })

  it('need a project', async () => {
    await show([], true, null)
    expect(screen.queryByRole('button', { name: 'Attach files' })).toBeNull()
    expect(http.getData).not.toHaveBeenCalled()
  })
})

describe('the files of a test case, to read', () => {
  it('are listed with their size, and read when one is asked for', async () => {
    render(<CaseFiles files={[caseFile(1, 'cards.csv', { scan_status: 'not_scanned' })]} labelClassName="" />)
    const list = within(screen.getByRole('list', { name: 'Files' }))
    expect(list.getByRole('listitem')).toHaveTextContent('cards.csv2 KB· Not scanned')
    expect(list.queryByRole('button', { name: /^Remove/ })).toBeNull()
    expect(http.getData).not.toHaveBeenCalled()
    fireEvent.click(list.getByRole('button', { name: 'Download cards.csv' }))
    await waitFor(() => expect(downloadBlob).toHaveBeenCalledWith(expect.any(Blob), 'cards.csv'))
    expect(http.getData.mock.calls).toEqual([[`${PATH}/file-1`, { responseType: 'blob', timeout: 600_000, suppressToast: true }]])
  })

  it('have their picture shown under the name, and let go of with the row', async () => {
    URL.createObjectURL = vi.fn(() => 'blob:basket')
    URL.revokeObjectURL = vi.fn()
    const { unmount } = render(<CaseFiles files={[caseFile(1, 'basket.png', { media_type: 'image/png' })]} labelClassName="" />)
    fireEvent.click(screen.getByRole('button', { name: 'basket.png' }))
    expect(await screen.findByRole('img', { name: 'basket.png' })).toHaveAttribute('src', 'blob:basket')
    expect(URL.revokeObjectURL).not.toHaveBeenCalled()
    unmount()
    expect(vi.mocked(URL.revokeObjectURL).mock.calls).toEqual([['blob:basket']])
  })

  it('say why one could not be read', async () => {
    http.getData.mockRejectedValue({ response: { status: 502, data: new Blob([JSON.stringify({ detail: 'The file could not be read from storage. Try again later.' })]) } })
    render(<CaseFiles files={[caseFile(1, 'cards.csv')]} labelClassName="" />)
    fireEvent.click(screen.getByRole('button', { name: 'cards.csv' }))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('The file could not be read from storage. Try again later.'))
  })

  it('are not a heading without files', () => {
    const { container } = render(<><CaseFiles files={[]} labelClassName="" /><CaseFiles files={null} labelClassName="" /></>)
    expect(container).toBeEmptyDOMElement()
  })
})

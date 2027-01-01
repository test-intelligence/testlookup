/**
 * Knowledge generation: what Preview Evidence, Generate and Sync send, and
 * what the reader is told when they fail, find nothing, or answer too late.
 * Real store, hooks, source picker and review panel; only `ragService` is
 * stubbed (`KnowledgeGenerationTab.test.tsx` covers the project reset and the
 * locked inputs).
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { MemoryRouter } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { ragService } from '@/services/ragGenerationService'
import { useProjectStore } from '@/store/projectStore'
import type { KnowledgeSource, RagGenerateResponse, RagRetrieveResponse, RagStatus, RetrievedChunk } from '@/types/rag-generation'
import KnowledgeGenerationTab from './KnowledgeGenerationTab'

vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))
vi.mock('@/services/ragGenerationService', () => ({
  ragService: { getStatus: vi.fn(), listSources: vi.fn(), syncSource: vi.fn(), retrieve: vi.fn(), generate: vi.fn() },
}))
const service = vi.mocked(ragService)

const source = (id: string, title: string) =>
  ({ id, title, source_type: 'uploaded_document', sync_status: 'synced', is_archived: false }) as KnowledgeSource
const chunk = (overrides: Partial<RetrievedChunk> = {}): RetrievedChunk => ({
  vector_id: 'v-1', source_id: 's-1', source_title: 'Refund policy', section_heading: 'Partial refunds',
  chunk_text: 'A partial refund returns the tax.', relevance_score: 0.874, requirement_id: null, ...overrides,
})
const GENERATED: RagGenerateResponse = {
  batch_id: 'b-1', generation_mode: 'grounded', citations: [], coverage_summary: null, gaps_noted: [], created_ids: ['tc-1'],
  test_cases: [{ title: 'Partial refund returns the tax', description: null, steps: [], test_type: 'functional', priority: 'high', severity: 'major' }],
}
const refused = (detail: unknown) => ({ response: { status: 422, data: { detail } } })

function deferred<T>() {
  let resolve: (value: T) => void = () => undefined
  let reject: (error: unknown) => void = () => undefined
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no })
  return { promise, resolve, reject }
}

const chooseProject = (id: string) => act(() => useProjectStore.setState({ activeProjectId: id }))

async function open() {
  const view = render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
      <MemoryRouter><KnowledgeGenerationTab /></MemoryRouter>
    </SWRConfig>,
  )
  await screen.findByRole('button', { name: /Refund policy/ })
  return view
}
const prompt = () => screen.getByPlaceholderText(/Describe what test cases/)
const type = (text: string) => fireEvent.change(prompt(), { target: { value: text } })
const press = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }))
const PREVIEW = 'Preview Evidence'
const GENERATE = 'Generate Test Cases'

beforeEach(() => {
  vi.resetAllMocks()
  chooseProject('project-1')
  service.getStatus.mockResolvedValue({ enabled: true } as RagStatus)
  service.listSources.mockResolvedValue({ items: [source('s-1', 'Refund policy'), source('s-2', 'Tax rules')], total: 2, page: 1, page_size: 50 })
})
afterEach(() => chooseProject('all'))

describe('Knowledge generation: Preview Evidence', () => {
  it('searches the chosen sources of this project and lists what it found, best match in percent', async () => {
    service.retrieve.mockResolvedValue({ total: 2, chunks: [chunk(), chunk({ vector_id: 'v-2', source_title: 'Tax rules', section_heading: null, chunk_text: 'VAT is 20 %.', relevance_score: 1 })] })
    await open()
    type('Partial refunds')
    press(/Refund policy/)
    press(/Tax rules/)
    press(/Refund policy/)
    expect(screen.getByText('1 source selected')).toBeInTheDocument()
    press(PREVIEW)
    const found = (await screen.findByRole('heading', { name: 'Retrieved Evidence (2)' })).closest('section') as HTMLElement
    expect(service.retrieve.mock.calls).toEqual([[{ project_id: 'project-1', query_text: 'Partial refunds', source_ids: ['s-2'], top_k: 10 }]])
    expect(toast.success).toHaveBeenCalledWith('Retrieved 2 chunks')
    expect(within(found).getByText('Partial refunds')).toBeInTheDocument()
    expect(within(found).getByText('A partial refund returns the tax.')).toBeInTheDocument()
    expect(within(found).getByText('87%')).toBeInTheDocument()
    expect(within(found).getByText('100%')).toBeInTheDocument()
  })

  it('with a query and no source it searches them all; with a source and no query it asks a general question', async () => {
    service.retrieve.mockResolvedValue({ total: 0, chunks: [] })
    await open()
    type('Refunds')
    press(PREVIEW)
    await screen.findByRole('status')
    expect(service.retrieve).toHaveBeenLastCalledWith({ project_id: 'project-1', query_text: 'Refunds', source_ids: undefined, top_k: 10 })
    type('')
    press(/Refund policy/)
    press(PREVIEW)
    await waitFor(() => expect(service.retrieve).toHaveBeenCalledTimes(2))
    expect(service.retrieve).toHaveBeenLastCalledWith({ project_id: 'project-1', query_text: 'test case requirements', source_ids: ['s-1'], top_k: 10 })
    await screen.findByRole('status')
  })

  it('sends nothing without a query or a source, and says what is missing', async () => {
    await open()
    type('   ')
    press(PREVIEW)
    expect(toast.error).toHaveBeenCalledWith('Enter a query or select sources')
    expect(service.retrieve).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: GENERATE })).toBeDisabled()
  })

  it('nothing found is said on the page, without a success toast', async () => {
    service.retrieve.mockResolvedValue({ total: 0, chunks: [] })
    await open()
    type('Refunds')
    press(PREVIEW)
    expect(await screen.findByRole('status')).toHaveTextContent('No usable evidence was retrieved. Check whether your sources are synced and select them again.')
    expect(toast.success).not.toHaveBeenCalled()
    expect(screen.queryByRole('heading', { name: /Retrieved Evidence/ })).toBeNull()
  })

  it.each([
    ['the reason of the server', refused('Sync Refund policy first'), 'Sync Refund policy first'],
    ['a plain sentence when there is no answer', new Error('timeout'), 'Evidence preview is unavailable. Try again.'],
  ])('a failed search shows %s, and Preview works again', async (_what, error, sentence) => {
    service.retrieve.mockRejectedValueOnce(error).mockResolvedValueOnce({ total: 1, chunks: [chunk()] })
    await open()
    type('Refunds')
    press(PREVIEW)
    expect(await screen.findByRole('alert')).toHaveTextContent(sentence)
    expect(screen.queryByRole('status')).toBeNull()
    await waitFor(() => expect(screen.getByRole('button', { name: PREVIEW })).toBeEnabled())
    press(PREVIEW)
    expect(await screen.findByRole('heading', { name: 'Retrieved Evidence (1)' })).toBeInTheDocument()
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('after a generation the evidence of the next prompt is shown', async () => {
    service.generate.mockResolvedValue(GENERATED)
    service.retrieve.mockResolvedValue({ total: 1, chunks: [chunk()] })
    await open()
    type('Refunds')
    press(GENERATE)
    await screen.findByRole('heading', { name: 'Partial refund returns the tax' })
    type('Tax')
    press(PREVIEW)
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Retrieved 1 chunks'))
    expect(screen.queryByText('A partial refund returns the tax.')).not.toBeNull()
    expect(screen.getByRole('heading', { name: 'Partial refund returns the tax' })).toBeInTheDocument()
  })
})

describe('Knowledge generation: Generate', () => {
  it('saves drafts from the prompt and the chosen sources, once, and shows them for review', async () => {
    const answer = deferred<RagGenerateResponse>()
    service.generate.mockReturnValueOnce(answer.promise)
    await open()
    type('Refunds')
    press(/Refund policy/)
    press(GENERATE)
    expect(screen.getByRole('button', { name: GENERATE })).toBeDisabled()
    expect(screen.getByRole('button', { name: PREVIEW })).toBeDisabled()
    await act(async () => answer.resolve(GENERATED))
    expect(service.generate.mock.calls).toEqual([[{ project_id: 'project-1', prompt_text: 'Refunds', source_ids: ['s-1'], persist: true }]])
    expect(toast.success).toHaveBeenCalledWith('Generated 1 test cases')
    expect(screen.getByRole('heading', { name: 'Generated Test Cases — Review' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Partial refund returns the tax' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: GENERATE })).toBeEnabled()
  })

  it('a failed generation takes the old result away and says why', async () => {
    service.generate.mockResolvedValueOnce(GENERATED).mockRejectedValueOnce(new Error('timeout')).mockRejectedValueOnce(refused('Daily limit reached'))
    await open()
    type('Refunds')
    press(GENERATE)
    await screen.findByRole('heading', { name: 'Partial refund returns the tax' })
    press(GENERATE)
    expect(await screen.findByRole('alert')).toHaveTextContent('Generation is unavailable. Try again when the language model is reachable.')
    expect(screen.queryByRole('heading', { name: 'Partial refund returns the tax' })).toBeNull()
    press(GENERATE)
    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('Daily limit reached'))
    expect(toast.success).toHaveBeenCalledTimes(1)
  })
})

describe('Knowledge generation: the source list', () => {
  it('a list that could not be read is not called empty, and Retry reads it', async () => {
    service.listSources.mockRejectedValueOnce({ response: { status: 503, data: { detail: 'The source index is starting.' } } })
    render(
      <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
        <MemoryRouter><KnowledgeGenerationTab /></MemoryRouter>
      </SWRConfig>,
    )
    expect(await screen.findByText('The source index is starting.')).toBeInTheDocument()
    expect(screen.queryByText(/No knowledge sources registered/)).toBeNull()
    press('Retry')
    expect(await screen.findByRole('button', { name: /Refund policy/ })).toBeInTheDocument()
    expect(screen.queryByText('The source index is starting.')).toBeNull()
  })

  it('a project without sources says so', async () => {
    service.listSources.mockResolvedValue({ items: [], total: 0, page: 1, page_size: 50 })
    render(<SWRConfig value={{ provider: () => new Map() }}><MemoryRouter><KnowledgeGenerationTab /></MemoryRouter></SWRConfig>)
    expect(await screen.findByText(/No knowledge sources registered for this project/)).toBeInTheDocument()
  })
})

describe('Knowledge generation: Sync', () => {
  it.each([
    ['triggered', () => service.syncSource.mockResolvedValue({ source_id: 's-2', task_id: 't', sync_status: 'pending' }), 'success', 'Sync triggered'],
    ['refused', () => service.syncSource.mockRejectedValue(new Error('403')), 'error', 'Sync failed'],
  ] as const)('a %s sync is told as such', async (_what, arrange, kind, words) => {
    arrange()
    await open()
    fireEvent.click(screen.getAllByTitle('Sync source')[1])
    await waitFor(() => expect(toast[kind]).toHaveBeenCalledWith(words))
    expect(service.syncSource.mock.calls).toEqual([['s-2']])
    expect(toast[kind === 'success' ? 'error' : 'success']).not.toHaveBeenCalled()
  })
})

describe('Knowledge generation: which project', () => {
  it('without one project it asks to choose one, and reads no sources', async () => {
    chooseProject('all')
    render(<SWRConfig value={{ provider: () => new Map() }}><MemoryRouter><KnowledgeGenerationTab /></MemoryRouter></SWRConfig>)
    expect(await screen.findByText('Select a project')).toBeInTheDocument()
    expect(service.listSources).not.toHaveBeenCalled()
    expect(screen.queryByRole('button', { name: GENERATE })).toBeNull()
  })

  it('where the feature is off it offers no form and says where to turn it on', async () => {
    service.getStatus.mockResolvedValue({ enabled: false } as RagStatus)
    render(<SWRConfig value={{ provider: () => new Map() }}><MemoryRouter><KnowledgeGenerationTab /></MemoryRouter></SWRConfig>)
    expect(await screen.findByText('Knowledge RAG is not enabled')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Admin → AI → AI configuration' })).toHaveAttribute('href', '/settings/ai')
    expect(service.getStatus).toHaveBeenCalledWith('project-1')
    expect(screen.queryByRole('button', { name: GENERATE })).toBeNull()
  })

  it.each([
    ['evidence', PREVIEW, 'retrieve', { total: 1, chunks: [chunk()] }],
    ['generated cases', GENERATE, 'generate', GENERATED],
  ] as const)('%s that arrive after a project switch are dropped', async (_what, name, call, value) => {
    const answer = deferred<RagRetrieveResponse | RagGenerateResponse>()
    service[call].mockReturnValueOnce(answer.promise as never)
    await open()
    type('Refunds of project 1')
    press(name)
    chooseProject('project-2')
    await screen.findByRole('button', { name: /Refund policy/ })
    await act(async () => answer.resolve(value as never))
    expect(service.listSources.mock.calls.map(([project]) => project)).toEqual(['project-1', 'project-2'])
    expect(screen.queryByText('A partial refund returns the tax.')).toBeNull()
    expect(screen.queryByRole('heading', { name: 'Partial refund returns the tax' })).toBeNull()
    expect(toast.success).not.toHaveBeenCalled()
    expect(prompt()).toHaveValue('')
  })

  it.each([
    ['evidence', PREVIEW, 'retrieve'],
    ['generation', GENERATE, 'generate'],
  ] as const)('a late %s failure of the old project is not shown in the new one', async (_what, name, call) => {
    const answer = deferred<never>()
    service[call].mockReturnValueOnce(answer.promise)
    await open()
    type('Refunds of project 1')
    press(name)
    chooseProject('project-2')
    await screen.findByRole('button', { name: /Refund policy/ })
    await act(async () => answer.reject(refused('Project 1 is locked')))
    expect(screen.queryByRole('alert')).toBeNull()
  })
})

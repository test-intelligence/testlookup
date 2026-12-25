/**
 * Editing a workflow definition: what cannot be saved is said before anything
 * is sent, what is saved is checked and shown as the server stored it, and a
 * refusal keeps the text. The project store and permissions are the real ones.
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { MemoryRouter } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { evaluateWorkflow, forkWorkflow, getWorkflowDefaults, listWorkflows, publishWorkflow, updateWorkflow, validateWorkflow, deleteWorkflow } from '@/services/workflowService'
import { useAuthStore } from '@/store/authStore'
import { useProjectStore } from '@/store/projectStore'
import type { WorkflowBody, WorkflowItem } from '@/types/workflowDefinition'
import WorkflowEditorPage from './WorkflowEditorPage'

vi.mock('@/services/workflowService', () => ({
  listWorkflows: vi.fn(), updateWorkflow: vi.fn(), validateWorkflow: vi.fn(), forkWorkflow: vi.fn(), evaluateWorkflow: vi.fn(),
  publishWorkflow: vi.fn(), deleteWorkflow: vi.fn(), getWorkflowDefaults: vi.fn(), setWorkflowDefault: vi.fn(), clearWorkflowDefault: vi.fn(),
}))
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))

const initial = { project: useProjectStore.getState(), auth: useAuthStore.getState() }
const BODY: WorkflowBody = {
  workflow_id: 'wf.fast', name: 'Fast triage', description: 'Quick analysis', base: 'offline',
  steps: [{ id: 'ingest', agent_id: 'agent.ingestion.v1', tools: [], reviews: [] }, { id: 'summary', agent_id: 'agent.summary.v1', tools: [], reviews: [] }],
  edges: [{ from: 'ingest', to: 'summary' }], loops: [],
  retry_policy: { max_attempts: 5, base_seconds: 30, cap_seconds: 600 }, review_policy: 'human_required', deadline_seconds: 1500,
}
const stored = (version: number, status: string, body: Partial<WorkflowBody> = {}, more: object = {}) => {
  const full = { ...BODY, ...body }
  return {
    id: `${full.workflow_id}-${version}`, workflow_id: full.workflow_id, version, name: full.name, description: full.description, base: full.base,
    definition: full, definition_sha256: `sha-${version}`, status, built_in: false, read_only: false, eval_verdict: null, eval_coverage: null, ...more,
  } as unknown as WorkflowItem
}
/** Each project's definitions on the server, newest first. */
let server: Record<string, WorkflowItem[]>
const refused = (detail: unknown) => ({ response: { status: 409, data: { detail } } })
const project = (id: string | null) => useProjectStore.setState({ activeProjectId: id, activeProject: id ? { id, name: id } : null } as never)

beforeEach(() => {
  vi.resetAllMocks()
  useAuthStore.setState({ user: { id: 'me', role: 'QA_LEAD' } as never })
  project('shop')
  server = { shop: [stored(1, 'draft')], bank: [stored(1, 'draft', { name: 'Bank triage', deadline_seconds: 60 })] }
  vi.mocked(listWorkflows).mockImplementation(async (id) => [...server[id]])
  vi.mocked(getWorkflowDefaults).mockResolvedValue({ project_id: 'shop', defaults: [] } as never)
  vi.mocked(validateWorkflow).mockResolvedValue({ valid: true, errors: [] } as never)
  // The server edits a draft in place and answers a published version with a new draft.
  vi.mocked(updateWorkflow).mockImplementation(async (id, _workflow, body) => {
    const latest = server[id][0]
    const isNew = latest.status === 'published'
    const saved = stored(latest.version + (isNew ? 1 : 0), 'draft', body)
    server[id] = isNew ? [saved, ...server[id]] : [saved, ...server[id].slice(1)]
    return { ...saved, created_version: isNew } as never
  })
})
afterEach(() => { useProjectStore.setState(initial.project, true); useAuthStore.setState(initial.auth, true) })

const show = async (name = 'Fast triage') => {
  render(<SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}><MemoryRouter><WorkflowEditorPage /></MemoryRouter></SWRConfig>)
  await screen.findByRole('heading', { name })
}
const click = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }))
const editor = () => screen.getByLabelText<HTMLTextAreaElement>('Workflow definition JSON')
const write = (body: unknown) => fireEvent.change(editor(), { target: { value: typeof body === 'string' ? body : JSON.stringify(body) } })

describe('text that is not a workflow', () => {
  it.each<[string, unknown, string | RegExp]>([
    ['broken JSON', '{ "workflow_id": ', /JSON|Unexpected end/],
    ['a list', [BODY], 'Workflow JSON must be an object.'],
    ['nothing at all', 'null', 'Workflow JSON must be an object.'],
    ['no name', { ...BODY, name: '' }, 'workflow_id, name, and base are required.'],
    ['no steps', { ...BODY, steps: [] }, 'steps must contain at least one workflow step.'],
    ['edges that are not a list', { ...BODY, edges: {} }, 'edges and loops must be arrays.'],
    ['no loops', { ...BODY, loops: undefined }, 'edges and loops must be arrays.'],
  ])('%s says what is wrong, draws nothing and cannot be saved', async (_what, text, problem) => {
    await show()
    write(text)
    expect(screen.getByRole('alert')).toHaveTextContent(problem)
    expect(screen.getByText('Fix the JSON to preview this workflow.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Save draft' })).toBeDisabled()
  })

  it('another workflow’s id is refused before anything is sent', async () => {
    await show()
    write({ ...BODY, workflow_id: 'wf.other' })
    click('Save draft')
    expect(toast.error).toHaveBeenCalledWith('workflow_id cannot be changed while editing; fork the workflow instead.')
    expect(updateWorkflow).not.toHaveBeenCalled()
  })

  it('a loop back to a step that is not there is left out of the picture', async () => {
    await show()
    write({ ...BODY, loops: [{ from: 'summary', to: 'ingest', max_iterations: 2 }, { from: 'summary', to: 'gone', max_iterations: 2 }] })
    expect(screen.getByRole('img')).toHaveAccessibleName(/with 2 steps/)
    expect(screen.getAllByTestId('workflow-preview-edge')).toHaveLength(2)
  })
})

describe('Save', () => {
  it('of a draft stores the text, checks that version and shows what is stored', async () => {
    vi.mocked(validateWorkflow).mockResolvedValue({ valid: false, errors: ['summary has no reviewer'] } as never)
    await show()
    write({ ...BODY, name: 'Faster triage' })
    expect(screen.getByText('Unsaved')).toBeInTheDocument()
    click('Save draft')
    expect(await screen.findByRole('heading', { name: 'Faster triage' })).toBeInTheDocument()
    expect(updateWorkflow).toHaveBeenCalledExactlyOnceWith('shop', 'wf.fast', { ...BODY, name: 'Faster triage' })
    expect(validateWorkflow).toHaveBeenCalledWith('shop', 'wf.fast', 1)
    expect(await screen.findByText('summary has no reviewer')).toBeInTheDocument()
    expect(screen.queryByText('Unsaved')).not.toBeInTheDocument()
    expect(toast.success).toHaveBeenCalledWith('Draft saved')
  })

  it('of a published version opens the new draft it made', async () => {
    server.shop = [stored(3, 'published')]
    await show()
    write({ ...BODY, deadline_seconds: 900 })
    click('Save as new draft')
    expect(await screen.findByText('wf.fast@4')).toBeInTheDocument()
    expect(JSON.parse(editor().value).deadline_seconds).toBe(900)
    expect(toast.success).toHaveBeenCalledWith('Draft version 4 created')
    click(/v3/)
    expect(editor()).toHaveAttribute('readonly')
    expect(screen.getByText('Historical versions are read-only. Select the newest version to edit.')).toBeInTheDocument()
  })

  it.each<[string, unknown, string]>([
    ['with a list of reasons', refused({ message: 'Invalid workflow', errors: ['unknown agent', 'cycle at summary'] }), 'Invalid workflow: unknown agent: cycle at summary'],
    ['with one reason', refused('A newer draft exists'), 'A newer draft exists'],
    ['without an answer', new Error('Network Error'), 'Network Error'],
    ['with nothing readable', {}, 'Workflow operation failed'],
  ])('refused %s says so and keeps the text to try again', async (_how, refusal, words) => {
    vi.mocked(updateWorkflow).mockRejectedValue(refusal)
    await show()
    write({ ...BODY, name: 'Faster triage' })
    click('Save draft')
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(words))
    expect(JSON.parse(editor().value).name).toBe('Faster triage')
    await waitFor(() => expect(screen.getByRole('button', { name: 'Save draft' })).toBeEnabled())
    expect(screen.getByText('Unsaved')).toBeInTheDocument()
  })
})

it('Save whose check could not be made is still a save, and opens the new draft', async () => {
  server.shop = [stored(3, 'published')]
  vi.mocked(validateWorkflow).mockRejectedValue(refused('The validator is restarting'))
  await show()
  write({ ...BODY, deadline_seconds: 900 })
  click('Save as new draft')
  expect(await screen.findByText('wf.fast@4')).toBeInTheDocument()
  await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Draft version 4 created'))
  expect(toast.error).toHaveBeenCalledExactlyOnceWith('The draft was not validated: The validator is restarting')
  // Saving again would make a second draft: there is nothing left to save.
  expect(screen.queryByText('Unsaved')).not.toBeInTheDocument()
  expect(screen.queryByText(/^Semantic validation/)).not.toBeInTheDocument()
})

describe('Validate', () => {
  it('checks the stored version and says it passed', async () => {
    await show()
    click('Validate')
    expect(await screen.findByText('Semantic validation passed')).toBeInTheDocument()
    expect(validateWorkflow).toHaveBeenCalledExactlyOnceWith('shop', 'wf.fast', 1)
    expect(toast.success).toHaveBeenCalledWith('Workflow is valid')
    write({ ...BODY, name: 'Changed since' })
    expect(screen.queryByText('Semantic validation passed')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Validate' })).toBeDisabled()
  })

  it('lists what is wrong, without calling it valid', async () => {
    vi.mocked(validateWorkflow).mockResolvedValue({ valid: false, errors: ['unknown agent', 'cycle'] } as never)
    await show()
    click('Validate')
    const panel = (await screen.findByText('Semantic validation failed')).closest('[role="status"]') as HTMLElement
    expect(within(panel).getAllByRole('listitem').map((problem) => problem.textContent)).toEqual(['unknown agent', 'cycle'])
    expect(toast.success).not.toHaveBeenCalled()
  })
})

it.each<[string, () => void, () => void]>([
  ['Validate', () => vi.mocked(validateWorkflow).mockRejectedValue(refused('Not now')), () => click('Validate')],
  ['Run evaluation', () => vi.mocked(evaluateWorkflow).mockRejectedValue(refused('Not now')), () => click('Run evaluation')],
  ['Publish', () => vi.mocked(publishWorkflow).mockRejectedValue(refused('Not now')), () => click('Publish')],
])('%s refused gives the server’s words and can be pressed again', async (name, refuse, press) => {
  refuse()
  await show()
  press()
  await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Not now'))
  await waitFor(() => expect(screen.getByRole('button', { name })).toBeEnabled())
  expect(screen.getByText('wf.fast@1')).toBeInTheDocument()
  expect(toast.success).not.toHaveBeenCalled()
})

it('a fork that is refused keeps what was typed; accepted, it opens the fork', async () => {
  vi.mocked(forkWorkflow).mockRejectedValueOnce(refused('wf.mine is taken')).mockImplementation(async (id, _from, { workflow_id, name }) => {
    server[id] = [...server[id], stored(1, 'draft', { workflow_id, name })]
    return server[id][server[id].length - 1]
  })
  await show()
  click('Fork workflow')
  fireEvent.change(screen.getByLabelText('New workflow ID'), { target: { value: ' wf.mine ' } })
  expect(screen.getByRole('button', { name: 'Create fork' })).toBeDisabled()
  fireEvent.change(screen.getByLabelText('Fork name'), { target: { value: ' Mine ' } })
  click('Create fork')
  await waitFor(() => expect(toast.error).toHaveBeenCalledWith('wf.mine is taken'))
  expect(screen.getByLabelText('Fork name')).toHaveValue(' Mine ')
  await waitFor(() => expect(screen.getByRole('button', { name: 'Create fork' })).toBeEnabled())
  click('Create fork')
  expect(await screen.findByRole('heading', { name: 'Mine' })).toBeInTheDocument()
  expect(forkWorkflow).toHaveBeenLastCalledWith('shop', 'wf.fast', { workflow_id: 'wf.mine', name: 'Mine', description: 'Quick analysis' }, 1)
  expect(screen.queryByLabelText('Fork name')).not.toBeInTheDocument()
})

it('Delete draft can be thought better of', async () => {
  await show()
  click('Delete draft')
  expect(screen.getByTestId('workflow-delete-draft-confirm')).toBeInTheDocument()
  click('Cancel')
  expect(screen.queryByTestId('workflow-delete-draft-confirm')).not.toBeInTheDocument()
  expect(deleteWorkflow).not.toHaveBeenCalled()
})

it('a list that cannot be read is read again on Retry', async () => {
  vi.mocked(listWorkflows).mockRejectedValueOnce(new Error('no'))
  render(<SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}><MemoryRouter><WorkflowEditorPage /></MemoryRouter></SWRConfig>)
  await screen.findByTestId('workflow-data-unavailable')
  click('Retry')
  expect(await screen.findByRole('heading', { name: 'Fast triage' })).toBeInTheDocument()
})

it.each([[null], ['all']])('with no one project (%s) asks for one and reads nothing', (id) => {
  project(id)
  render(<SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}><MemoryRouter><WorkflowEditorPage /></MemoryRouter></SWRConfig>)
  expect(screen.getByText('Workflow definitions, evaluation evidence, and publish authority belong to one project.')).toBeInTheDocument()
  expect(listWorkflows).not.toHaveBeenCalled()
})

// Both projects have their own wf.fast@1.
it('after a project switch the editor holds the new project’s own definition', async () => {
  await show()
  expect(JSON.parse(editor().value).deadline_seconds).toBe(1500)
  act(() => project('bank'))
  await screen.findByRole('heading', { name: 'Bank triage' })
  expect(JSON.parse(editor().value).deadline_seconds).toBe(60)
})

it('a save that answers after the switch changes nothing in the new project’s editor', async () => {
  let answer: (saved: unknown) => void = () => {}
  vi.mocked(updateWorkflow).mockReturnValue(new Promise(resolve => { answer = resolve }) as never)
  await show()
  write({ ...BODY, deadline_seconds: 900 })
  click('Save draft')
  act(() => project('bank'))
  await screen.findByRole('heading', { name: 'Bank triage' })
  await act(async () => answer({ ...stored(1, 'draft', { deadline_seconds: 900 }), created_version: false }))
  await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Draft saved'))
  expect(vi.mocked(updateWorkflow).mock.calls.map(([id]) => id)).toEqual(['shop'])
  expect(JSON.parse(editor().value).deadline_seconds).toBe(60)
  expect(screen.queryByText('Semantic validation passed')).not.toBeInTheDocument()
})

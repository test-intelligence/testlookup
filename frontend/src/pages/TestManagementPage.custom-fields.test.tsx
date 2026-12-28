/**
 * TM-6 L3 / L5 on /test-management: a project's own fields and templates.
 *
 *  - without the `test_case_custom_fields` flag, and in All Projects, nothing
 *    of it is read, shown or sent;
 *  - the filter rides the URL (`field=browser:Chrome`, repeated); the list
 *    waits for the fields to know it, and one the project cannot answer goes;
 *  - an open case shows its values, the edit form sends the changed ones, the
 *    bulk bar sets one field, and a new case starts from a template.
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { useEffect } from 'react'
import toast from 'react-hot-toast'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { useTestCaseFields, useTestCaseTemplates } from '@/hooks/useTestCaseFields'
import { useAuditLog, useTestCase, useTestCases } from '@/hooks/useTestManagement'
import { testCaseEditingService } from '@/services/testCaseEditingService'
import { testManagementService } from '@/services/testManagementService'
import { useAuthStore } from '@/store/authStore'
import { FIELD_LIST, NO_FIELD_LIST, NO_TEMPLATE_LIST, OLD_ZONE, PRIYA, TEMPLATE_LIST } from '@/test/caseFieldFixtures'
import type { ManagedTestCase } from '@/types/test-management'
import { TestCasesTab } from './TestManagementPage'

vi.mock('@/hooks/useTestManagement', async (importOriginal) => ({
  ...await importOriginal<typeof import('@/hooks/useTestManagement')>(),
  useAuditLog: vi.fn(), useTestCases: vi.fn(), useTestCase: vi.fn(),
}))
// The owner list is the real one: the filter by a person takes its people from it.
vi.mock('@/hooks/useTestLibrary', async (importOriginal) => ({
  ...(await import('@/test/testLibraryMocks')).testLibraryHookMocks(),
  useCaseOwnerOptions: (await importOriginal<typeof import('@/hooks/useTestLibrary')>()).useCaseOwnerOptions,
}))
vi.mock('@/hooks/useTestCaseFields', () => ({ useTestCaseFields: vi.fn(), useTestCaseTemplates: vi.fn(), refreshTestCaseFields: vi.fn() }))
vi.mock('@/hooks/useMyPermissions', () => ({ useMyPermissions: () => ({ can: () => true }) }))
vi.mock('@/hooks/useUserManagement', () => ({
  useProjectMembers: () => ({ data: [
    { user_id: '11111111-1111-4111-8111-111111111111', username: 'priya', full_name: 'Priya Shah' }, { user_id: 'u-1', username: 'ana', full_name: null },
  ], isLoading: false }),
}))
vi.mock('@/components/testManagement/EvidenceGapLists', () => ({ default: () => null }))
vi.mock('react-hot-toast', () => ({ default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }))
vi.mock('@/services/testCaseEditingService', async (importOriginal) => ({
  ...await importOriginal<typeof import('@/services/testCaseEditingService')>(),
  testCaseEditingService: { bulkUpdate: vi.fn(), updateCase: vi.fn(), getCaseFresh: vi.fn() },
}))
vi.mock('@/services/testManagementService', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/services/testManagementService')>()
  return { ...real, testManagementService: { ...real.testManagementService, createCase: vi.fn(), getCase: vi.fn() } }
})

const createCase = vi.mocked(testManagementService.createCase)
const updateCase = vi.mocked(testCaseEditingService.updateCase)
const bulkUpdate = vi.mocked(testCaseEditingService.bulkUpdate)

function testCase(over: Partial<ManagedTestCase>): ManagedTestCase {
  return {
    id: 'c-1', project_id: 'project-1', title: 'Pay by card', test_type: 'functional', priority: 'medium', severity: 'major', test_suite_id: null,
    status: 'draft', version: 3, is_automated: false, automation_status: 'not_automated', ai_generated: false, source: 'managed',
    allowed_actions: ['activate'], created_at: '2026-10-01T00:00:00Z', updated_at: '2026-10-09T00:00:00Z', ...over,
  }
}
const CARD = testCase({
  custom_fields: { browser: 'Opera', platforms: ['Web', 'iOS'], price: 0, due: '2026-03-01', signed_by: PRIYA, zone: 'A' },
  custom_field_people: { [PRIYA]: 'Priya Shah' },
})
const PLAIN = testCase({ id: 'c-2', title: 'Pay by invoice', version: 5 })

let address = ''
function Address() {
  const { search } = useLocation()
  useEffect(() => { address = decodeURIComponent(search) }, [search])
  return null
}
function renderTab(search = '', { projectId = 'project-1' as string | null, on = true } = {}) {
  return render(
    <MemoryRouter initialEntries={[`/test-management${search}`]}>
      <Address />
      <Routes>
        <Route
          path="/test-management"
          element={<TestCasesTab followAiTask={vi.fn()} projectId={projectId} lifecycleV2 customFieldsEnabled={on} />}
        />
      </Routes>
    </MemoryRouter>,
  )
}
type FieldsAnswer = ReturnType<typeof useTestCaseFields>
type TemplatesAnswer = ReturnType<typeof useTestCaseTemplates>
const idle = { data: undefined, error: undefined, isLoading: false, isValidating: false, mutate: vi.fn() }
const answerFields = (over: Partial<FieldsAnswer>) => vi.mocked(useTestCaseFields).mockReturnValue({ ...idle, ...over } as FieldsAnswer)
const answerTemplates = (over: Partial<TemplatesAnswer>) => vi.mocked(useTestCaseTemplates).mockReturnValue({ ...idle, ...over } as TemplatesAnswer)
const sent = () => vi.mocked(useTestCases).mock.calls.slice(-1)[0] as [Record<string, unknown>, boolean]
const type = (element: HTMLElement, value: string) => fireEvent.change(element, { target: { value } })
const press = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }))
const fieldsButton = () => document.querySelector('[data-case-filter="fields"]') as HTMLButtonElement
const chips = () => Array.from(document.querySelectorAll('[data-field-chip]')).map((chip) => chip.textContent)
const tile = (key: string) => document.querySelector(`[data-case-field="${key}"]`)

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
  act(() => useAuthStore.setState({ user: { id: 'u-1', role: 'QA_LEAD' } as never }))
  vi.mocked(useAuditLog).mockReturnValue({ data: undefined } as ReturnType<typeof useAuditLog>)
  vi.mocked(useTestCases).mockReturnValue({
    data: { items: [CARD, PLAIN], total: 2, page: 1, size: 25, pages: 1 }, error: undefined, isLoading: false, mutate: vi.fn(),
  } as unknown as ReturnType<typeof useTestCases>)
  vi.mocked(useTestCase).mockReturnValue({ data: undefined } as ReturnType<typeof useTestCase>)
  answerFields({ data: FIELD_LIST })
  answerTemplates({ data: TEMPLATE_LIST })
  createCase.mockResolvedValue(CARD)
})

describe('off, or without fields', () => {
  it.each([
    ['the flag is off', { on: false }],
    ['All Projects', { projectId: null }],
  ])('%s: nothing is read, and a filter in the address is not sent', async (_name, options) => {
    answerFields({})
    renderTab('?field=browser:Chrome', options)
    for (const [, enabled] of vi.mocked(useTestCaseFields).mock.calls) expect(enabled).toBe(false)
    expect(sent()[0]).not.toHaveProperty('custom_field')
    expect(sent()[1]).toBe(true)
    expect(fieldsButton()).toBeNull()
    expect(chips()).toEqual([])
  })

  it('a project without fields shows no filter, no "Set a field", and an engineer the way to add some', async () => {
    answerFields({ data: NO_FIELD_LIST })
    answerTemplates({ data: NO_TEMPLATE_LIST })
    renderTab()
    expect(fieldsButton()).toBeNull()
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select Pay by card' }))
    expect(within(screen.getByRole('combobox', { name: 'Action' })).queryByRole('option', { name: 'Set a field' })).toBeNull()
    press('New test case from catalog toolbar')
    expect(document.querySelector('[data-custom-fields]')).toBeNull()
    expect(screen.queryByLabelText('Template')).toBeNull()
    expect(screen.getByRole('link', { name: 'Add templates and your own fields' })).toHaveAttribute('href', '/settings/test-case-fields')
  })

  it('a tester, who cannot add any, is not sent there', () => {
    act(() => useAuthStore.setState({ user: { id: 'u-1', role: 'TESTER' } as never }))
    answerFields({ data: NO_FIELD_LIST })
    answerTemplates({ data: NO_TEMPLATE_LIST })
    renderTab()
    press('New test case from catalog toolbar')
    expect(screen.getByLabelText('Title *')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Add templates and your own fields' })).toBeNull()
  })
})

describe('the filter', () => {
  it('is added in the row under the filters, rides the address, and a chip takes it off', async () => {
    renderTab()
    expect(screen.queryByRole('group', { name: 'Filter by custom field' })).toBeNull()
    fireEvent.click(fieldsButton())
    expect(within(screen.getByLabelText('Field')).getAllByRole('option').map((o) => o.textContent)).toEqual([
      'Choose a field…', 'Browser', 'Platforms', 'Price', 'Due', 'Signed by', 'Notes',
    ])
    type(screen.getByLabelText('Field'), 'browser')
    expect(screen.getByRole('button', { name: 'Add filter' })).toBeDisabled()
    type(screen.getByLabelText('Browser is'), 'Firefox')
    press('Add filter')
    await waitFor(() => expect(address).toBe('?field=browser:Firefox'))
    expect(sent()[0]).toMatchObject({ custom_field: 'browser:Firefox', page: 1 })

    type(screen.getByLabelText('Field'), 'price')
    type(screen.getByLabelText('Price from'), 'x')
    expect(screen.getByRole('button', { name: 'Add filter' })).toBeDisabled()
    type(screen.getByLabelText('Price from'), '1')
    type(screen.getByLabelText('Price to'), '5')
    press('Add filter')
    await waitFor(() => expect(chips()).toHaveLength(2))
    type(screen.getByLabelText('Field'), 'due')
    press('No value')
    await waitFor(() => expect(chips()).toHaveLength(3))
    type(screen.getByLabelText('Field'), 'signed_by')
    type(screen.getByLabelText('Signed by is'), PRIYA)
    press('Add filter')
    await waitFor(() => expect(chips()).toEqual(['Browser: Firefox×', 'Price: 1 to 5×', 'Due: no value×', 'Signed by: Priya Shah×']))
    expect(fieldsButton()).toHaveTextContent('Fields (4)')

    press('Remove the filter Price: 1 to 5')
    await waitFor(() => expect(sent()[0]).toMatchObject({ custom_field: ['browser:Firefox', 'due:', `signed_by:${PRIYA}`] }))
  })

  it('the list waits until the fields are read, then asks', () => {
    answerFields({ isLoading: true })
    const view = renderTab('?field=browser:Chrome')
    expect(sent()[1]).toBe(false)
    answerFields({ data: FIELD_LIST })
    view.unmount()
    renderTab('?field=browser:Chrome')
    expect(sent()).toEqual([expect.objectContaining({ custom_field: 'browser:Chrome' }), true])
    expect(chips()).toEqual(['Browser: Chrome×'])
  })

  it('asks without waiting when no field is named, and when the fields could not be read', () => {
    answerFields({ isLoading: true })
    renderTab().unmount()
    expect(sent()[1]).toBe(true)
    answerFields({ error: new Error('down') })
    renderTab('?field=browser:Chrome')
    expect(sent()).toEqual([expect.objectContaining({ custom_field: 'browser:Chrome' }), true])
  })

  it('a filter this project cannot answer is never sent, and leaves the address', async () => {
    renderTab(`?field=${OLD_ZONE.key}:A&field=browser:Chrome&field=price:cheap`)
    for (const [params] of vi.mocked(useTestCases).mock.calls) expect((params as Record<string, unknown>).custom_field).toBe('browser:Chrome')
    await waitFor(() => expect(address).toBe('?field=browser:Chrome'))
  })
})

describe('one test case', () => {
  it('shows the values of the fields in use, in words', () => {
    renderTab('?case=c-1')
    expect(['browser', 'platforms', 'price', 'due', 'signed_by'].map((key) => tile(key)?.textContent)).toEqual([
      'BrowserOpera', 'PlatformsWeb, iOS', 'Price0', 'DueMar 1, 2026', 'Signed byPriya Shah',
    ])
    expect(tile('notes'), 'no value, no tile').toBeNull()
    expect(tile('zone'), 'removed').toBeNull()
  })

  it('the edit form keeps an option that is gone, and sends only what was changed', async () => {
    updateCase.mockResolvedValue({ ...CARD, version: 4 })
    renderTab('?case=c-1')
    press('Edit')
    const form = within(document.querySelector('[data-custom-fields]') as HTMLElement)
    expect(form.getByLabelText('Browser *')).toHaveValue('Opera')
    expect(form.getByLabelText('Signed by')).toHaveValue(PRIYA)
    type(form.getByLabelText('Price'), 'cheap')
    press('Save changes')
    expect(await screen.findByText('Price must be a number.')).toBeInTheDocument()
    type(form.getByLabelText('Price'), '')
    type(form.getByLabelText('Notes'), 'Check the receipt')
    press('Save changes')
    await waitFor(() => expect(updateCase).toHaveBeenCalledWith('c-1', {
      expected_version: 3, custom_fields: { price: null, notes: 'Check the receipt' },
    }))
  })

  it('a required value cannot be emptied, and a case that never had it can be saved without', async () => {
    updateCase.mockResolvedValue({ ...PLAIN, version: 6 })
    const view = renderTab('?case=c-1')
    press('Edit')
    type(screen.getByLabelText('Browser *'), '')
    press('Save changes')
    expect(await screen.findByText('Browser is required.')).toBeInTheDocument()
    expect(updateCase).not.toHaveBeenCalled()
    view.unmount()
    renderTab('?case=c-2')
    press('Edit')
    type(screen.getByLabelText('Notes'), 'x')
    press('Save changes')
    await waitFor(() => expect(updateCase).toHaveBeenCalledWith('c-2', { expected_version: 5, custom_fields: { notes: 'x' } }))
  })
})

describe('the bulk bar', () => {
  const choose = (label: string, value: string) => type(screen.getByRole('combobox', { name: label }), value)
  const start = (key: string) => {
    renderTab()
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select Pay by card' }))
    choose('Action', 'set_field')
    choose('Field', key)
  }
  beforeEach(() => {
    bulkUpdate.mockResolvedValue({ action: 'set_field', requested: 1, changed: 1, unchanged: 0, skipped: 0, not_found: 0, results: [{ id: 'c-1', outcome: 'changed' }] })
  })

  it('sets a number as a number', async () => {
    start('price')
    expect(screen.getByRole('button', { name: 'Apply' })).toBeDisabled()
    type(screen.getByRole('textbox', { name: 'Price' }), '12.5')
    press('Apply')
    await waitFor(() => expect(bulkUpdate).toHaveBeenCalledWith({
      project_id: 'project-1', case_ids: ['c-1'], expected_versions: { 'c-1': 3 }, action: 'set_field', field: 'price', value: 12.5,
    }))
  })

  it('empties a field, but not one that is required', async () => {
    start('browser')
    expect(screen.queryByRole('checkbox', { name: 'Empty it' })).toBeNull()
    choose('Field', 'platforms')
    fireEvent.click(screen.getByRole('checkbox', { name: 'Empty it' }))
    expect(screen.queryByRole('group', { name: 'Platforms' })).toBeNull()
    press('Apply')
    await waitFor(() => expect(bulkUpdate).toHaveBeenCalledWith(expect.objectContaining({ field: 'platforms', value: null })))
  })

  it('names a person, and forgets the value when another field is chosen', async () => {
    start('signed_by')
    choose('Signed by', PRIYA)
    choose('Field', 'browser')
    expect(screen.getByRole('button', { name: 'Apply' })).toHaveAttribute('title', 'Give a value for Browser.')
    choose('Field', 'signed_by')
    choose('Signed by', PRIYA)
    press('Apply')
    await waitFor(() => expect(bulkUpdate).toHaveBeenCalledWith(expect.objectContaining({ field: 'signed_by', value: PRIYA })))
  })
})

describe('a new test case', () => {
  const open = () => { renderTab(); press('New test case from catalog toolbar') }

  it('starts from a template, keeps what was typed, and sends the fields', async () => {
    open()
    type(screen.getByLabelText('Title *'), 'Refund')
    type(screen.getByLabelText('Preconditions'), 'Mine')
    type(screen.getByLabelText('Template'), 'template-api-check')
    expect(document.querySelector('[data-case-template]')).toHaveTextContent('One endpoint, one answer')
    expect(screen.getByLabelText('Test Type')).toHaveValue('integration')
    expect(screen.getByLabelText('Browser *')).toHaveValue('Chrome')
    fireEvent.click(screen.getByLabelText('iOS'))
    press('Create Test Case')
    await waitFor(() => expect(createCase).toHaveBeenCalledTimes(1))
    expect(createCase.mock.calls[0][0]).toMatchObject({
      title: 'Refund', test_type: 'integration', priority: 'high', preconditions: 'Mine', tags: ['api', 'smoke'],
      steps: [{ step_number: 1, action: 'Send the request', expected_result: '200' }, { step_number: 2, action: 'Read the body', expected_result: '' }],
      custom_fields: { browser: 'Chrome', platforms: ['iOS'], price: 5 },
    })
  })

  it('says which required field is missing, and what the server refuses', async () => {
    open()
    type(screen.getByLabelText('Title *'), 'Refund')
    press('Create Test Case')
    expect(toast.error).toHaveBeenLastCalledWith('Browser is required.')
    expect(createCase).not.toHaveBeenCalled()
    createCase.mockRejectedValue({ isAxiosError: true, response: { status: 422, data: { detail: 'Browser must be one of: Edge.' } } })
    type(screen.getByLabelText('Browser *'), 'Chrome')
    press('Create Test Case')
    await waitFor(() => expect(toast.error).toHaveBeenLastCalledWith('Browser must be one of: Edge.'))
    expect(screen.getByLabelText('Title *')).toHaveValue('Refund')
  })
})

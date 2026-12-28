/**
 * TM-6 L3 / L5: Settings › Test case fields.
 *
 * The REAL service and SWR hooks run (an isolated SWRConfig and the app's mutate bridge, so what a write re-reads is
 * real); only `services/http` is mocked, so each request is checked as the browser would send it.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { SwrMutateBridge } from '@/components/SwrMutateBridge'
import { ALL_PROJECTS_ID } from '@/store/projectStore'
import { API_CHECK, BROWSER, DUE, FIELD_LIST, NO_FIELD_LIST, NO_TEMPLATE_LIST, OLD_ZONE, PLATFORMS, PRICE, TEMPLATE_LIST } from '@/test/caseFieldFixtures'
import type { CaseFieldList, CaseTemplateList } from '@/types/test-library'
import TestCaseFieldsPage from './TestCaseFieldsPage'

const { http, store, may } = vi.hoisted(() => ({
  http: { getData: vi.fn(), postData: vi.fn(), patchData: vi.fn(), putData: vi.fn(), deleteData: vi.fn() },
  store: { activeProjectId: 'project-1' as string | null, projects: [{ id: 'project-1', name: 'Shop' }], setActiveProject: vi.fn() },
  may: { lead: true, engineer: true, flag: true as boolean | undefined },
}))
vi.mock('@/services/http', () => ({
  getData: (...a: unknown[]) => http.getData(...a), postData: (...a: unknown[]) => http.postData(...a),
  patchData: (...a: unknown[]) => http.patchData(...a), putData: (...a: unknown[]) => http.putData(...a),
  deleteData: (...a: unknown[]) => http.deleteData(...a),
}))
vi.mock('@/store/projectStore', async (importOriginal) => ({
  ...await importOriginal<typeof import('@/store/projectStore')>(),
  useProjectStore: (sel: (s: typeof store) => unknown) => sel(store),
}))
vi.mock('@/hooks/usePermissions', () => ({ usePermissions: () => ({ isQaLead: may.lead, isQaEngineer: may.engineer }) }))
vi.mock('@/hooks/useRoleInProject', () => ({
  useRoleInProject: (_role: string, _project: string, held: boolean) => ({ holds: held, waiting: false, lowerHere: false }),
}))
vi.mock('@/hooks/useFeatureFlags', () => ({ useFeatureFlagStatus: () => may.flag }))
vi.mock('@/hooks/useUserManagement', () => ({
  useProjectMembers: () => ({ data: [{ user_id: 'u-priya', username: 'priya', full_name: 'Priya Shah' }] }),
}))

const FIELDS = '/api/v1/test-management/case-fields'
const TEMPLATES = '/api/v1/test-management/case-templates'
const QUIET = { suppressToast: true }
const refusal = (detail: string, status = 409) => ({ isAxiosError: true, response: { status, data: { detail } } })

let fields: CaseFieldList
let templates: CaseTemplateList

function renderPage() {
  return render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
      <SwrMutateBridge />
      <MemoryRouter><TestCaseFieldsPage /></MemoryRouter>
    </SWRConfig>,
  )
}
const fieldsPanel = () => within(screen.getByTestId('case-fields-panel'))
const templatesPanel = () => within(screen.getByTestId('case-templates-panel'))
const fieldRow = (key: string) => within(document.querySelector(`[data-case-field-row="${key}"]`) as HTMLElement)
const type = (element: HTMLElement, value: string) => fireEvent.change(element, { target: { value } })
const press = (name: string) => fireEvent.click(screen.getByRole('button', { name }))
const reads = (url: string) => http.getData.mock.calls.filter(([one]) => one === url).length
const shown = () => screen.findByRole('table', { name: 'Fields' })

beforeEach(() => {
  vi.clearAllMocks()
  store.activeProjectId = 'project-1'
  Object.assign(may, { lead: true, engineer: true, flag: true })
  fields = FIELD_LIST
  templates = TEMPLATE_LIST
  http.getData.mockImplementation((url: string) => {
    if (url === FIELDS) return Promise.resolve(fields)
    if (url === TEMPLATES) return Promise.resolve(templates)
    return Promise.reject(new Error(`unexpected GET ${url}`))
  })
  for (const send of [http.postData, http.patchData, http.putData, http.deleteData]) send.mockResolvedValue({})
})

describe('what is read', () => {
  it('All Projects shows the project prompt and asks for nothing', () => {
    store.activeProjectId = ALL_PROJECTS_ID
    renderPage()
    expect(screen.getByRole('heading', { name: 'Test case fields' })).toBeInTheDocument()
    expect(screen.getByText(/Fields and templates belong to one project/)).toBeInTheDocument()
    expect(http.getData).not.toHaveBeenCalled()
  })

  it('a project that has them off says who turns them on, and asks for nothing', () => {
    may.flag = false
    renderPage()
    expect(screen.getByText(/off for this project. An administrator turns them on/)).toBeInTheDocument()
    expect(http.getData).not.toHaveBeenCalled()
  })

  it('says nothing about it while the flag is not known', () => {
    may.flag = undefined
    renderPage()
    expect(screen.queryByText(/off for this project/)).toBeNull()
    expect(http.getData).not.toHaveBeenCalled()
  })

  it('lists the fields with how many test cases use each, the removed ones apart, and what a template fills in', async () => {
    renderPage()
    await shown()
    expect(http.getData.mock.calls).toEqual(expect.arrayContaining([
      [FIELDS, { params: { project_id: 'project-1', usage: true } }], [TEMPLATES, { params: { project_id: 'project-1' } }],
    ]))
    const cells = Array.from(document.querySelectorAll('[data-case-field-row]')).map((row) => (
      Array.from(row.querySelectorAll('td')).slice(0, 3).map((cell) => cell.textContent)
    ))
    expect(cells).toEqual([
      ['BrowserRequiredChrome, Firefox, Safari', 'Single choice', '12'], ['PlatformsWeb, iOS, Android', 'Multiple choice', '1'],
      ['PriceIn euros', 'Number', '0'], ['Due', 'Date', '3'], ['Signed by', 'Person', '0'], ['Notes', 'Text', '0'],
    ])
    expect(document.querySelector('[data-case-fields-removed]')).toHaveTextContent('Removed fieldsZoneTextBring back')
    expect(document.querySelector('[data-case-template-row="API check"]')).toHaveTextContent(
      'API checkOne endpoint, one answerTest type, Priority, Preconditions, 2 steps, Tags, Browser, Price',
    )
    expect(document.querySelector('[data-case-template-row="Blank"]')).toHaveTextContent('Blank—')
  })

  it('a project without any says what they are for', async () => {
    fields = NO_FIELD_LIST
    templates = NO_TEMPLATE_LIST
    renderPage()
    expect(await screen.findByText(/^No fields yet/)).toBeInTheDocument()
    expect(await screen.findByText(/^No templates yet/)).toBeInTheDocument()
    expect(document.querySelector('[data-case-fields-removed]')).toBeNull()
  })

  it('each list says when it could not be read, and reads again on Retry', async () => {
    http.getData.mockImplementation((url: string) => (url === FIELDS ? Promise.reject(new Error('down')) : Promise.resolve(templates)))
    renderPage()
    expect(await screen.findByText('The fields could not be loaded.')).toBeInTheDocument()
    expect(await screen.findByRole('table', { name: 'Templates' })).toBeInTheDocument()
    // Without the fields a template cannot be edited: its form could not show them.
    expect(screen.getByRole('button', { name: 'Edit API check' })).toBeDisabled()
    expect(screen.queryByRole('button', { name: 'Add template' })).toBeNull()
    http.getData.mockImplementation((url: string) => Promise.resolve(url === FIELDS ? fields : templates))
    press('Retry')
    await shown()
  })
})

describe('who may change them', () => {
  it('a QA engineer changes the templates and only reads the fields', async () => {
    may.lead = false
    renderPage()
    await shown()
    expect(fieldsPanel().queryAllByRole('button')).toEqual([])
    expect(templatesPanel().getByRole('button', { name: 'Add template' })).toBeEnabled()
    expect(templatesPanel().getByRole('button', { name: 'Edit API check' })).toBeEnabled()
  })

  it('a tester reads both', async () => {
    Object.assign(may, { lead: false, engineer: false })
    renderPage()
    await shown()
    await screen.findByRole('table', { name: 'Templates' })
    expect(fieldsPanel().queryAllByRole('button')).toEqual([])
    expect(templatesPanel().queryAllByRole('button')).toEqual([])
  })
})

describe('fields', () => {
  it('adds a text, then a choice with its options', async () => {
    renderPage()
    await shown()
    press('Add field')
    expect(screen.queryByLabelText('Options')).toBeNull()
    type(screen.getByLabelText('Name'), ' Browser version ')
    fireEvent.submit(screen.getByLabelText('Name').closest('form') as HTMLFormElement)
    await waitFor(() => expect(http.postData).toHaveBeenCalledWith(
      FIELDS, { project_id: 'project-1', name: 'Browser version', type: 'text', required: false }, QUIET,
    ))
    await waitFor(() => expect(screen.queryByTestId('case-field-form')).toBeNull())
    expect(reads(FIELDS)).toBe(2)
    expect(reads(TEMPLATES), 'a removed field leaves the templates too').toBe(2)

    press('Add field')
    type(screen.getByLabelText('Name'), 'Region')
    type(screen.getByLabelText('Type'), 'single_choice')
    type(screen.getByLabelText('Options'), 'EU \n\n US')
    type(screen.getByLabelText('Help text (optional)'), 'Where it runs')
    fireEvent.click(screen.getByLabelText('Required'))
    fireEvent.submit(screen.getByLabelText('Name').closest('form') as HTMLFormElement)
    await waitFor(() => expect(http.postData).toHaveBeenLastCalledWith(
      FIELDS, { project_id: 'project-1', name: 'Region', type: 'single_choice', required: true, options: ['EU', 'US'], help_text: 'Where it runs' }, QUIET,
    ))
  })

  it("keeps the form and shows the server's sentence when it refuses", async () => {
    http.postData.mockRejectedValue(refusal('"Zone" is a removed field of this project: bring it back instead.'))
    renderPage()
    await shown()
    press('Add field')
    type(screen.getByLabelText('Name'), 'Zone')
    fireEvent.submit(screen.getByLabelText('Name').closest('form') as HTMLFormElement)
    expect(await screen.findByRole('alert')).toHaveTextContent('"Zone" is a removed field of this project: bring it back instead.')
    expect(screen.getByLabelText('Name')).toHaveValue('Zone')
    type(screen.getByLabelText('Name'), 'Zones')
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('an edit sends only what changed, and the type is fixed', async () => {
    renderPage()
    await shown()
    press('Edit Browser')
    expect(screen.getByLabelText('Type')).toBeDisabled()
    expect(screen.getByLabelText('Options')).toHaveValue('Chrome\nFirefox\nSafari')
    type(screen.getByLabelText('Options'), 'Chrome\nFirefox')
    fireEvent.submit(screen.getByLabelText('Name').closest('form') as HTMLFormElement)
    await waitFor(() => expect(http.patchData).toHaveBeenCalledWith(`${FIELDS}/${BROWSER.id}`, { options: ['Chrome', 'Firefox'] }, QUIET))
    await waitFor(() => expect(screen.queryByTestId('case-field-form')).toBeNull())

    press('Edit Price')
    type(screen.getByLabelText('Help text (optional)'), ' ')
    fireEvent.click(screen.getByLabelText('Required'))
    fireEvent.submit(screen.getByLabelText('Name').closest('form') as HTMLFormElement)
    await waitFor(() => expect(http.patchData).toHaveBeenLastCalledWith(`${FIELDS}/${PRICE.id}`, { required: true, help_text: null }, QUIET))
  })

  it('an edit without a change sends nothing', async () => {
    renderPage()
    await shown()
    press('Edit Due')
    fireEvent.submit(screen.getByLabelText('Name').closest('form') as HTMLFormElement)
    await waitFor(() => expect(screen.queryByTestId('case-field-form')).toBeNull())
    expect(http.patchData).not.toHaveBeenCalled()
  })

  it('the arrows send the whole new order; the ends go no further', async () => {
    renderPage()
    await shown()
    expect(screen.getByRole('button', { name: 'Move Browser up' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Move Notes down' })).toBeDisabled()
    press('Move Price up')
    await waitFor(() => expect(http.putData).toHaveBeenCalledWith(`${FIELDS}/order`, {
      project_id: 'project-1', field_ids: [BROWSER.id, PRICE.id, PLATFORMS.id, DUE.id, 'field-signed_by', 'field-notes'],
    }, QUIET))
  })

  it('Remove says what happens to the values and asks first', async () => {
    renderPage()
    await shown()
    press('Remove Browser')
    expect(http.deleteData).not.toHaveBeenCalled()
    expect(screen.getByRole('group', { name: /^Remove Browser\?/ })).toHaveTextContent(
      'Remove Browser? It leaves the forms, the filters and the exports. 12 test cases keep their values, shown again if you bring the field back.',
    )
    press('Remove Platforms')
    expect(screen.getByRole('group', { name: /^Remove Platforms\?/ })).toHaveTextContent('1 test case keeps its value, shown again')
    press('Remove Price')
    expect(screen.getByRole('group', { name: /^Remove Price\?/ })).toHaveTextContent(/exports\.Cancel/)
    fireEvent.click(screen.getByRole('button', { name: 'Remove' }))
    await waitFor(() => expect(http.deleteData).toHaveBeenCalledWith(`${FIELDS}/${PRICE.id}`, QUIET))
    await waitFor(() => expect(screen.queryByRole('group', { name: /^Remove/ })).toBeNull())
    expect(reads(FIELDS)).toBe(2)
  })

  it('a removal that is refused is said under its row', async () => {
    http.deleteData.mockRejectedValue(refusal('You need the QA lead role in this project.', 403))
    renderPage()
    await shown()
    press('Remove Price')
    fireEvent.click(screen.getByRole('button', { name: 'Remove' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('You need the QA lead role in this project.')
  })

  it('brings a removed field back, or says why not', async () => {
    http.patchData.mockRejectedValueOnce(refusal('A project has at most 30 fields. Remove one first.', 422))
    renderPage()
    await shown()
    press('Bring back Zone')
    expect(await screen.findByRole('alert')).toHaveTextContent('A project has at most 30 fields. Remove one first.')
    press('Bring back Zone')
    await waitFor(() => expect(http.patchData).toHaveBeenLastCalledWith(`${FIELDS}/${OLD_ZONE.id}`, { removed: false }, QUIET))
    await waitFor(() => expect(screen.queryByRole('alert')).toBeNull())
  })

  it('at the most there can be, no other can be added', async () => {
    fields = { ...FIELD_LIST, max_fields: 6 }
    renderPage()
    await shown()
    expect(screen.getByRole('button', { name: 'Add field' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Add field' })).toHaveAttribute('title', 'A project has at most 6 fields. Remove one first.')
  })

  it('a half-typed form asks before another one takes its place', async () => {
    renderPage()
    await shown()
    press('Add field')
    type(screen.getByLabelText('Name'), 'Half')
    press('Edit Browser')
    expect(screen.getByLabelText('Name')).toHaveValue('Half')
    press('Remove Browser')
    expect(screen.queryByRole('group', { name: /^Remove Browser/ })).toBeNull()
    press('Discard changes')
    expect(screen.queryByTestId('case-field-form')).toBeNull()
    expect(screen.getByRole('group', { name: /^Remove Browser\?/ })).toBeInTheDocument()
  })
})

describe('templates', () => {
  it('adds one with only what was filled in, a required field left empty', async () => {
    renderPage()
    await shown()
    press('Add template')
    const form = within(screen.getByTestId('case-template-form'))
    expect(form.getByText('Browser').textContent).toBe('Browser')
    type(form.getByLabelText('Name'), 'Smoke check')
    type(form.getByLabelText('Test type'), 'smoke')
    type(form.getByLabelText('Step 1 action'), 'Open the shop')
    type(form.getByLabelText('Tags'), 'smoke, shop')
    type(form.getByLabelText('Price'), '3')
    fireEvent.click(form.getByLabelText('Web'))
    fireEvent.submit(form.getByLabelText('Name').closest('form') as HTMLFormElement)
    await waitFor(() => expect(http.postData).toHaveBeenCalledWith(TEMPLATES, {
      project_id: 'project-1', name: 'Smoke check', description: null, test_type: 'smoke', priority: null, preconditions: null,
      steps: [{ step_number: 1, action: 'Open the shop', expected_result: '' }], expected_result: null, tags: ['smoke', 'shop'],
      custom_fields: { platforms: ['Web'], price: 3 },
    }, QUIET))
    await waitFor(() => expect(screen.queryByTestId('case-template-form')).toBeNull())
    expect(reads(TEMPLATES)).toBe(2)
  })

  it('an edit sends the whole template, with what was emptied as nothing', async () => {
    renderPage()
    await shown()
    press('Edit API check')
    const form = within(screen.getByTestId('case-template-form'))
    expect(form.getByLabelText('Step 2 action')).toHaveValue('Read the body')
    expect(form.getByLabelText('Browser')).toHaveValue('Chrome')
    type(form.getByLabelText('Preconditions'), '')
    fireEvent.click(form.getByRole('button', { name: 'Remove step 1' }))
    type(form.getByLabelText('Browser'), '')
    fireEvent.submit(form.getByLabelText('Name').closest('form') as HTMLFormElement)
    await waitFor(() => expect(http.patchData).toHaveBeenCalledWith(`${TEMPLATES}/${API_CHECK.id}`, {
      name: 'API check', description: 'One endpoint, one answer', test_type: 'integration', priority: 'high', preconditions: null,
      steps: [{ step_number: 1, action: 'Read the body', expected_result: '' }], expected_result: null, tags: ['api', 'smoke'],
      custom_fields: { price: 5 },
    }, QUIET))
  })

  it("shows the server's sentence when it refuses, and deletes only after asking", async () => {
    http.postData.mockRejectedValue(refusal('Give the template a name.', 422))
    http.deleteData.mockRejectedValueOnce(refusal('Template not found', 404))
    renderPage()
    await shown()
    press('Add template')
    fireEvent.submit(within(screen.getByTestId('case-template-form')).getByLabelText('Name').closest('form') as HTMLFormElement)
    expect(await screen.findByRole('alert')).toHaveTextContent('Give the template a name.')
    fireEvent.click(within(screen.getByTestId('case-template-form')).getByRole('button', { name: 'Cancel' }))

    press('Delete API check')
    expect(http.deleteData).not.toHaveBeenCalled()
    expect(screen.getByRole('group', { name: /^Delete API check\?/ })).toHaveTextContent('Test cases made from it stay as they are.')
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Template not found')
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }))
    await waitFor(() => expect(http.deleteData).toHaveBeenLastCalledWith(`${TEMPLATES}/${API_CHECK.id}`, QUIET))
    await waitFor(() => expect(screen.queryByRole('group', { name: /^Delete/ })).toBeNull())
  })
})

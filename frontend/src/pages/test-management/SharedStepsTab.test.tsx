/**
 * TM-6 L2: the Shared steps section.
 *
 * The REAL services and SWR hooks run (an isolated SWRConfig and the app's mutate bridge, so what a write re-reads is
 * real); only `services/http` is mocked, so each request is checked as the browser would send it.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { MemoryRouter } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { SwrMutateBridge } from '@/components/SwrMutateBridge'
import { CASE_IDS, LOGIN_DETAIL, LOGIN_ID, LOGIN_VERSIONS, LOGOUT, LOGOUT_DETAIL, LOGOUT_ID, SHARED_LIST, sharedSteps } from '@/test/sharedStepsFixtures'
import type { SharedStepsList } from '@/types/test-library'
import SharedStepsTab from './SharedStepsTab'
import { NAME_MISSING, NOTHING_CHANGED, STEP_MISSING } from './sharedStepsModel'

const { http, may } = vi.hoisted(() => ({
  http: { getData: vi.fn(), postData: vi.fn(), patchData: vi.fn(), putData: vi.fn(), deleteData: vi.fn() },
  may: { engineer: true, tester: true, flag: true as boolean | undefined },
}))
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))
vi.mock('@/services/http', () => ({
  getData: (...a: unknown[]) => http.getData(...a), postData: (...a: unknown[]) => http.postData(...a),
  patchData: (...a: unknown[]) => http.patchData(...a), putData: (...a: unknown[]) => http.putData(...a),
  deleteData: (...a: unknown[]) => http.deleteData(...a),
}))
vi.mock('@/hooks/usePermissions', () => ({ usePermissions: () => ({ isQaEngineer: may.engineer, hasRole: () => may.tester }) }))
vi.mock('@/hooks/useRoleInProject', () => ({
  useRoleInProject: (_role: string, project: string, held: boolean) => ({ holds: held && project === 'project-1', waiting: false, lowerHere: false }),
}))
vi.mock('@/hooks/useFeatureFlags', () => ({ useFeatureFlagStatus: () => may.flag }))

const PATH = '/api/v1/test-management/shared-steps'
const QUIET = { suppressToast: true }
const refusal = (detail: string, status = 409) => ({ isAxiosError: true, response: { status, data: { detail } } })

let list: SharedStepsList
let one: Record<string, unknown>

function show(at = '', projectId: string | null = 'project-1') {
  return render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
      <SwrMutateBridge />
      <MemoryRouter initialEntries={[`/test-management?tab=shared-steps${at}`]}><SharedStepsTab projectId={projectId} /></MemoryRouter>
    </SWRConfig>,
  )
}
const press = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }))
const type = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })
const rows = (attribute: string) => Array.from(document.querySelectorAll(`[${attribute}]`)).map((row) => (
  Array.from(row.querySelectorAll('td')).map((cell) => cell.textContent)
))
const reads = (url: string) => http.getData.mock.calls.filter(([called]) => called === url).length
const detail = () => screen.findByRole('heading', { name: 'Log in' })

beforeEach(() => {
  vi.clearAllMocks()
  Object.assign(may, { engineer: true, tester: true, flag: true })
  list = SHARED_LIST
  one = { [LOGIN_ID]: LOGIN_DETAIL, [LOGOUT_ID]: LOGOUT_DETAIL }
  http.getData.mockImplementation((url: string) => {
    if (url === PATH) return Promise.resolve(list)
    if (url.endsWith('/versions')) return Promise.resolve(LOGIN_VERSIONS)
    const found = one[url.slice(PATH.length + 1)]
    return found ? Promise.resolve(found) : Promise.reject(refusal('Shared steps not found', 404))
  })
})

describe('the list', () => {
  it('has each with its version, the test cases that use it and who changed it', async () => {
    show()
    await screen.findByText('Log out')
    expect(http.getData.mock.calls).toEqual([[PATH, { params: { project_id: 'project-1' } }]])
    const [login, logout] = rows('data-shared-row')
    expect(login.slice(0, 4)).toEqual(['Log inFor every shop', '3', '3', '4 (2 to update)'])
    expect(login[4]).toMatch(/ by Priya Shah$/)
    expect(logout.slice(0, 4)).toEqual(['Log out', '1', '1', '0'])
    expect(screen.queryByRole('searchbox')).toBeNull()
  })

  it('is searched from eleven on, by name and description', async () => {
    list = { ...SHARED_LIST, items: [...SHARED_LIST.items, ...Array.from({ length: 9 }, (_, n) => sharedSteps(`id-${n}`, `Fill form ${n}`))] }
    show()
    fireEvent.change(await screen.findByRole('searchbox', { name: 'Search shared steps' }), { target: { value: ' EVERY shop ' } })
    expect(rows('data-shared-row').map(([name]) => name)).toEqual(['Log inFor every shop'])
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'nothing' } })
    expect(screen.getByText('No shared steps match “nothing”.')).toBeInTheDocument()
  })

  it('asks for nothing without a project, and while shared steps are off', () => {
    const { unmount } = show('', null)
    expect(screen.getByText('Choose a project')).toBeInTheDocument()
    unmount()
    may.flag = false
    show()
    expect(screen.getByText('Shared steps are off')).toBeInTheDocument()
    expect(http.getData).not.toHaveBeenCalled()
  })

  it('offers new ones to a QA engineer only, and not past the most a project has', async () => {
    list = { ...SHARED_LIST, max_blocks: 2 }
    const { unmount } = show()
    expect(await screen.findByRole('button', { name: 'New shared steps' })).toBeDisabled()
    unmount()
    may.engineer = false
    list = { ...SHARED_LIST, items: [] }
    show()
    await screen.findByText('No shared steps yet')
    expect(screen.queryByRole('button', { name: 'New shared steps' })).toBeNull()
  })

  it('that cannot be read says so', async () => {
    http.getData.mockRejectedValue(refusal('Down', 500))
    show()
    expect(await screen.findByRole('button', { name: /retry|try again/i })).toBeInTheDocument()
  })
})

describe('new shared steps', () => {
  it('are written, sent and opened', async () => {
    http.postData.mockResolvedValue(LOGOUT_DETAIL)
    show()
    fireEvent.click(await screen.findByRole('button', { name: 'New shared steps' }))
    press('Add shared steps')
    expect(screen.getByRole('alert')).toHaveTextContent(NAME_MISSING)
    type('Name *', ' Log out ')
    press('Add shared steps')
    expect(screen.getByRole('alert')).toHaveTextContent(STEP_MISSING)
    type('Step 1 action', 'Log out')
    press('Add step')
    type('Step 2 expected result', 'Never sent: it has no action')
    press('Add shared steps')
    expect(await screen.findByRole('heading', { name: 'Log out' })).toBeInTheDocument()
    expect(http.postData.mock.calls).toEqual([[
      PATH, { project_id: 'project-1', name: 'Log out', description: null, steps: [{ action: 'Log out', expected_result: null }] }, QUIET,
    ]])
    expect(toast.success).toHaveBeenCalledWith('Log out added')
    await waitFor(() => expect(reads(PATH), 'the list is read again').toBe(2))
  })

  it('that the server refuses keep what was typed, with its sentence', async () => {
    http.postData.mockRejectedValue(refusal('This project already has shared steps with the name "Log in".'))
    show()
    fireEvent.click(await screen.findByRole('button', { name: 'New shared steps' }))
    type('Name *', 'Log in')
    type('Step 1 action', 'Open')
    press('Add shared steps')
    expect(await screen.findByRole('alert')).toHaveTextContent('already has shared steps with the name "Log in"')
    expect(screen.getByLabelText('Name *')).toHaveValue('Log in')
  })
})

describe('one of them', () => {
  it('shows its steps, the test cases with the version each has, and its versions', async () => {
    show(`&shared=${LOGIN_ID}`)
    await detail()
    expect(document.querySelectorAll('[data-shared-step]')).toHaveLength(3)
    expect(rows('data-shared-case').map((cells) => cells.slice(1))).toEqual([
      ['Pay by card', 'active', 'Versions 1 and 2'], ['Pay by cheque', 'deprecated', 'Version 1'],
      ['Read the invoice', 'draft', 'Version 3'], ['Return an order', 'draft', 'Version 2'],
    ])
    expect(screen.getByRole('link', { name: 'Pay by card' })).toHaveAttribute('href', `/test-management?tab=cases&case=${CASE_IDS[0]}`)
    await screen.findByRole('button', { name: 'v1' })
    expect(rows('data-shared-version').map((cells) => [cells[0], cells[2], cells[3]])).toEqual([['v3', 'The message is new', '3'], ['v2', 'Other words', '2'], ['v1', '—', '2']])
    press('v1')
    expect(document.querySelectorAll('[data-shared-step]')).toHaveLength(5)
    press('v1')
    expect(document.querySelectorAll('[data-shared-step]')).toHaveLength(3)
  })

  it('says how many test cases and versions are not shown', async () => {
    one[LOGIN_ID] = { ...LOGIN_DETAIL, used_by: 1200 }
    show(`&shared=${LOGIN_ID}`)
    expect(await screen.findByText('The first 4 of 1,200 test cases.')).toBeInTheDocument()
    await screen.findByRole('button', { name: 'v1' })
    expect(screen.queryByText(/^The newest/)).toBeNull()
    http.getData.mockImplementation((url: string) => Promise.resolve(url.endsWith('/versions') ? [{ ...LOGIN_VERSIONS[0], version: 1201 }] : LOGIN_DETAIL))
    show(`&shared=${LOGIN_ID}`)
    expect(await screen.findByText('The newest 1 of 1,201 versions.')).toBeInTheDocument()
  })

  it('that is gone says so and leads back to the list', async () => {
    show('&shared=66666666-6666-4666-8666-666666666699')
    fireEvent.click(await screen.findByRole('button', { name: 'All shared steps' }))
    expect(await screen.findByText('For every shop')).toBeInTheDocument()
  })

  it('a reader changes nothing', async () => {
    Object.assign(may, { engineer: false, tester: false })
    show(`&shared=${LOGIN_ID}`)
    await detail()
    expect(screen.getByText('2 test cases have an older version.')).toBeInTheDocument()
    for (const name of [/^Edit/, /^Delete/, /^Update/]) expect(screen.queryByRole('button', { name })).toBeNull()
    expect(screen.queryAllByRole('checkbox')).toEqual([])
  })
})

describe('a change', () => {
  it('of the steps makes a version and says which test cases it does not touch', async () => {
    show(`&shared=${LOGIN_ID}`)
    await detail()
    press('Edit')
    expect(document.querySelector('[data-shared-steps-new-version]')).toBeNull()
    expect(screen.queryByRole('button', { name: /^Update/ })).toBeNull()
    press('Save')
    expect(screen.getByRole('alert')).toHaveTextContent(NOTHING_CHANGED)
    type('Step 3 action', 'Close the message')
    expect(document.querySelector('[data-shared-steps-new-version]')).toHaveTextContent(
      'Saving makes version 4. 4 test cases keep their steps until you update them.',
    )
    type('What changed (optional)', 'Shorter')
    http.patchData.mockResolvedValue({ ...LOGIN_DETAIL, version: 4 })
    press('Save')
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Log in saved as version 4'))
    expect(http.patchData.mock.calls).toEqual([[`${PATH}/${LOGIN_ID}`, {
      expected_version: 3, change_summary: 'Shorter',
      steps: [
        { action: 'Open the sign-in page', expected_result: 'The form is shown' }, { action: 'Sign in', expected_result: null },
        { action: 'Close the message', expected_result: null },
      ],
    }, QUIET]])
  })

  it('of steps that no test case uses says only the version', async () => {
    show(`&shared=${LOGOUT_ID}`)
    await screen.findByRole('heading', { name: 'Log out' })
    press('Edit')
    type('Step 1 action', 'Press Log out')
    expect(document.querySelector('[data-shared-steps-new-version]')?.textContent).toBe('Saving makes version 2.')
  })

  it('that was typed is not lost by going back to the list', async () => {
    show(`&shared=${LOGIN_ID}`)
    await detail()
    press('Edit')
    type('Name *', 'Sign in')
    press('All shared steps')
    expect(screen.getByLabelText('Name *')).toHaveValue('Sign in')
    press('Discard changes')
    expect(await screen.findByText('For every shop')).toBeInTheDocument()
  })

  it('of the name makes none', async () => {
    show(`&shared=${LOGIN_ID}`)
    await detail()
    press('Edit')
    type('Name *', 'Sign in')
    expect(document.querySelector('[data-shared-steps-new-version]')).toBeNull()
    one[LOGIN_ID] = { ...LOGIN_DETAIL, name: 'Sign in' }
    http.patchData.mockResolvedValue(one[LOGIN_ID])
    press('Save')
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Sign in saved'))
    expect(http.patchData.mock.calls[0][1]).toEqual({ expected_version: 3, name: 'Sign in' })
    expect(screen.getByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
  })
})

describe('updating the test cases', () => {
  const BULK = '/api/v1/test-management/cases/bulk'

  it('takes those at an older version that were not taken out, with the versions that were read', async () => {
    http.postData.mockResolvedValue({ changed: 1, results: [{ id: CASE_IDS[0], outcome: 'changed' }] })
    show(`&shared=${LOGIN_ID}`)
    await detail()
    expect(screen.getAllByRole('checkbox').map((box) => box.getAttribute('aria-label'))).toEqual(['Update Pay by card', 'Update Return an order'])
    fireEvent.click(screen.getByRole('checkbox', { name: 'Update Return an order' }))
    const before = reads(`${PATH}/${LOGIN_ID}`)
    press('Update 1 test case to version 3')
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('1 test case updated to version 3'))
    expect(http.postData.mock.calls).toEqual([[BULK, {
      project_id: 'project-1', action: 'update_shared_steps', shared_block_id: LOGIN_ID, case_ids: [CASE_IDS[0]],
      expected_versions: { [CASE_IDS[0]]: 5 },
    }, QUIET]])
    await waitFor(() => expect(reads(`${PATH}/${LOGIN_ID}`)).toBeGreaterThan(before))
  })

  it('names the ones that were not updated', async () => {
    http.postData.mockResolvedValue({ changed: 0, results: [
      { id: CASE_IDS[0], outcome: 'skipped', reason: 'Changed by someone else since you opened it' }, { id: CASE_IDS[3], outcome: 'not_found' },
    ] })
    show(`&shared=${LOGIN_ID}`)
    await detail()
    press('Update 2 test cases to version 3')
    await waitFor(() => expect(document.querySelector('[data-shared-not-updated]')).toHaveTextContent(
      'Not updated:Pay by card: Changed by someone else since you opened itReturn an order: No longer in this project',
    ))
    expect(toast.success).not.toHaveBeenCalled()
  })

  it('that fails says why', async () => {
    http.postData.mockRejectedValue(refusal('Shared steps are off for this project', 404))
    show(`&shared=${LOGIN_ID}`)
    await detail()
    press('Update 2 test cases to version 3')
    const cases = screen.getByRole('region', { name: 'Test cases' })
    expect(await within(cases).findByRole('alert')).toHaveTextContent('Shared steps are off for this project')
    fireEvent.click(screen.getByRole('checkbox', { name: 'Update Pay by card' }))
    fireEvent.click(screen.getByRole('checkbox', { name: 'Update Return an order' }))
    expect(screen.getByRole('button', { name: 'Update to version 3' })).toBeDisabled()
  })
})

describe('deleting', () => {
  it('asks first, says what stays, and goes back to the list', async () => {
    http.deleteData.mockResolvedValue({ id: LOGIN_ID, deleted: false, test_cases: 4 })
    show(`&shared=${LOGIN_ID}`)
    await detail()
    press('Delete')
    const question = screen.getByTestId('shared-steps-delete')
    expect(question).toHaveTextContent('Delete Log in? 4 test cases keep the steps, and no other test case can add them.')
    fireEvent.click(within(question).getByRole('button', { name: 'Cancel' }))
    expect(http.deleteData).not.toHaveBeenCalled()
    press('Delete')
    list = { ...SHARED_LIST, items: [LOGOUT] }
    const read = reads(`${PATH}/${LOGIN_ID}`)
    fireEvent.click(within(screen.getByTestId('shared-steps-delete')).getByRole('button', { name: 'Delete' }))
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Log in deleted. 4 test cases keep the steps.'))
    expect(http.deleteData.mock.calls).toEqual([[`${PATH}/${LOGIN_ID}`, QUIET]])
    await waitFor(() => expect(rows('data-shared-row').map(([name]) => name)).toEqual(['Log out']))
    expect(reads(`${PATH}/${LOGIN_ID}`), 'nothing asks for what is gone').toBe(read)
  })

  it('that is refused leaves it open', async () => {
    http.deleteData.mockRejectedValue(refusal('Somebody else deleted these shared steps', 404))
    show(`&shared=${LOGOUT_ID}`)
    await screen.findByRole('heading', { name: 'Log out' })
    expect(screen.getByText('No test case uses them yet. Edit a test case and choose them under its steps.')).toBeInTheDocument()
    press('Delete')
    expect(screen.getByTestId('shared-steps-delete')).not.toHaveTextContent('test case')
    fireEvent.click(within(screen.getByTestId('shared-steps-delete')).getByRole('button', { name: 'Delete' }))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Somebody else deleted these shared steps'))
    expect(screen.getByRole('heading', { name: 'Log out' })).toBeInTheDocument()
  })
})
